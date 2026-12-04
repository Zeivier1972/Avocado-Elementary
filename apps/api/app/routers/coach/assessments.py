"""Coach /assessments endpoints (split from coach.py)."""
# Route handlers for this domain. Split out of the original coach.py.
# `_common` holds the shared router, helpers and request models.
from app.routers.coach._common import *  # noqa: F401,F403


@router.post("/assessments/import")
async def import_assessment(
    answer_key: UploadFile = File(...),
    test: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Upload a topic-test ANSWER KEY (PDF) — and optionally the test PDF — to
    register the blueprint: the standard each item assesses, the key and points.
    Re-uploading the same Test Id replaces it. This is what we track all year."""
    from app.assessment_import import parse_answer_key, parse_test_questions

    ak = await answer_key.read()
    if len(ak) > _MAX_DOC_BYTES:
        raise HTTPException(400, "Answer key is larger than the 25 MB limit.")
    res = parse_answer_key(ak)
    if not res["items"]:
        raise HTTPException(
            400, f"Could not read the answer key: {res.get('reason')}. Upload the "
                 "answer-key PDF (the item/standard/answer table).")

    stems: dict = {}
    vision_count = 0
    if test is not None:
        tb = await test.read()
        if len(tb) <= _MAX_DOC_BYTES:
            stems = parse_test_questions(tb).get("questions", {})
            # Also LOOK at the test: render each page and let the vision model read
            # the figures (objects + counts, the numbers, what each choice shows),
            # so visual items — "which group is greater?" over two piles — carry
            # their real quantities into DI instead of losing them. Vision wins
            # over the text-only stem when it has one; text remains the fallback.
            try:
                from starlette.concurrency import run_in_threadpool
                from app.assessment_vision import enrich_questions_with_vision
                # Vision is a blocking SDK call (up to minutes); run it off the
                # event loop so the import request doesn't stall the server.
                seen = await run_in_threadpool(
                    enrich_questions_with_vision, tb, res["items"])
                for pos, enriched in seen.items():
                    if enriched:
                        stems[pos] = enriched
                vision_count = len(seen)
            except Exception:
                vision_count = 0

    # Re-uploading a test with the same Test Id (or name) REFRESHES it in place —
    # we keep the same form row and swap its items — instead of deleting the form.
    # Deleting would fail once students' results (topic_results) reference it, and
    # keeping the row preserves that link.
    q = db.query(AssessmentForm).filter(AssessmentForm.tenant_id == user.tenant_id)
    existing = None
    if res["test_id"]:
        existing = q.filter(AssessmentForm.test_id == res["test_id"]).first()
    if not existing and res["test_name"]:
        existing = q.filter(AssessmentForm.test_name == res["test_name"]).first()
    if existing:
        db.query(AssessmentItem).filter(
            AssessmentItem.form_id == existing.id).delete()
        form = existing
        form.test_name = res["test_name"]
        form.test_id = res["test_id"]
        form.grade = res["grade"]
        form.topic_code = res["topic_code"]
        form.subject = res["subject"]
        form.item_count = res["item_count"]
        form.total_points = res["total_points"]
        form.standards = res["standards"]
        db.flush()
    else:
        form = AssessmentForm(
            tenant_id=user.tenant_id, test_name=res["test_name"],
            test_id=res["test_id"], grade=res["grade"], topic_code=res["topic_code"],
            subject=res["subject"], item_count=res["item_count"],
            total_points=res["total_points"], standards=res["standards"],
            created_by=user.id)
        db.add(form)
        db.flush()
    for it in res["items"]:
        db.add(AssessmentItem(
            tenant_id=user.tenant_id, form_id=form.id, position=it["position"],
            item_id=it["item_id"], standard=it["standard"],
            standard_raw=it["standard_raw"], correct_response=it["correct_response"],
            points=it["points"], scored=it["scored"],
            stem=str(stems.get(it["position"], ""))[:2000]))
    db.commit()
    audit(db, actor=user, action="import", entity_type="assessment_form",
          entity_id=form.id, purpose="topic_test_blueprint")
    return {"form": _form_summary(db, form),
            "questions_captured": len(stems),
            "questions_seen_with_vision": vision_count}


@router.get("/assessments")
def list_assessments(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """All topic-test blueprints grouped by grade, plus the year-long map of
    standards assessed per grade (how many tests/items touch each standard)."""
    forms = db.query(AssessmentForm).filter(
        AssessmentForm.tenant_id == user.tenant_id).all()
    order = {"K": 0, "1": 1, "2": 2, "3": 3, "4": 4}
    by_grade: dict = {}
    for f in forms:
        by_grade.setdefault(f.grade, []).append(_form_summary(db, f))
    for g in by_grade:
        by_grade[g].sort(key=lambda x: x["topic_code"])

    desc = _std_desc_map(db)
    coverage: dict = {}
    for g, summaries in by_grade.items():
        std_map: dict = {}
        for s in summaries:
            for bs in s["by_standard"]:
                e = std_map.setdefault(bs["standard"], {
                    "standard": bs["standard"],
                    "description": desc.get(bs["standard"], ""),
                    "items": 0, "points": 0.0, "topics": []})
                e["items"] += bs["items"]
                e["points"] += bs["points"]
                e["topics"].append(s["topic_code"])
        coverage[g] = sorted(std_map.values(), key=lambda x: x["standard"])
    return {
        "by_grade": dict(sorted(by_grade.items(), key=lambda kv: order.get(kv[0], 99))),
        "coverage": dict(sorted(coverage.items(), key=lambda kv: order.get(kv[0], 99))),
        "total_forms": len(forms),
    }


@router.get("/assessments/{form_id}")
def get_assessment(
    form_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """One blueprint with every item (position, standard, answer, points, stem)."""
    f = db.get(AssessmentForm, form_id)
    if not f or f.tenant_id != user.tenant_id:
        raise HTTPException(404, "Assessment not found")
    items = db.query(AssessmentItem).filter(
        AssessmentItem.form_id == f.id).order_by(AssessmentItem.position).all()
    desc = _std_desc_map(db)
    return {
        "form": _form_summary(db, f),
        "items": [{"position": it.position, "item_id": it.item_id,
                   "standard": it.standard,
                   "standard_desc": desc.get(it.standard, ""),
                   "correct_response": it.correct_response, "points": it.points,
                   "scored": it.scored, "stem": it.stem} for it in items],
    }


@router.delete("/assessments/{form_id}")
def delete_assessment(
    form_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    f = db.get(AssessmentForm, form_id)
    if not f or f.tenant_id != user.tenant_id:
        raise HTTPException(404, "Assessment not found")
    db.query(AssessmentItem).filter(AssessmentItem.form_id == f.id).delete()
    # Also remove this test's stored RESULTS — otherwise they are orphaned (they
    # point at a form that no longer exists) and a wrong-grade upload can't be
    # cleaned by deleting the test.
    results_removed = db.query(TopicResult).filter(
        TopicResult.form_id == f.id).delete()
    name = f.test_name
    db.delete(f)
    db.commit()
    audit(db, actor=user, action="delete", entity_type="assessment_form",
          entity_id=form_id, purpose="assessment_management")
    return {"deleted": True, "test_name": name, "results_removed": results_removed}


# --- Topic-test RESULTS: score, color-code, most-missed, per class/student ----

@router.post("/assessments/{form_id}/results")
async def import_results(
    form_id: str,
    file: UploadFile = File(...),
    force: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Upload a grade-wide RESULTS spreadsheet (one row per student, one column
    per question) for this topic test. Scores each student against the answer
    key, color-codes by the Math Goal rubric, and stores per student/class.
    Re-uploading UPDATES only the students in the file — every other class's
    results for this test are kept, so you can upload one class at a time."""
    from app.topic_results_import import parse_results

    f = db.get(AssessmentForm, form_id)
    if not f or f.tenant_id != user.tenant_id:
        raise HTTPException(404, "Assessment not found")
    data = await file.read()
    if len(data) > _MAX_DOC_BYTES:
        raise HTTPException(400, "File is larger than the 25 MB limit.")
    items = [{"position": it.position, "item_id": it.item_id,
              "standard": it.standard, "correct_response": it.correct_response,
              "points": it.points, "scored": it.scored}
             for it in db.query(AssessmentItem).filter(
                 AssessmentItem.form_id == f.id).all()]
    res = parse_results(data, items)
    if not res["rows"]:
        raise HTTPException(
            400, f"Could not read the results: {res.get('reason')}. Upload the "
                 "grade Excel with a Student column and one column per question "
                 "(Q1, Q2 …).")
    # If the export carries no teacher/class column, recover each student's
    # teacher from the roster — scoped to THIS test's grade, so a duplicate
    # student id can't pull in another grade's teacher (the Kinder-on-Grade-1 bug).
    _fill_teacher_from_roster(db, user.tenant_id, res["rows"], grade=f.grade)
    # Wrong-grade guard: Kindergarten results uploaded to a Grade 1 test get
    # scored against the wrong answer key and land in the wrong grade's DI
    # groups. If most students the roster recognises are in another grade,
    # stop and say so (force=true overrides, e.g. a deliberate below-grade test).
    if not force:
        wrong = _grade_mismatch(db, user.tenant_id, f, res["rows"])
        if wrong:
            raise HTTPException(409, wrong)
    # Replace ONLY the students in this file (matched by id — leading zeros
    # ignored — or by name), leaving every other class's results for this test
    # intact. This makes a per-class re-upload safe: it updates Nieves without
    # touching the rest.
    def _idk(v):
        v = str(v or "").strip()
        return v.lstrip("0") or v
    in_ids = {_idk(r["student_id"]) for r in res["rows"] if r.get("student_id")}
    in_names = {_name_key(r["student_name"]) for r in res["rows"] if r.get("student_name")}
    for row in db.query(TopicResult).filter(TopicResult.form_id == f.id).all():
        if _idk(row.student_id) in in_ids or _name_key(row.student_name) in in_names:
            db.delete(row)
    db.flush()
    for r in res["rows"]:
        pct = r["percent"]
        lvl = _color_for(f.grade, pct)["level"]
        db.add(TopicResult(
            tenant_id=user.tenant_id, form_id=f.id, grade=f.grade,
            teacher_name=r["teacher_name"], student_id=r["student_id"],
            student_name=r["student_name"], points_earned=r["points_earned"],
            points_possible=r["points_possible"], percent=pct, level=lvl,
            by_standard=r["by_standard"], missed_positions=r["missed_positions"]))
    # Connect the results to the rest of the system: write each student's topic %
    # into StudentAssessment so it flows into Reports and Goal Analysis next to
    # their FAST/i-Ready (matched to a roster student by ID, then by name).
    linked = _link_topic_results_to_students(db, user.tenant_id, f, res["rows"])
    db.commit()
    audit(db, actor=user, action="import", entity_type="topic_results",
          entity_id=f.id, purpose="topic_test_results")
    classes = sorted({r["teacher_name"] for r in res["rows"] if r["teacher_name"]})
    detected = res.get("detected", {})
    note = ""
    if detected.get("format") == "benchmark_summary":
        note = ("Loaded as a benchmark-summary (per-standard %s) — class averages, "
                "the weakest-standard DI target and Red/Yellow/Green tiers work, but "
                "item-level most-missed questions aren't in this export. Upload the "
                "item-level CBT results (a column per question) for question-level DI.")
    return {"students": len(res["rows"]), "classes": classes,
            "linked_to_roster": linked,
            "questions_matched": detected.get("questions_matched", 0),
            "format": detected.get("format", "item_level"),
            "note": note}


@router.delete("/assessments/{form_id}/results")
def delete_results(
    form_id: str,
    teacher: list[str] = Query(default=[]),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Remove the results of one or more classes (by teacher) from this test —
    e.g. a class uploaded to the wrong grade's test. Also removes the topic
    score those students got in Reports/Goal Analysis from this test, so
    re-uploading them to the right test starts clean. No teacher = every class."""
    f = db.get(AssessmentForm, form_id)
    if not f or f.tenant_id != user.tenant_id:
        raise HTTPException(404, "Assessment not found")
    wanted = {(t or "").strip() for t in teacher}
    q = db.query(TopicResult).filter(TopicResult.form_id == f.id)
    rows = [r for r in q.all()
            if not wanted or (r.teacher_name or "—").strip() in wanted
            or (r.teacher_name or "").strip() in wanted]
    students = _roster_students_for_rows(db, user.tenant_id, rows)
    period = _topic_period(f.topic_code)
    subject = (f.subject or "MATH").upper()
    unlinked = 0
    for stu in {s.id: s for s in students}.values():
        unlinked += db.query(StudentAssessment).filter(
            StudentAssessment.tenant_id == user.tenant_id,
            StudentAssessment.student_id == stu.id,
            StudentAssessment.source == "TOPIC",
            StudentAssessment.subject == subject,
            StudentAssessment.period == period,
            StudentAssessment.label == f.topic_code).delete()
    for r in rows:
        db.delete(r)
    db.commit()
    audit(db, actor=user, action="delete", entity_type="topic_results",
          entity_id=f.id, purpose="topic_test_results")
    return {"removed": len(rows), "classes": sorted({r.teacher_name or "—" for r in rows}),
            "unlinked_from_reports": unlinked}


@router.get("/assessments/{form_id}/results")
def get_results(
    form_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Scored analysis for a topic test — class averages, per-standard mastery,
    most-missed questions, and the per-student list, all color-coded."""
    f = db.get(AssessmentForm, form_id)
    if not f or f.tenant_id != user.tenant_id:
        raise HTTPException(404, "Assessment not found")
    return {"form": _form_summary(db, f), "analysis": _results_analysis(db, f)}


@router.get("/assessments/{form_id}/results-template.xlsx")
def results_template(
    form_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Download a ready-to-fill results template for this test: Student Name,
    Student ID, Teacher, then Q1..Qn. Fill the letter each student chose."""
    import openpyxl as _oxl
    from fastapi.responses import StreamingResponse

    f = db.get(AssessmentForm, form_id)
    if not f or f.tenant_id != user.tenant_id:
        raise HTTPException(404, "Assessment not found")
    positions = [it.position for it in db.query(AssessmentItem).filter(
        AssessmentItem.form_id == f.id).order_by(AssessmentItem.position).all()]
    wb = _oxl.Workbook()
    ws = wb.active
    ws.title = "Results"
    ws.append(["Student Name", "Student ID", "Teacher"]
              + [f"Q{p}" for p in positions])
    ws.append(["Example, Student", "1234567", "Teacher Name"]
              + ["" for _ in positions])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    fn = f"{(f.test_name or 'topic-test')}-results-template.xlsx"
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fn}"'})




@router.post("/assessments/relink")
def relink_topic_results(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Repair the roster link for every stored Topic test.

    The per-student topic scores that feed Reports and Goal Analysis
    (StudentAssessment, source=TOPIC) are written only at upload time, and a
    test whose students didn't match the roster then — a later roster import, a
    name-format difference — leaves no rows, so that whole topic silently drops
    out of the per-student report surfaces. This re-runs the match against the
    CURRENT roster from the authoritative TopicResult rows, so already-collected
    results flow back in. Safe to run repeatedly (it upserts). Returns how many
    students each test linked, flagging any that still match zero."""
    forms = db.query(AssessmentForm).filter(
        AssessmentForm.tenant_id == user.tenant_id).all()
    report = []
    total = 0
    for f in forms:
        rows = [
            {"student_id": r.student_id, "student_name": r.student_name,
             "percent": r.percent}
            for r in db.query(TopicResult).filter(
                TopicResult.form_id == f.id).all()
            if r.percent is not None
        ]
        if not rows:
            continue
        linked = _link_topic_results_to_students(db, user.tenant_id, f, rows)
        total += linked
        report.append({
            "form_id": f.id, "grade": f.grade,
            "topic_code": f.topic_code, "results": len(rows),
            "linked": linked,
            "unmatched": len(rows) - linked,
        })
    db.commit()
    audit(db, actor=user, action="relink", entity_type="topic_results",
          entity_id="all", purpose="repair_roster_links")
    report.sort(key=lambda x: (str(x["grade"]), x["topic_code"]))
    zero = [r for r in report if r["linked"] == 0]
    return {"ok": True, "total_linked": total, "tests": report,
            "tests_with_no_matches": zero}
