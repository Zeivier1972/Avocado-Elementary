"""Coach /imports endpoints (split from coach.py)."""
# Route handlers for this domain. Split out of the original coach.py.
# `_common` holds the shared router, helpers and request models.
from app.routers.coach._common import *  # noqa: F401,F403


@router.post("/import/detect")
async def import_detect(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Say what an uploaded file IS, with a short preview, WITHOUT importing it —
    so the smart-import dropzone can show 'Detected: … — N students. Import?'
    before anything is committed."""
    from app.import_detect import classify
    data = await file.read()
    return {"filename": file.filename, **classify(data, file.filename or "")}


@router.post("/staff/import")
async def import_staff(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """Upload the Staff Roster (.xlsx). Builds the section↔teacher directory
    (section code, grade, program, room, math role, birthday), replacing any
    previously imported staff for this school. Names live in the DB only."""
    from app.staff_import import parse_staff_roster

    data = await file.read()
    if len(data) > _MAX_DOC_BYTES:
        raise HTTPException(400, "File is larger than the 25 MB limit.")
    res = parse_staff_roster(data)
    if not res["staff"]:
        raise HTTPException(
            400, f"Could not read the roster: {res.get('reason')}. Upload the "
                 "Staff Roster .xlsx (with the CLASSROOM TEACHERS sheet).")
    db.query(StaffMember).filter(StaffMember.tenant_id == user.tenant_id).delete()
    math_n = 0
    for s in res["staff"]:
        if s["teaches_math"]:
            math_n += 1
        db.add(StaffMember(
            tenant_id=user.tenant_id, section=s["section"], grade=s["grade"],
            program=s["program"], name=s["name"], room=s["room"], role=s["role"],
            teaches_math=s["teaches_math"], ext=s["ext"], birthday=s["birthday"]))
    db.commit()
    audit(db, actor=user, action="import", entity_type="staff",
          purpose="staff_roster_import")
    return {"staff": len(res["staff"]), "math_teachers": math_n}


@router.get("/staff")
def get_staff(
    db: Session = Depends(get_db),
    user: User = Depends(_require_coach),
):
    """The staff/section directory grouped by grade — whose class each code is."""
    by_grade = _staff_grouped(db, user.tenant_id)
    total = sum(len(v) for v in by_grade.values())
    return {"by_grade": by_grade, "total": total}


# --- Topic-test blueprints & standards-assessed tracking ----------------------

