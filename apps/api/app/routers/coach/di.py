"""Coach /di endpoints (split from coach.py)."""
# Route handlers for this domain. Split out of the original coach.py.
# `_common` holds the shared router, helpers and request models.
from app.routers.coach._common import *  # noqa: F401,F403


@router.get("/di-focus")
def di_focus(
    grade: str = Query(...),
    standard: str = Query(...),
    form_id: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Everything to plan DI for ONE weak standard, in one place: the standard's
    description + Level-3 ALD, its Tier 2 academic words, the most-missed
    questions on it, and a Red/Yellow/Green ACES reteach scaffold."""
    from app.tier2_vocab import tier2_for_standards

    sd = _resolve_standards(db, [standard])
    s = sd[0] if sd else {"code": standard, "description": ""}
    tier2 = [e["word"] for e in tier2_for_standards([s])]
    ald3 = (s.get("alds") or {}).get("level3", "")

    # Most-missed questions on this standard (a specific test, or across the grade).
    missed: list = []
    forms = db.query(AssessmentForm).filter(
        AssessmentForm.tenant_id == user.tenant_id,
        AssessmentForm.grade == grade)
    if form_id:
        forms = forms.filter(AssessmentForm.id == form_id)
    for f in forms.all():
        a = _results_analysis(db, f)
        for m in a.get("most_missed", []):
            if m.get("standard") == standard:
                missed.append({**m, "topic": f.topic_code})
    missed.sort(key=lambda m: -m.get("miss_pct", 0))

    return {
        "grade": grade,
        "standard": {"code": s.get("code", standard),
                     "description": s.get("description", ""),
                     "ald_level3": ald3,
                     "clarifications": s.get("clarifications", [])[:3]},
        "tier2": tier2,
        "most_missed": missed[:6],
        "scaffold": _aces_scaffold(s.get("description", ""), tier2),
    }


# --- DI packets: three rotation tiers grounded in the B1G-M standard ---------

# The school's DI Rotation Chart: score band -> tier, and the 7-day station
# rotation (i-Ready / TLC teacher-led / IXL-Skill Trainer-Independent Practice /
# OPM / Data Chat). tlc_sessions = how many teacher-led touches that tier gets,
# which drives how many scripted reteach sessions its packet carries.
@router.get("/di-grouping")
def di_grouping(
    form_id: str = Query(...),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Recommend which classes can share ONE DI packet vs. need their own, from
    what each class actually missed on this test. Saves generating duplicates."""
    f = db.get(AssessmentForm, form_id)
    if not f or f.tenant_id != user.tenant_id:
        raise HTTPException(404, "Assessment not found")
    return {"grade": f.grade, "form_id": f.id, "clusters": _di_grouping(db, f)}


@router.post("/di-packets")
def create_di_packets(
    req: _DiPacketReq,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Start background generation of the three-tier DI packet for one benchmark,
    grade-wide or for a single class (teacher). Returns a packet_id to poll."""
    scope = f" · {req.teacher}" if req.teacher else ""
    title = (f"Enrichment — Grade {req.grade} · Dig Deeper{scope}" if req.enrichment
             else f"DI Packets — Grade {req.grade} · {req.standard}{scope}")
    rec = DiPacket(
        tenant_id=user.tenant_id, grade_level=req.grade, standard=req.standard,
        form_id=req.form_id, teacher=req.teacher, created_by=user.id,
        status="generating", title=title,
        content={"standard": req.standard, "grade_level": req.grade,
                 "teacher": req.teacher, "enrichment": req.enrichment, "tiers": []})
    db.add(rec)
    db.commit()
    if req.enrichment:
        background.add_task(_run_enrichment_packet_job, rec.id, req.grade,
                            req.form_id, req.teacher, req.number_max)
    else:
        background.add_task(_run_di_packet_job, rec.id, req.grade, req.standard,
                            req.form_id, req.teacher, req.asd, req.number_max)
    audit(db, actor=user, action="generate", entity_type="di_packet",
          entity_id=rec.id, purpose="di_packets")
    return {"packet_id": rec.id, "status": "generating"}


@router.patch("/di-packets/{packet_id}/problem")
def edit_review_problem(
    packet_id: str,
    req: _ProblemEditReq,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Edit ONE problem in a review packet in place (teacher fix: reword, change
    the answer/choices, tweak a model field) without regenerating anything."""
    from sqlalchemy.orm.attributes import flag_modified
    rec = _review_rec(db, user, packet_id)
    loc = _review_locate(rec.content, req)
    if not loc:
        raise HTTPException(404, "Problem not found")
    _std, item = loc
    merged = {**item, **{k: v for k, v in (req.patch or {}).items()}}
    if merged.get("choices"):
        _ensure_answer_in_choices(merged, "edit")
    merged["edited"] = True  # a teacher touched it (future: full-regen won't replace)
    _review_store(rec.content, req, merged)
    flag_modified(rec, "content")
    db.add(rec)
    db.commit()
    audit(db, actor=user, action="edit", entity_type="di_packet",
          entity_id=rec.id, purpose="review_problem_edit")
    return {"ok": True, "item": merged}


@router.post("/di-packets/{packet_id}/problem/regenerate")
def regenerate_review_problem(
    packet_id: str,
    req: _ProblemRef,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Reroll ONE problem in a review packet via the AI — same standard, model and
    number range — so a single bad problem can be replaced without redoing the
    whole packet."""
    from sqlalchemy.orm.attributes import flag_modified
    rec = _review_rec(db, user, packet_id)
    loc = _review_locate(rec.content, req)
    if not loc:
        raise HTTPException(404, "Problem not found")
    std_block, item = loc
    code = std_block.get("code") or ""
    sd = _resolve_standards(db, [code]) if code else []
    standard = sd[0] if sd else {"code": code,
                                 "description": std_block.get("description", "")}
    model = item.get("model") or std_block.get("suggested_model") or ""
    kind = "worked" if req.slot == "worked" else "practice"
    newp = regenerate_one_problem(
        standard, rec.grade_level, model=model, kind=kind,
        number_max=rec.content.get("number_max"))
    if not newp:
        raise HTTPException(502, "Could not regenerate this problem — the AI is off "
                                 "or returned nothing. Try again.")
    if model and not newp.get("model"):
        newp["model"] = model
    if newp.get("choices"):
        _ensure_answer_in_choices(newp, "regen")
    _review_store(rec.content, req, newp)
    flag_modified(rec, "content")
    db.add(rec)
    db.commit()
    audit(db, actor=user, action="generate", entity_type="di_packet",
          entity_id=rec.id, purpose="review_problem_regen")
    return {"ok": True, "item": newp}


@router.post("/di-packets/{packet_id}/approve")
def approve_packet(
    packet_id: str,
    req: _ApproveReq,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Mark a packet classroom-ready (or clear it). Stored on the packet so the
    badge persists and others can see it was reviewed by a coach."""
    from sqlalchemy.orm.attributes import flag_modified
    import datetime as _dt
    rec = db.get(DiPacket, packet_id)
    if not rec or rec.tenant_id != user.tenant_id:
        raise HTTPException(404, "Packet not found")
    if not isinstance(rec.content, dict):
        raise HTTPException(400, "Packet has no content to approve.")
    rec.content["_approved"] = ({"by": user.name or user.email,
                                 "at": _dt.datetime.utcnow().isoformat()}
                                if req.approved else None)
    flag_modified(rec, "content")
    db.add(rec)
    db.commit()
    audit(db, actor=user, action="approve", entity_type="di_packet",
          entity_id=rec.id, purpose="packet_approval")
    return {"ok": True, "approved": rec.content["_approved"]}


@router.get("/packets")
def list_packets(
    limit: int = Query(40),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """A library of the coach's generated packets (DI + PM2 review), newest first,
    so a long job survives a page close and past packets are easy to reopen."""
    rows = (db.query(DiPacket)
            .filter(DiPacket.tenant_id == user.tenant_id)
            .order_by(DiPacket.created_at.desc())
            .limit(max(1, min(limit, 100))).all())
    out = []
    for r in rows:
        c = r.content if isinstance(r.content, dict) else {}
        fmt = c.get("format") or ("enrichment" if c.get("enrichment") else "di")
        out.append({
            "id": r.id, "title": r.title, "status": r.status, "error": r.error,
            "grade": r.grade_level, "standard": r.standard, "teacher": r.teacher,
            "format": fmt, "ai_generated": r.ai_generated,
            "created_at": r.created_at.isoformat() if r.created_at else None})
    return {"packets": out}


@router.get("/di-packets/{packet_id}")
def get_di_packets(
    packet_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    rec = db.get(DiPacket, packet_id)
    if not rec or rec.tenant_id != user.tenant_id:
        raise HTTPException(404, "DI packet not found")
    _recover_stale_guide(db, rec, minutes=15)
    return {"id": rec.id, "status": rec.status, "error": rec.error,
            "title": rec.title, "ai_generated": rec.ai_generated,
            "content": rec.content}


@router.get("/di-packets/{packet_id}/html")
def di_packets_html(
    packet_id: str,
    dl: int = Query(0),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """The printable student packet — visual models drawn per benchmark. Opened
    in a new tab and printed straight from the browser; with dl=1 it downloads as
    a self-contained .html file (open it, then print or Save as PDF)."""
    from app.export_html import render_di_packet_html
    rec = db.get(DiPacket, packet_id)
    if not rec or rec.tenant_id != user.tenant_id:
        raise HTTPException(404, "DI packet not found")
    if rec.status != "ready":
        raise HTTPException(409, "Packets are not ready yet.")
    headers = {}
    if dl:
        fn = f"DI-Packet-G{rec.grade_level}-{rec.standard}.html"
        headers["Content-Disposition"] = f'attachment; filename="{fn}"'
    try:
        html = render_di_packet_html(rec.content)
    except Exception as e:
        raise HTTPException(500, "This packet couldn't be opened — one of its "
                                 "problems is malformed. Try the 'Fix a problem' "
                                 "panel to reroll it, or regenerate the packet. "
                                 f"[{type(e).__name__}]")
    return Response(content=html, media_type="text/html", headers=headers)


@router.get("/di-packets/{packet_id}/pdf")
def di_packets_pdf(
    packet_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """The packet as a real PDF (rendered from the same print HTML by headless
    Chromium) so teachers can just open it. If Chromium is unavailable the
    download falls back to the self-contained HTML instead of failing."""
    from app.export_html import render_di_packet_html, render_di_packet_pdf
    rec = db.get(DiPacket, packet_id)
    if not rec or rec.tenant_id != user.tenant_id:
        raise HTTPException(404, "DI packet not found")
    if rec.status != "ready":
        raise HTTPException(409, "Packets are not ready yet.")
    tc = (rec.content or {}).get("topic_code", "") if isinstance(rec.content, dict) else ""
    tc_slug = tc.replace(" ", "-").replace("/", "-").strip("-")
    base = (f"DI-Packet-G{rec.grade_level}"
            + (f"-{tc_slug}" if tc_slug else "")
            + f"-{rec.standard}")
    try:
        pdf = render_di_packet_pdf(rec.content)
    except Exception as e:
        raise HTTPException(500, "This packet couldn't be rendered to PDF — one of "
                                 "its problems is malformed. Try the 'Fix a problem' "
                                 "panel to reroll it, or regenerate the packet. "
                                 f"[{type(e).__name__}]")
    if pdf:
        return Response(
            content=pdf, media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{base}.pdf"'})
    # Fallback: serve the HTML download so the coach still gets a file.
    return Response(
        content=render_di_packet_html(rec.content), media_type="text/html",
        headers={"Content-Disposition": f'attachment; filename="{base}.html"',
                 "X-PDF-Fallback": "chromium-unavailable"})


# --- Master schedule: math times & Math-DI windows ---------------------------

