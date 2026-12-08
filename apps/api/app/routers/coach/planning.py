"""Coach /planning endpoints (split from coach.py)."""
# Route handlers for this domain. Split out of the original coach.py.
# `_common` holds the shared router, helpers and request models.
from app.routers.coach._common import *  # noqa: F401,F403


@router.get("/dashboard")
def coach_dashboard(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Upcoming planning weeks the coach can prep, scoped to their subject."""
    q = db.query(PacingTopic).filter(PacingTopic.tenant_id == user.tenant_id)
    scope = user.scope or {}
    subjects = scope.get("subjects")
    if user.role == "math_coach":
        subjects = ["MATH"]
    elif user.role == "reading_coach":
        subjects = ["ELA"]
    if subjects:
        q = q.filter(PacingTopic.subject.in_([s.upper() for s in subjects]))
    topics = q.order_by(PacingTopic.grade_level, PacingTopic.week_order).all()
    return {
        "role": user.role,
        "subjects": subjects or ["MATH", "ELA"],
        "planning_weeks": [
            {
                "id": t.id, "topic_code": t.topic_code, "chapter": t.chapter,
                "name": t.name, "grade_level": t.grade_level,
                "subject": t.subject, "quarter": t.quarter,
                "learning_target": t.learning_target,
                "benchmark_count": len(t.benchmarks or []),
            }
            for t in topics
        ],
    }


@router.post("/agenda/{topic_id}")
def generate_agenda(
    topic_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Generate an AI collaborative-planning agenda for a pacing week, grounded
    in that week's real benchmarks, learning target and misconceptions."""
    t = db.get(PacingTopic, topic_id)
    if not t:
        raise HTTPException(404, "Pacing topic not found")
    standards = _resolve_standards(db, t.benchmarks)
    topic_ctx = {
        "topic_code": t.topic_code, "chapter": t.chapter, "name": t.name,
        "grade_level": t.grade_level, "subject": t.subject, "quarter": t.quarter,
        "learning_target": t.learning_target,
        "success_criteria": t.success_criteria, "vocabulary": t.vocabulary,
    }
    agenda = generate_plc_agenda(topic_ctx, standards)

    record = PlcAgenda(
        tenant_id=user.tenant_id, pacing_topic_id=t.id, created_by=user.id,
        content=agenda, ai_generated=agenda.get("ai_generated", False),
    )
    db.add(record)
    db.commit()
    audit(db, actor=user, action="generate", entity_type="plc_agenda",
          entity_id=record.id, purpose="collaborative_planning")
    return {"topic": t.name, "agenda": agenda}


@router.post("/guide/{topic_id}")
def generate_guide(
    topic_id: str,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Generate a full lesson-by-lesson Collaborative Planning Guide for a topic,
    grounded in the pacing guide + B1G-M benchmark content. Runs in the
    BACKGROUND — returns a guide_id with status "generating"; poll the guide."""
    t = db.get(PacingTopic, topic_id)
    if not t:
        raise HTTPException(404, "Pacing topic not found")
    placeholder = {
        "title": f"Grade {t.grade_level} Collaborative Planning Guide — "
                 f"{t.topic_code}: {t.name}",
        "grade_level": t.grade_level, "subject": t.subject, "lessons": [],
        "ai_generated": False,
    }
    guide_id = _save_guide(db, user, t.grade_level, t.topic_code, t.subject,
                           placeholder, status="generating")
    background.add_task(_run_topic_guide_job, guide_id, t.id)
    audit(db, actor=user, action="generate", entity_type="planning_guide",
          entity_id=guide_id, purpose="collaborative_planning")
    return {"topic": t.name, "guide_id": guide_id, "status": "generating"}


@router.get("/ai-check")
def ai_check(user: User = Depends(_require_coach)):
    """Diagnose the AI configuration (used to troubleshoot guide generation)."""
    return ai_diagnostics()


@router.post("/assistant")
def assistant(
    body: AssistantIn,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """The in-system Expert AI Coach — grounded in the live system snapshot and
    the coach's OWN stored conversation history, so it remembers prior chats."""
    ctx = _school_context(db, user)
    # The database is the source of truth for history, so the AI remembers even
    # after a reload or a new session (the client-sent history is ignored).
    history = _load_chat_history(db, user)
    db.add(ChatMessage(tenant_id=user.tenant_id, user_id=user.id,
                       role="user", content=body.message))
    result = ask_assistant(body.message, history, ctx)
    db.add(ChatMessage(tenant_id=user.tenant_id, user_id=user.id,
                       role="assistant", content=result.get("reply", "")))
    db.commit()
    audit(db, actor=user, action="chat", entity_type="ai_assistant",
          purpose="coach_assistant")
    return result


@router.get("/assistant/history")
def assistant_history(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Load this coach's saved AI-Coach conversation (for the page to restore)."""
    rows = (db.query(ChatMessage)
            .filter(ChatMessage.tenant_id == user.tenant_id,
                    ChatMessage.user_id == user.id)
            .order_by(ChatMessage.created_at).all())
    return {"messages": [{"role": m.role, "content": m.content} for m in rows]}


@router.delete("/assistant/history")
def clear_assistant_history(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Clear this coach's saved AI-Coach conversation (start fresh)."""
    n = (db.query(ChatMessage)
         .filter(ChatMessage.tenant_id == user.tenant_id,
                 ChatMessage.user_id == user.id).delete())
    db.commit()
    audit(db, actor=user, action="delete", entity_type="ai_assistant",
          purpose="clear_chat_history")
    return {"cleared": n}


@router.post("/guide/export/docx")
def export_guide_docx(
    guide: dict,
    user: User = Depends(_require_coach),
):
    """Render a (already-generated) planning guide to an editable Word document."""
    data = guide_to_docx(guide)
    fname = (guide.get("title", "planning-guide")
             .replace(" ", "_").replace("—", "-")[:80] + ".docx")
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# --- Topic management ---------------------------------------------------------

@router.post("/pacing")
def create_topic(
    body: NewTopicIn,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Create a new pacing topic (this year's planning week / folder). Generating
    a guide for it builds lessons from its benchmarks (B1G-M + ALDs); the AI
    designs the lesson sequence when the AI key is configured."""
    if not body.topic_code.strip() or not body.name.strip():
        raise HTTPException(400, "Topic code and name are required.")
    benchmarks = [b.strip().upper() for b in body.benchmarks if b.strip()]
    last = (db.query(PacingTopic)
            .filter(PacingTopic.tenant_id == user.tenant_id,
                    PacingTopic.grade_level == body.grade_level)
            .order_by(PacingTopic.week_order.desc()).first())
    t = PacingTopic(
        tenant_id=user.tenant_id, subject=(body.subject or "MATH").upper(),
        grade_level=body.grade_level, topic_code=body.topic_code.strip(),
        name=body.name.strip(), benchmarks=benchmarks,
        learning_target=body.learning_target.strip(),
        quarter=body.quarter.strip(), week_order=((last.week_order + 1) if last else 0),
        source="Coach-created", lessons=[],
    )
    db.add(t)
    db.commit()
    audit(db, actor=user, action="create", entity_type="pacing_topic",
          entity_id=t.id, purpose="planning_management")
    return {"id": t.id, "topic_code": t.topic_code, "name": t.name,
            "grade_level": t.grade_level, "benchmarks": benchmarks}


@router.get("/standards")
def list_grade_standards(
    grade: str = Query(...),
    subject: str = Query("MATH"),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Benchmark codes available for a grade, to pick when creating a topic."""
    rows = db.query(Standard).filter(
        Standard.grade_level == grade,
        Standard.subject == subject.upper()).all()
    out = [{"code": s.code, "description": s.description,
            "has_ald": bool((s.details or {}).get("alds"))} for s in rows]
    out.sort(key=lambda x: x["code"])
    return {"grade": grade, "standards": out}


@router.post("/pacing/from-document")
async def pacing_from_document(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    grade_level: str = Form(...),
    subject: str = Form("MATH"),
    topic_name: str = Form(""),
    generate: bool = Form(True),
    guide_mode: str = Form("full"),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Upload a topic's pacing guide -> create the topic (folder) and store the
    file in it. When generate is True (default) it also writes the Collaborative
    Planning Guide from the document right away. Pass generate=false to just add
    the topic and file, so the coach can upload the chapter/topic test into the
    same folder and then build ONE guide from BOTH documents.

    The guide is written by several model calls, so generation runs in the
    BACKGROUND: this returns a guide_id with status "generating" right away and
    the page polls GET /coach/guides/{id} until it's ready."""
    import re as _re
    from app.doc_text import extract_document_text

    data = await file.read()
    if len(data) > _MAX_DOC_BYTES:
        raise HTTPException(400, "File is larger than the 25 MB limit.")
    text, reason = extract_document_text(file.filename, file.content_type, data)
    if not text:
        raise HTTPException(
            400, f"Could not read this document's text: {reason}. "
                 "Upload a text-based PDF, Word, or Excel pacing guide.")

    subject = (subject or "MATH").upper()
    # Grade: honor an explicit "Grade N / Grd N / GK" in the filename so a file
    # uploaded on the wrong tab still lands in the right grade.
    gm = _re.search(r"gr(?:a?de?)?\s*_?\s*(k|[0-8])(?![0-9])", file.filename, _re.I)
    if gm:
        g = gm.group(1).upper()
        grade_level = "K" if g == "K" else g

    # Name / code from the user's label or the filename. "Topic 1: Name" splits
    # cleanly; otherwise pull a clean "Topic N" / "Chapter N" (digits only, so
    # "_AIR" and other suffixes are not swept into the code).
    label = (topic_name or "").strip() or file.filename.rsplit(".", 1)[0]
    if ":" in label:
        code, name = [x.strip() for x in label.split(":", 1)]
    else:
        m = _re.search(r"(topic|chapter)\s*_?\s*(\d+)", label, _re.I)
        if m:
            code = f"{m.group(1).title()} {m.group(2)}"
            name = code
        else:
            code = name = _re.sub(r"[_\s]+", " ", label).strip()[:40]
    benchmarks = list(dict.fromkeys(_re.findall(r"MA\.\w+\.\w+\.\d+\.\d+", text)))

    # If this is an M-DCPS Academic Instructional Roadmap, parse its day-by-day
    # table deterministically — the real lessons, their standards, AND the exact
    # calendar dates — so the lessons and calendar don't depend on the model
    # re-reading flattened table text. Roadmap values are authoritative here.
    from app.roadmap import parse_roadmap
    roadmap = parse_roadmap(text)
    if roadmap:
        if roadmap.get("grade"):
            grade_level = roadmap["grade"]
        if roadmap.get("topic_code"):
            code = roadmap["topic_code"]
            name = roadmap.get("topic_name") or name
        rb = list(dict.fromkeys(
            b for d in roadmap["days"] for b in d.get("benchmarks", [])))
        if rb:
            benchmarks = rb

    # Reuse an existing topic with the SAME grade+subject+code instead of adding a
    # duplicate — re-uploading a topic's pacing guide should refresh it in place,
    # not schedule it onto the calendar twice.
    existing = (db.query(PacingTopic)
                .filter(PacingTopic.tenant_id == user.tenant_id,
                        PacingTopic.grade_level == grade_level,
                        PacingTopic.subject == subject,
                        PacingTopic.topic_code == code)
                .order_by(PacingTopic.week_order).first())
    if existing:
        topic = existing
        topic.name = name or topic.name
        if benchmarks:
            topic.benchmarks = benchmarks
        topic.source = "Uploaded pacing guide"
        db.flush()
    else:
        last = (db.query(PacingTopic)
                .filter(PacingTopic.tenant_id == user.tenant_id,
                        PacingTopic.grade_level == grade_level)
                .order_by(PacingTopic.week_order.desc()).first())
        topic = PacingTopic(
            tenant_id=user.tenant_id, subject=subject,
            grade_level=grade_level, topic_code=code, name=name,
            benchmarks=benchmarks, learning_target="", quarter="",
            week_order=((last.week_order + 1) if last else 0),
            source="Uploaded pacing guide", lessons=[])
        db.add(topic)
        db.flush()

    # Seed the topic's lessons + pacing window straight from the roadmap (with the
    # real dates and kinds), so the calendar can place each day on its true date
    # and the lesson list is correct even before/without the AI guide.
    if roadmap and roadmap.get("days"):
        topic.lessons = [
            {"code": d["code"], "title": d["title"], "benchmarks": d["benchmarks"],
             "focus": d.get("focus", ""), "date": d["date"], "kind": d["kind"]}
            for d in roadmap["days"]
        ]
        if roadmap.get("pacing_start") and roadmap.get("pacing_end"):
            topic.time_frame = (f'{roadmap["pacing_start"]} – '
                                f'{roadmap["pacing_end"]}')
        db.flush()

    doc = PlanningDocument(
        tenant_id=user.tenant_id, grade_level=grade_level, topic_code=code,
        subject=subject, name=file.filename, filename=file.filename,
        content_type=file.content_type or "application/octet-stream",
        size=len(data), data=data, uploaded_by=user.id)
    db.add(doc)
    db.commit()

    # When the coach wants to add the chapter/topic test too, stop here: the topic
    # and file are saved, and they build ONE guide from BOTH documents afterward
    # (✨ Generate from all files on the folder). No guide is generated yet.
    if not generate:
        audit(db, actor=user, action="import", entity_type="planning_document",
              entity_id=doc.id, purpose="upload_pacing_no_generate")
        return {
            "topic": {"id": topic.id, "topic_code": code, "name": name,
                      "grade_level": grade_level},
            "guide_id": None, "status": "stored", "document_id": doc.id,
            "benchmarks_detected": benchmarks,
        }

    # Pre-create the guide record in "generating" state and hand the heavy work
    # to a background task — the request returns now instead of holding the
    # connection open through several model calls.
    placeholder = {
        "title": f"Grade {grade_level} Collaborative Planning Guide — {name}",
        "grade_level": grade_level, "subject": subject, "lessons": [],
        "ai_generated": False, "from_document": True,
    }
    guide_id = _save_guide(db, user, grade_level, code, subject, placeholder,
                           status="generating")
    gmode = _norm_guide_mode(guide_mode)
    background.add_task(_run_pacing_guide_job, guide_id, text, benchmarks,
                        grade_level, subject, name, code, topic.id, file.filename,
                        gmode)
    audit(db, actor=user, action="generate", entity_type="planning_guide",
          entity_id=guide_id, purpose="upload_pacing_and_generate")
    return {
        "topic": {"id": topic.id, "topic_code": code, "name": name,
                  "grade_level": grade_level},
        "guide_id": guide_id, "status": "generating", "document_id": doc.id,
        "benchmarks_detected": benchmarks,
    }


@router.post("/pacing/reload")
def reload_pacing(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Restore the bundled standard pacing guides and standards (with ALDs) from
    the app's data files. Idempotent: updates existing topics/standards and adds
    any that are missing. Does NOT touch roster, students, or uploaded documents."""
    from app.seed import _load_math_standards, _load_pacing

    existing = {s.code for s in db.query(Standard).all()}
    n_std = _load_math_standards(db, existing)
    n_pac = _load_pacing(db, user.tenant_id)
    db.commit()
    total = db.query(PacingTopic).filter(
        PacingTopic.tenant_id == user.tenant_id).count()
    audit(db, actor=user, action="reload", entity_type="pacing",
          purpose="restore_pacing_guides")
    return {"reloaded": True, "standards_added": n_std,
            "pacing_added": n_pac, "topics_total": total}


@router.post("/pacing/clear")
def clear_topics(
    body: ClearIn,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Full clean slate for a grade (or all grades when grade_level is blank):
    delete its pacing topics, agendas, calendar days, uploaded documents, and
    saved guides. The roster, students, and standards are untouched."""
    tq = db.query(PacingTopic).filter(PacingTopic.tenant_id == user.tenant_id)
    cq = db.query(CalendarEntry).filter(CalendarEntry.tenant_id == user.tenant_id)
    dq = db.query(PlanningDocument).filter(PlanningDocument.tenant_id == user.tenant_id)
    gq = db.query(SavedGuide).filter(SavedGuide.tenant_id == user.tenant_id)
    if body.grade_level:
        tq = tq.filter(PacingTopic.grade_level == body.grade_level)
        cq = cq.filter(CalendarEntry.grade_level == body.grade_level)
        dq = dq.filter(PlanningDocument.grade_level == body.grade_level)
        gq = gq.filter(SavedGuide.grade_level == body.grade_level)
    topic_ids = [t.id for t in tq.all()]
    if topic_ids:
        db.query(PlcAgenda).filter(
            PlcAgenda.pacing_topic_id.in_(topic_ids)).delete(synchronize_session=False)
    n = tq.delete(synchronize_session=False)
    cn = cq.delete(synchronize_session=False)
    dn = dq.delete(synchronize_session=False)
    gn = gq.delete(synchronize_session=False)
    db.commit()
    audit(db, actor=user, action="clear", entity_type="pacing_topic",
          purpose="planning_management")
    return {"topics_deleted": n, "calendar_entries_deleted": cn,
            "documents_deleted": dn, "guides_deleted": gn}


@router.delete("/pacing/{topic_id}")
def delete_pacing_topic(
    topic_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Delete a pacing topic (planning week) and its generated PLC agendas."""
    t = db.get(PacingTopic, topic_id)
    if not t or t.tenant_id != user.tenant_id:
        raise HTTPException(404, "Pacing topic not found")
    name = t.name
    db.query(PlcAgenda).filter(PlcAgenda.pacing_topic_id == t.id).delete(
        synchronize_session=False)
    db.delete(t)
    db.commit()
    audit(db, actor=user, action="delete", entity_type="pacing_topic",
          entity_id=topic_id, purpose="planning_management")
    return {"deleted": True, "name": name}


# --- Planning documents (grade / topic folders) -------------------------------

@router.get("/documents")
def list_documents(
    grade_level: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """List uploaded planning documents (metadata only), grouped by topic folder.
    Grade-level documents (no topic) land in the '_grade' folder."""
    q = db.query(PlanningDocument).filter(
        PlanningDocument.tenant_id == user.tenant_id)
    if grade_level:
        q = q.filter(PlanningDocument.grade_level == grade_level)
    folders: dict = {}
    for d in q.order_by(PlanningDocument.created_at.desc()).all():
        key = d.topic_code or "_grade"
        folders.setdefault(key, []).append({
            "id": d.id, "name": d.name, "filename": d.filename,
            "content_type": d.content_type, "size": d.size,
            "grade_level": d.grade_level, "topic_code": d.topic_code,
        })
    return {"grade_level": grade_level, "folders": folders}


@router.post("/documents")
async def upload_document(
    file: UploadFile = File(...),
    grade_level: str = Form(...),
    topic_code: str = Form(""),
    subject: str = Form("MATH"),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Upload a document into a grade folder (optionally a topic sub-folder)."""
    data = await file.read()
    if len(data) > _MAX_DOC_BYTES:
        raise HTTPException(400, "File is larger than the 25 MB limit.")
    doc = PlanningDocument(
        tenant_id=user.tenant_id, grade_level=grade_level,
        topic_code=(topic_code or ""), subject=(subject or "MATH").upper(),
        name=file.filename, filename=file.filename,
        content_type=file.content_type or "application/octet-stream",
        size=len(data), data=data, uploaded_by=user.id,
    )
    db.add(doc)
    db.commit()
    audit(db, actor=user, action="upload", entity_type="planning_document",
          entity_id=doc.id, purpose="planning_resource_upload")
    return {"id": doc.id, "name": doc.name, "size": doc.size,
            "grade_level": grade_level, "topic_code": topic_code}


@router.get("/documents/{doc_id}/download")
def download_document(
    doc_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    d = db.get(PlanningDocument, doc_id)
    if not d or d.tenant_id != user.tenant_id:
        raise HTTPException(404, "Document not found")
    return Response(
        content=d.data, media_type=d.content_type,
        headers={"Content-Disposition": f'attachment; filename="{d.filename}"'},
    )


@router.post("/documents/{doc_id}/generate-guide")
def generate_guide_from_document(
    doc_id: str,
    background: BackgroundTasks,
    mode: str = "full",
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Read an uploaded pacing-guide document and generate the Collaborative
    Planning Guide from its content (grounded in the referenced B1G-M benchmarks
    + ALDs). Generation runs in the BACKGROUND — returns a guide_id with status
    "generating"; the page polls GET /coach/guides/{id}."""
    import re as _re
    from app.doc_text import extract_document_text

    d = db.get(PlanningDocument, doc_id)
    if not d or d.tenant_id != user.tenant_id:
        raise HTTPException(404, "Document not found")
    text, reason = extract_document_text(d.filename, d.content_type, d.data)
    if not text:
        raise HTTPException(
            400, f"Could not read this document's text: {reason}. "
                 "Upload a text-based PDF, Word, or Excel pacing guide.")

    # Benchmarks: any codes found in the document, plus the topic's benchmarks if
    # the document sits in a topic folder that exists.
    codes = list(dict.fromkeys(_re.findall(r"MA\.\w+\.\w+\.\d+\.\d+", text)))
    topic = None
    if d.topic_code:
        topic = db.query(PacingTopic).filter(
            PacingTopic.tenant_id == user.tenant_id,
            PacingTopic.topic_code == d.topic_code,
            PacingTopic.grade_level == d.grade_level).first()
        if topic and topic.benchmarks:
            for c in topic.benchmarks:
                if c not in codes:
                    codes.append(c)
    topic_name = (topic.name if topic else None) or d.topic_code or d.name.rsplit(".", 1)[0]

    placeholder = {
        "title": f"Grade {d.grade_level} Collaborative Planning Guide — {topic_name}",
        "grade_level": d.grade_level, "subject": d.subject or "MATH",
        "lessons": [], "ai_generated": False, "from_document": True,
    }
    guide_id = _save_guide(db, user, d.grade_level, d.topic_code, d.subject,
                           placeholder, status="generating")
    gmode = _norm_guide_mode(mode)
    background.add_task(_run_pacing_guide_job, guide_id, text, codes,
                        d.grade_level, d.subject or "MATH", topic_name,
                        d.topic_code, topic.id if topic else None, d.filename, gmode)
    audit(db, actor=user, action="generate", entity_type="planning_guide",
          entity_id=guide_id, purpose="guide_from_pacing_document")
    return {"topic": topic_name, "guide_id": guide_id, "status": "generating",
            "benchmarks_detected": codes, "chars_read": len(text)}


@router.post("/documents/generate-guide-combined")
def generate_guide_combined(
    req: _CombinedReq,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Generate ONE integrated planning guide from EVERY document in a topic
    folder — the pacing guide (AIR: sequence + dates), the textbook (iPE: real
    lessons, pages, examples) and any standards file — plus the topic's B1G-M
    benchmarks. Each document is labeled by its role so the AI weaves them into a
    single guide. Runs in the BACKGROUND; the page polls GET /coach/guides/{id}."""
    import re as _re
    from app.doc_text import extract_document_text

    docs = db.query(PlanningDocument).filter(
        PlanningDocument.tenant_id == user.tenant_id,
        PlanningDocument.grade_level == req.grade_level,
        PlanningDocument.topic_code == req.topic_code,
    ).order_by(PlanningDocument.size.asc()).all()
    if not docs:
        raise HTTPException(404, "No documents in this topic folder yet.")

    sizes = [d.size or 0 for d in docs]
    parts: list[str] = []
    codes: list[str] = []
    used: list[str] = []
    skipped: list[str] = []
    # Pacing guide first (short, holds the sequence), then standards, then the
    # book last (big, gets sliced by the model's window if needed).
    _order = {"PACING": 0, "STANDA": 1, "TEXTBO": 2}
    tagged = []
    for d in docs:
        role = _doc_role(d.filename, d.size or 0, sizes)
        tagged.append((_order.get(role[:6], 3), d, role))
    tagged.sort(key=lambda x: x[0])

    for _, d, role in tagged:
        text, reason = extract_document_text(d.filename, d.content_type, d.data)
        if not text:
            skipped.append(f"{d.filename} ({reason})")
            continue
        # The textbook is huge — keep a generous slice so later lessons (e.g. x.6
        # through x.9) are never cut off; the pacing guide/standards are small and
        # kept whole so the sequence and benchmarks are never lost.
        if role.startswith("TEXTBOOK") and len(text) > 300_000:
            text = text[:300_000]
        parts.append(f"===== {role} — {d.filename} =====\n{text}")
        used.append(d.filename)
        for c in _re.findall(r"MA\.\w+\.\w+\.\d+\.\d+", text):
            if c not in codes:
                codes.append(c)

    if not parts:
        raise HTTPException(
            400, "Could not read the text of any file in this folder. "
                 f"Skipped: {'; '.join(skipped)}. Upload text-based PDFs/Word/Excel.")

    combined = "\n\n".join(parts)

    topic = db.query(PacingTopic).filter(
        PacingTopic.tenant_id == user.tenant_id,
        PacingTopic.topic_code == req.topic_code,
        PacingTopic.grade_level == req.grade_level).first()
    if topic and topic.benchmarks:
        for c in topic.benchmarks:
            if c not in codes:
                codes.append(c)
    topic_name = (topic.name if topic else None) or req.topic_code

    placeholder = {
        "title": f"Grade {req.grade_level} Collaborative Planning Guide — {topic_name}",
        "grade_level": req.grade_level, "subject": (req.subject or "MATH").upper(),
        "lessons": [], "ai_generated": False, "from_document": True,
    }
    guide_id = _save_guide(db, user, req.grade_level, req.topic_code, req.subject,
                           placeholder, status="generating")
    source_name = " + ".join(used)
    gmode = _norm_guide_mode(req.mode)
    background.add_task(_run_pacing_guide_job, guide_id, combined, codes,
                        req.grade_level, (req.subject or "MATH").upper(), topic_name,
                        req.topic_code, topic.id if topic else None, source_name,
                        gmode)
    audit(db, actor=user, action="generate", entity_type="planning_guide",
          entity_id=guide_id, purpose="guide_from_combined_documents")
    return {"topic": topic_name, "guide_id": guide_id, "status": "generating",
            "files_used": used, "files_skipped": skipped,
            "benchmarks_detected": codes, "chars_read": len(combined)}


@router.delete("/documents/{doc_id}")
def delete_document(
    doc_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    d = db.get(PlanningDocument, doc_id)
    if not d or d.tenant_id != user.tenant_id:
        raise HTTPException(404, "Document not found")
    name = d.name
    db.delete(d)
    db.commit()
    audit(db, actor=user, action="delete", entity_type="planning_document",
          entity_id=doc_id, purpose="planning_management")
    return {"deleted": True, "name": name}


# --- Saved planning guides ----------------------------------------------------

@router.get("/guides")
def list_guides(
    grade_level: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """List saved planning guides (metadata), newest first, grouped by topic."""
    q = db.query(SavedGuide).filter(SavedGuide.tenant_id == user.tenant_id)
    if grade_level:
        q = q.filter(SavedGuide.grade_level == grade_level)
    rows = q.order_by(SavedGuide.created_at.desc()).all()

    # Self-heal exact duplicates saved before the upsert fix: for each
    # (grade, topic, subject, title) keep only the newest and drop the copies, so
    # 'Saved Planning Guides' stops showing the same guide twice.
    seen_keys: set = set()
    deduped = []
    extra_ids = []
    for g in rows:
        k = (g.grade_level or "", g.topic_code or "", g.subject or "",
             g.title or "")
        if k in seen_keys:
            extra_ids.append(g.id)
        else:
            seen_keys.add(k)
            deduped.append(g)
    if extra_ids:
        try:
            db.query(SavedGuide).filter(
                SavedGuide.tenant_id == user.tenant_id,
                SavedGuide.id.in_(extra_ids)).delete(synchronize_session=False)
            db.commit()
        except Exception:
            db.rollback()
            deduped = rows  # on any error, show everything rather than hide rows

    folders: dict = {}
    for g in deduped:
        key = g.topic_code or "_grade"
        folders.setdefault(key, []).append({
            "id": g.id, "title": g.title, "topic_code": g.topic_code,
            "grade_level": g.grade_level, "ai_generated": g.ai_generated,
            "created_at": g.created_at.isoformat() if g.created_at else "",
        })
    return {"grade_level": grade_level, "folders": folders}


@router.get("/guides/{guide_id}")
def get_guide(
    guide_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    g = db.get(SavedGuide, guide_id)
    if not g or g.tenant_id != user.tenant_id:
        raise HTTPException(404, "Saved guide not found")
    _recover_stale_guide(db, g)
    return {"id": g.id, "title": g.title, "guide": g.content,
            "status": g.status or "ready", "error": g.error or ""}


@router.delete("/guides/{guide_id}")
def delete_guide(
    guide_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    g = db.get(SavedGuide, guide_id)
    if not g or g.tenant_id != user.tenant_id:
        raise HTTPException(404, "Saved guide not found")
    title = g.title
    db.delete(g)
    db.commit()
    audit(db, actor=user, action="delete", entity_type="saved_guide",
          entity_id=guide_id, purpose="planning_management")
    return {"deleted": True, "title": title}


@router.post("/guides/{guide_id}/simplify")
def simplify_guide(
    guide_id: str,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Rewrite this saved guide's wording into plain, teacher-friendly language
    WITHOUT rebuilding it — problems, numbers and structure are untouched. Runs
    in the BACKGROUND: returns status "generating"; the page polls the guide."""
    g = db.get(SavedGuide, guide_id)
    if not g or g.tenant_id != user.tenant_id:
        raise HTTPException(404, "Saved guide not found")
    g.status = "generating"
    g.error = ""
    db.add(g)
    db.commit()
    background.add_task(_run_simplify_guide_job, guide_id)
    audit(db, actor=user, action="update", entity_type="saved_guide",
          entity_id=guide_id, purpose="simplify_language")
    return {"guide_id": guide_id, "status": "generating"}


# --- Coach Home (command center) + Teachers hub -------------------------------

@router.get("/home")
def coach_home(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """The command-center landing: school-goal snapshot, teachers to watch
    (lowest % at Level 3+), open follow-ups (next-step notes), and quick counts.
    Composed from the existing reports so there is a single source of truth."""
    from datetime import date as _date
    from app.routers.reports import school_goal as _school_goal
    from app.routers.reports import teachers as _teachers_report

    goal = _school_goal(db=db, user=user)
    tr = _teachers_report(db=db, user=user)
    teachers = tr.get("teachers", [])
    # "Teachers to watch": those with data, lowest % Level 3+ first.
    with_data = [t for t in teachers if t.get("pct_level_3_plus") is not None]
    watch = sorted(with_data, key=lambda t: t["pct_level_3_plus"])[:6]

    # Open follow-ups (next steps not done), soonest due first.
    notes = db.query(CoachNote).filter(
        CoachNote.tenant_id == user.tenant_id,
        CoachNote.kind == "next_step",
        CoachNote.done == False).all()  # noqa: E712
    tname = {u.id: u.name for u in db.query(User).filter(
        User.tenant_id == user.tenant_id).all()}
    today = _date.today().isoformat()
    followups = sorted(
        [{"id": n.id, "teacher_id": n.teacher_id,
          "teacher": tname.get(n.teacher_id, ""), "body": n.body,
          "due_date": n.due_date, "overdue": bool(n.due_date and n.due_date < today)}
         for n in notes],
        key=lambda x: (x["due_date"] == "", x["due_date"]))

    from app.framework import current_week_focus, planning_week_focus
    return {
        "coach": {"name": user.name, "role": user.role},
        "today": today,
        "goal": goal,
        "teachers_to_watch": watch,
        "followups": followups,
        "this_week_lens": current_week_focus(),
        "planning_for": planning_week_focus(),
        "collab_meetings": _collab_context(db, user.tenant_id),
        "upcoming_dates": _upcoming_dates(db, user.tenant_id, within_days=45, limit=8),
        "upcoming_birthdays": _upcoming_birthdays(db, user.tenant_id, within_days=30, limit=10),
        "results_focus": _home_results_focus(db, user.tenant_id),
        "counts": {
            "teachers": tr.get("diagnostics", {}).get("teachers_with_students", 0),
            "students": active_students(db.query(Student).filter(
                Student.tenant_id == user.tenant_id)).count(),
            "classes": tr.get("diagnostics", {}).get("total_classes", 0),
        },
    }


@router.get("/teacher/{teacher_id}/hub")
def teacher_hub(
    teacher_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """The connected view for ONE teacher — pulls together their section code +
    Math/DI times (staff directory & schedule) and their class's topic-test
    results (average, weakest standard, most-missed) so the coach doesn't have
    to hop between Staff, Schedule and Assessments."""
    teacher = db.get(User, teacher_id)
    if not teacher or teacher.tenant_id != user.tenant_id:
        raise HTTPException(404, "Teacher not found")
    name = teacher.name or ""
    ln = _last_name(name)

    # Section + program + room (staff directory) and Math/DI times (schedule).
    by_name, by_section = _staff_index(db, user.tenant_id)
    staff = by_name.get(name.lower()) or by_name.get(ln)
    conn = _schedule_conn(db, user.tenant_id)
    sched = (conn.get(name.lower())
             or (conn.get((staff["section"] or "").strip().upper()) if staff else None)
             or {})

    # This teacher's class results across topic tests (matched by name).
    def _mine(tn: str) -> bool:
        tn = (tn or "").lower()
        return bool(tn) and (tn == name.lower() or _last_name(tn) == ln)

    form_ids = {r.form_id for r in db.query(TopicResult).filter(
        TopicResult.tenant_id == user.tenant_id).all() if _mine(r.teacher_name)}
    assessments = []
    for fid in form_ids:
        f = db.get(AssessmentForm, fid)
        if not f:
            continue
        a = _results_analysis(db, f)
        cls = next((c for c in a.get("classes", []) if _mine(c["teacher"])), None)
        if not cls:
            continue
        assessments.append({
            "form_id": f.id, "grade": f.grade, "topic": f.topic_code,
            "avg_percent": cls["avg_percent"], "color": cls["color"],
            "students": cls["students"],
            "weakest_standard": cls["by_standard"][0] if cls.get("by_standard") else None,
            "most_missed": cls.get("most_missed", [])[:4]})
    assessments.sort(key=lambda x: (x["grade"], x["topic"]))

    return {
        "teacher": {"id": teacher.id, "name": name},
        "staff": staff and {
            "section": staff.get("section"), "program": staff.get("program") or "Gen Ed",
            "room": staff.get("room"), "birthday": staff.get("birthday")},
        "schedule": {"math_times": sched.get("math_times", []),
                     "di_windows": sched.get("di_windows", [])},
        "assessments": assessments,
    }


@router.get("/teacher/{teacher_id}/notes")
def list_teacher_notes(
    teacher_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Coach notes / focus areas / next steps for one teacher, newest first."""
    rows = db.query(CoachNote).filter(
        CoachNote.tenant_id == user.tenant_id,
        CoachNote.teacher_id == teacher_id).order_by(
        CoachNote.created_at.desc()).all()
    return {"notes": [
        {"id": n.id, "kind": n.kind, "body": n.body, "due_date": n.due_date,
         "done": n.done,
         "created_at": n.created_at.isoformat() if n.created_at else ""}
        for n in rows]}


@router.post("/teacher/{teacher_id}/notes")
def add_teacher_note(
    teacher_id: str,
    payload: NoteIn,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    if not payload.body.strip():
        raise HTTPException(400, "Note text is required.")
    teacher = db.get(User, teacher_id)
    if not teacher or teacher.tenant_id != user.tenant_id:
        raise HTTPException(404, "Teacher not found")
    kind = payload.kind if payload.kind in ("note", "focus", "next_step") else "note"
    n = CoachNote(tenant_id=user.tenant_id, teacher_id=teacher_id,
                  author_id=user.id, kind=kind, body=payload.body.strip(),
                  due_date=payload.due_date or "")
    db.add(n)
    db.commit()
    return {"id": n.id, "kind": n.kind, "body": n.body, "due_date": n.due_date,
            "done": n.done,
            "created_at": n.created_at.isoformat() if n.created_at else ""}


@router.patch("/notes/{note_id}")
def toggle_note(
    note_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Mark a next-step follow-up done / not-done."""
    n = db.get(CoachNote, note_id)
    if not n or n.tenant_id != user.tenant_id:
        raise HTTPException(404, "Note not found")
    n.done = not n.done
    db.add(n)
    db.commit()
    return {"id": n.id, "done": n.done}


@router.delete("/notes/{note_id}")
def delete_note(
    note_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    n = db.get(CoachNote, note_id)
    if not n or n.tenant_id != user.tenant_id:
        raise HTTPException(404, "Note not found")
    db.delete(n)
    db.commit()
    return {"deleted": True}


# --- Key dates (school calendar the coach must stay ahead of) ------------------

@router.get("/dates")
def list_key_dates(
    category: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """All key dates, chronological, with computed days-until."""
    from datetime import date as _date
    q = db.query(KeyDate).filter(KeyDate.tenant_id == user.tenant_id)
    if category:
        q = q.filter(KeyDate.category == category)
    rows = q.order_by(KeyDate.date).all()
    today = _date.today().isoformat()
    return {"dates": [_date_row(d, today) for d in rows]}


@router.post("/dates")
def add_key_date(
    payload: KeyDateIn,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    if not payload.title.strip() or not payload.date:
        raise HTTPException(400, "A title and a date are required.")
    d = KeyDate(
        tenant_id=user.tenant_id, title=payload.title.strip(),
        category=payload.category or "custom", date=payload.date,
        end_date=payload.end_date or "", grade=payload.grade or "",
        note=payload.note or "", source="custom", created_by=user.id)
    db.add(d)
    db.commit()
    from datetime import date as _date
    return _date_row(d, _date.today().isoformat())


@router.delete("/dates/{date_id}")
def delete_key_date(
    date_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    d = db.get(KeyDate, date_id)
    if not d or d.tenant_id != user.tenant_id:
        raise HTTPException(404, "Date not found")
    db.delete(d)
    db.commit()
    return {"deleted": True}


@router.get("/guides/{guide_id}/summary")
def guide_coach_summary(
    guide_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """The Coach One-Pager for a saved guide: the essentials to present in
    planning, plus a short 'how to present it' narrative."""
    from app.coach_summary import build_coach_summary
    from app.ai import coach_one_pager_narrative

    g = db.get(SavedGuide, guide_id)
    if not g or g.tenant_id != user.tenant_id:
        raise HTTPException(404, "Saved guide not found")
    _guard_ready(db, g)
    summary = build_coach_summary(g.content)
    narrative = coach_one_pager_narrative(summary)
    lens = _guide_framework_lens(db, user.tenant_id, g.grade_level, g.topic_code)
    return {"id": g.id, "title": g.title, "summary": summary,
            "narrative": narrative, "framework_lens": lens}


@router.get("/guides/{guide_id}/summary.docx")
def guide_coach_summary_docx(
    guide_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Download the Coach One-Pager as a printable Word document."""
    from app.coach_summary import build_coach_summary
    from app.ai import coach_one_pager_narrative
    from app.export_docx import coach_summary_to_docx

    g = db.get(SavedGuide, guide_id)
    if not g or g.tenant_id != user.tenant_id:
        raise HTTPException(404, "Saved guide not found")
    summary = build_coach_summary(g.content)
    narrative = coach_one_pager_narrative(summary)
    lens = _guide_framework_lens(db, user.tenant_id, g.grade_level, g.topic_code)
    data = coach_summary_to_docx(summary, narrative, lens)
    fname = f"CoachOnePager_{(g.topic_code or 'guide').replace(' ', '')}.docx"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.get("/guides/{guide_id}/template")
def guide_planning_template(
    guide_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """The teacher WALKOUT for a guide: a fillable gradual-release planning
    template with Tier 2 / Tier 3 vocabulary, so teachers internalize the guide
    by planning their own lesson in the same frame."""
    g = db.get(SavedGuide, guide_id)
    if not g or g.tenant_id != user.tenant_id:
        raise HTTPException(404, "Saved guide not found")
    _guard_ready(db, g)
    return {"id": g.id, "title": g.title, "template": _build_template(db, g)}


@router.get("/guides/{guide_id}/template.docx")
def guide_planning_template_docx(
    guide_id: str,
    example: bool = Query(False),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Download the teacher planning-template walkout as a fillable Word doc.
    Pass example=1 for a filled sample (cells worked from the guide)."""
    from app.export_docx import template_to_docx

    g = db.get(SavedGuide, guide_id)
    if not g or g.tenant_id != user.tenant_id:
        raise HTTPException(404, "Saved guide not found")
    _guard_ready(db, g)
    try:
        data = template_to_docx(_build_template(db, g), filled=example)
    except Exception as e:  # a data-shape issue shouldn't hang the download
        raise HTTPException(500, f"Could not build the template: "
                                 f"{type(e).__name__}: {str(e)[:200]}")
    suffix = "Example" if example else ""
    fname = f"PlanningTemplate{suffix}_{(g.topic_code or 'guide').replace(' ', '')}.docx"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# --- Tier 2 academic vocabulary (this year's focus) ---------------------------

@router.get("/tier2")
def tier2_vocabulary(
    grade: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Tier 2 academic vocabulary mined from the STANDARDS, per grade — the
    cross-curricular words (determine, explain, justify …) that appear in the
    question stems. This year's focus; integrated into guides and templates."""
    from app.tier2_vocab import tier2_for_standards
    grades = [grade] if grade else ["K", "1", "2", "3"]
    out = {}
    for g in grades:
        out[g] = tier2_for_standards(_standards_as_dicts(db, g))
    return {"by_grade": out,
            "note": "Power Words = academic words used across every subject (the "
                    "school's focus this year). Tier 3 = subject-specific."}


# --- DI Focus: connect a weak standard to Tier 2, missed items & a reteach plan

@router.get("/framework")
def get_framework(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """The Framework of Effective Instruction (6 components, expert elaboration),
    this week's coaching lens, and the year-long weekly focus plan."""
    from app.framework import (load_framework, current_week_focus,
                               planning_week_focus, WEEKLY_FOCUS)
    fw = load_framework()
    plan = [{"week": w, "component_key": k, "focus": f, "why": y}
            for (w, k, f, y) in WEEKLY_FOCUS]
    return {"framework": fw, "this_week": current_week_focus(),
            "planning_for": planning_week_focus(), "weekly_plan": plan}


# --- Collaborative planning (CPT) A/B rotation --------------------------------

@router.get("/collab")
def get_collab(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """The math collaborative-planning A/B rotation, this week's A/B side, and
    host suggestions from this year's teachers."""
    rows = db.query(CollabMeeting).filter(
        CollabMeeting.tenant_id == user.tenant_id).all()
    by_week = {"A": [], "B": []}
    for m in sorted(rows, key=lambda x: (x.day, x.time)):
        by_week.setdefault(m.week, []).append({
            "id": m.id, "week": m.week, "day": m.day, "time": m.time,
            "grade": m.grade, "group": m.group, "host": m.host, "note": m.note})
    return {"by_week": by_week, "current_week": _ab_week(db, user.tenant_id),
            "suggestions": _collab_host_suggestions(db, user.tenant_id),
            "has_data": bool(rows)}


@router.post("/collab/set-week")
def set_ab_week(
    week: str = Query(...),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Anchor the A/B rotation: 'this week is A' (or B). It alternates weekly."""
    from datetime import date, timedelta
    letter = "A" if str(week).upper().startswith("A") else "B"
    today = date.today()
    monday = (today - timedelta(days=today.weekday())).isoformat()
    s = db.query(AppSetting).filter(
        AppSetting.tenant_id == user.tenant_id, AppSetting.key == "ab_anchor").first()
    if not s:
        s = AppSetting(tenant_id=user.tenant_id, key="ab_anchor", value={})
        db.add(s)
    s.value = {"date": monday, "letter": letter}
    db.commit()
    return {"current_week": letter}


@router.post("/collab/load")
def load_collab(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Load the standard A/B rotation template (times/grades/groups), replacing
    any existing meetings. Hosts start blank — assign this year's teachers."""
    import json as _json
    from pathlib import Path
    path = Path(__file__).parent.parent / "data" / "collab_planning.json"
    data = _json.loads(path.read_text())
    # This year's math teachers per grade — used to keep only host hints for
    # teachers who actually teach that grade this year (carry-overs).
    sugg = _collab_host_suggestions(db, user.tenant_id)

    def _valid_host(grade, hint):
        if not hint:
            return ""
        names = set((sugg.get(grade, {}).get("Gen Ed", [])) +
                    (sugg.get(grade, {}).get("ASD", [])))
        return hint if hint in names else ""

    db.query(CollabMeeting).filter(
        CollabMeeting.tenant_id == user.tenant_id).delete()
    n = 0
    filled = 0
    for m in data.get("meetings", []):
        host = _valid_host(m.get("grade", ""), m.get("host_hint", ""))
        if host:
            filled += 1
        db.add(CollabMeeting(
            tenant_id=user.tenant_id, week=m.get("week", "A"), day=m.get("day", ""),
            time=m.get("time", ""), grade=m.get("grade", ""), group=m.get("group", ""),
            host=host))
        n += 1
    db.commit()
    return {"loaded": n, "hosts_prefilled": filled}


@router.post("/collab")
def add_collab(payload: CollabIn, db: Session = Depends(get_db),
               user: User = Depends(_require_coach)):
    m = CollabMeeting(tenant_id=user.tenant_id, week=payload.week or "A",
                      day=payload.day, time=payload.time, grade=payload.grade,
                      group=payload.group, host=payload.host, note=payload.note)
    db.add(m)
    db.commit()
    return {"id": m.id}


@router.patch("/collab/{mid}")
def update_collab(mid: str, payload: CollabIn, db: Session = Depends(get_db),
                  user: User = Depends(_require_coach)):
    m = db.get(CollabMeeting, mid)
    if not m or m.tenant_id != user.tenant_id:
        raise HTTPException(404, "Meeting not found")
    for f in ("week", "day", "time", "grade", "group", "host", "note"):
        v = getattr(payload, f)
        if v is not None:
            setattr(m, f, v)
    db.add(m)
    db.commit()
    return {"id": m.id, "host": m.host}


@router.delete("/collab/{mid}")
def delete_collab(mid: str, db: Session = Depends(get_db),
                  user: User = Depends(_require_coach)):
    m = db.get(CollabMeeting, mid)
    if not m or m.tenant_id != user.tenant_id:
        raise HTTPException(404, "Meeting not found")
    db.delete(m)
    db.commit()
    return {"deleted": True}


# --- Framework applied to a specific grade + topic ---------------------------

@router.post("/framework/for-topic")
def framework_for_topic(
    payload: FrameworkTopicIn,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Script how a framework component applies to a specific grade+topic, save
    it, and return it. Defaults to the week's planning lens if none given."""
    from app.framework import component_map, planning_week_focus
    from app.ai import generate_framework_application

    topic = db.query(PacingTopic).filter(
        PacingTopic.tenant_id == user.tenant_id,
        PacingTopic.grade_level == payload.grade,
        PacingTopic.topic_code == payload.topic_code).first()
    if not topic:
        raise HTTPException(404, "Topic not found for that grade.")

    comps = component_map()
    key = payload.component_key
    wf = planning_week_focus()
    if not key or key not in comps:
        key = wf["component_key"]
    component = comps.get(key, {})
    standards = _resolve_standards(db, topic.benchmarks) if topic.benchmarks else []

    content = generate_framework_application(
        component, payload.grade, f"{topic.topic_code}: {topic.name}",
        standards, wf["focus"])

    rec = FrameworkApplication(
        tenant_id=user.tenant_id, grade=payload.grade, topic_code=topic.topic_code,
        topic_name=topic.name, component_key=key,
        component_name=component.get("name", key), week_focus=wf["focus"],
        content=content, ai_generated=bool(content.get("ai_generated")),
        created_by=user.id)
    db.add(rec)
    db.commit()
    return {"id": rec.id, "grade": payload.grade, "topic_code": topic.topic_code,
            "topic_name": topic.name, "component_key": key,
            "component_name": component.get("name", key),
            "week_focus": wf["focus"], "content": content}


@router.get("/framework/applications")
def list_framework_applications(
    grade: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    q = db.query(FrameworkApplication).filter(
        FrameworkApplication.tenant_id == user.tenant_id)
    if grade:
        q = q.filter(FrameworkApplication.grade == grade)
    rows = q.order_by(FrameworkApplication.created_at.desc()).all()
    return {"applications": [
        {"id": r.id, "grade": r.grade, "topic_code": r.topic_code,
         "topic_name": r.topic_name, "component_key": r.component_key,
         "component_name": r.component_name, "week_focus": r.week_focus,
         "content": r.content, "ai_generated": r.ai_generated,
         "created_at": r.created_at.isoformat() if r.created_at else ""}
        for r in rows]}


@router.delete("/framework/applications/{app_id}")
def delete_framework_application(
    app_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    r = db.get(FrameworkApplication, app_id)
    if not r or r.tenant_id != user.tenant_id:
        raise HTTPException(404, "Not found")
    db.delete(r)
    db.commit()
    return {"deleted": True}
