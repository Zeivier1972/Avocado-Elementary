"""Coach /review endpoints (split from coach.py)."""
# Route handlers for this domain. Split out of the original coach.py.
# `_common` holds the shared router, helpers and request models.
from app.routers.coach._common import *  # noqa: F401,F403


@router.get("/review-scope")
def review_scope(
    grade: str = Query(...),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Preview the standards a PM2 review for this grade would cover — the union of
    every topic test + FAST benchmark assessed so far, grouped by domain and
    ordered weakest-first — so the teacher sees the scope before generating."""
    domains, coverage = _review_scope(db, user.tenant_id, grade)
    total = sum(len(d["standards"]) for d in domains)
    out = [{"name": d["name"], "strand": d["strand"],
            "standards": [{"code": s["code"], "description": s.get("description", ""),
                           "weak_pct": s.get("weak_pct"), "source": s.get("source")}
                          for s in d["standards"]]}
           for d in domains]
    return {"grade": grade, "domains": out, "standards_total": total,
            "coverage": coverage}


@router.post("/review-packets")
def create_review_packet(
    req: _ReviewReq,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Start background generation of the cumulative PM2 review packet for a grade
    (every standard tested so far). Returns a packet_id to poll — reuses the DI
    packet poll/HTML/PDF endpoints."""
    # Length modes (knobs on the request still override the preset):
    #   full    — every standard, full practice (default)
    #   light   — every standard, ONE problem each + compact (covers all, short)
    #   focused — only the ~10 weakest standards (shortest)
    mode = (req.mode or ("focused" if req.condensed else "full")).lower()
    if mode not in ("full", "light", "focused"):
        mode = "full"
    if mode == "light":
        max_standards = req.max_standards          # None = ALL standards
        practice_per = req.practice_per or 1
        compact = True
    elif mode == "focused":
        max_standards = req.max_standards if req.max_standards is not None else 10
        practice_per = req.practice_per or 2
        compact = True
    else:  # full
        max_standards = req.max_standards
        practice_per = req.practice_per
        compact = False
    reference_charts = (req.reference_charts if req.reference_charts is not None
                        else (mode == "full"))
    title = {
        "light": f"PM2 Review — Grade {req.grade} · all standards, short",
        "focused": f"PM2 Review — Grade {req.grade} · condensed "
                   f"({max_standards or 10} weakest)",
    }.get(mode, f"PM2 Review — Grade {req.grade} · all standards tested")
    rec = DiPacket(
        tenant_id=user.tenant_id, grade_level=req.grade,
        standard="PM2 Cumulative Review", form_id="", teacher="",
        created_by=user.id, status="generating",
        title=title,
        content={"format": "review", "grade_level": req.grade, "domains": []})
    db.add(rec)
    db.commit()
    background.add_task(_run_review_packet_job, rec.id, req.grade, req.number_max,
                        max_standards, practice_per, compact, reference_charts)
    audit(db, actor=user, action="generate", entity_type="di_packet",
          entity_id=rec.id, purpose="review_packet")
    return {"packet_id": rec.id, "status": "generating"}


# --- Fix ONE problem without regenerating the whole packet (PM2 review) --------

