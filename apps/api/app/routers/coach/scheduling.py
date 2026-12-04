"""Coach /scheduling endpoints (split from coach.py)."""
# Route handlers for this domain. Split out of the original coach.py.
# `_common` holds the shared router, helpers and request models.
from app.routers.coach._common import *  # noqa: F401,F403


@router.post("/schedule/import")
async def import_schedule(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Upload the school master schedule (.xlsx). Parses each K-3 teacher's math
    times and their Science/Social-Studies (Math-DI) windows, replacing any
    previously imported schedule for this school."""
    from app.schedule_import import parse_master_schedule, to_blocks

    data = await file.read()
    if len(data) > _MAX_DOC_BYTES:
        raise HTTPException(400, "File is larger than the 25 MB limit.")
    res = parse_master_schedule(data)
    if not res["teachers"]:
        raise HTTPException(
            400, f"Could not read the schedule: {res.get('reason')}. Upload the "
                 "Avocado Master Schedule .xlsx (with the K-3 grade sheets).")
    db.query(ScheduleBlock).filter(
        ScheduleBlock.tenant_id == user.tenant_id).delete()
    n = 0
    for row in to_blocks(res["teachers"]):
        db.add(ScheduleBlock(
            tenant_id=user.tenant_id, grade=row["grade"], room=row["room"],
            program=row.get("program", ""), teacher_name=row["teacher"],
            day=row["day"], kind=row["kind"], subject=row["subject"],
            start_time=row["start"], end_time=row["end"]))
        n += 1
    db.commit()
    audit(db, actor=user, action="import", entity_type="schedule",
          purpose="master_schedule_import")
    math_teachers = sum(1 for t in res["teachers"] if t["teaches_math"])
    return {"teachers": len(res["teachers"]), "math_teachers": math_teachers,
            "blocks": n, "sheets": res["sheets_used"]}


@router.get("/schedule")
def get_schedule(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """The parsed math + Math-DI schedule, grouped by grade and teacher."""
    return {"by_grade": _schedule_grouped(db, user.tenant_id)}


@router.get("/schedule/visit-plan")
def schedule_visit_plan(
    kind: str = Query("math"),
    minutes: int = Query(30),
    grade: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """A suggested conflict-free week: one visit per math teacher during a math
    block (kind=math) or their DI window (kind=di)."""
    from app.schedule_import import build_visit_plan
    if kind not in ("math", "di"):
        kind = "math"
    minutes = max(10, min(90, minutes))
    grouped = _schedule_grouped(db, user.tenant_id)
    plan = build_visit_plan(grouped, kind=kind, minutes=minutes, grade=grade or None)
    return {"kind": kind, "minutes": minutes, "grade": grade, "visits": plan}


