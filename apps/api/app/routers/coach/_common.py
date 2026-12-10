"""Coach section — collaborative planning: pacing calendar + PLC agendas."""
import io

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from sqlalchemy.orm import Session

from pydantic import BaseModel

from app.ai import (
    ai_diagnostics,
    ask_assistant,
    generate_di_packets,
    generate_enrichment_packet,
    generate_planning_guide,
    generate_plc_agenda,
    generate_review_packet,
    generate_target_the_misses,
    regenerate_one_problem,
    simplify_guide_text,
)
from app.export_docx import guide_to_docx
from app.db.session import get_db
from app.deps import audit, get_current_user
from app.models import (
    AppSetting,
    AssessmentForm,
    AssessmentItem,
    CalendarEntry,
    ChatMessage,
    ClassRoom,
    CoachNote,
    CollabMeeting,
    DiPacket,
    District,
    Enrollment,
    FrameworkApplication,
    KeyDate,
    PacingTopic,
    PlanningDocument,
    PlcAgenda,
    SavedGuide,
    ScheduleBlock,
    School,
    StaffMember,
    Standard,
    Student,
    active_students,
    StudentAssessment,
    StudentBenchmarkResult,
    TopicResult,
    User,
)
from app.routers.pacing import _resolve_standards
from app import norm

router = APIRouter(prefix="/coach", tags=["coach"])

COACH_ROLES = {"reading_coach", "math_coach", "instructional_coach",
               "principal", "ap", "district_admin"}


def _require_coach(user: User = Depends(get_current_user)) -> User:
    if user.role not in COACH_ROLES:
        raise HTTPException(403, "Coach/leadership role required")
    return user


def _assessment_note(grade_level: str, topic_code: str) -> str:
    """A human 'administer by <date>' note from the district schedule, or ''."""
    from datetime import date as _date
    from app.assessment_schedule import lookup as _lookup
    row = _lookup(grade_level, topic_code)
    ab = (row or {}).get("administer_by")
    if not ab:
        return ""
    try:
        d = _date.fromisoformat(ab)
        return f"{topic_code} Assessment — administer by {d.strftime('%b %d, %Y')}"
    except ValueError:
        return ""


def _save_guide(db, user, grade_level, topic_code, subject, guide,
                status="ready") -> str:
    """Persist a generated guide so it survives navigating away.

    Upserts on (grade, topic, subject, title): re-generating the SAME guide (or a
    double-click) REPLACES the existing one instead of stacking an identical copy
    in 'Saved Planning Guides'. A genuinely different guide (different title — e.g.
    a different topic) is still saved separately."""
    title = guide.get("title", "Planning Guide")
    subj = (subject or "MATH")
    existing = (db.query(SavedGuide).filter(
        SavedGuide.tenant_id == user.tenant_id,
        SavedGuide.grade_level == (grade_level or ""),
        SavedGuide.topic_code == (topic_code or ""),
        SavedGuide.subject == subj,
        SavedGuide.title == title)
        .order_by(SavedGuide.created_at.desc()).first())
    if existing:
        existing.content = guide
        existing.ai_generated = bool(guide.get("ai_generated"))
        existing.status = status
        db.add(existing)
        db.commit()
        return existing.id
    rec = SavedGuide(
        tenant_id=user.tenant_id, grade_level=grade_level or "",
        topic_code=topic_code or "", subject=subj,
        title=title, content=guide,
        ai_generated=bool(guide.get("ai_generated")), created_by=user.id,
        status=status)
    db.add(rec)
    db.commit()
    return rec.id


def _norm_guide_mode(raw: str) -> str:
    """Normalize a requested guide length to 'brief' | 'one_pager' | 'full'.
    'brief'/'short' => the short guide (key info per lesson, ~1 page each)."""
    g = (raw or "").lower().strip()
    if g in ("brief", "short"):
        return "brief"
    if g in ("one_pager", "onepager", "one-pager"):
        return "one_pager"
    return "full"


def _lesson_stubs(guide) -> list[dict]:
    """The lesson outline saved back onto a topic for the pacing calendar."""
    return [
        {"code": L.get("code", ""), "title": L.get("title", ""),
         "benchmarks": L.get("benchmarks", []), "focus": L.get("focus", "")}
        for L in (guide.get("lessons") or [])
    ]


def _run_pacing_guide_job(guide_id: str, text: str, benchmark_codes: list,
                          grade_level: str, subject: str, topic_name: str,
                          assessment_code: str, topic_id: str | None,
                          source_name: str = "", mode: str = "full"):
    """Generate a planning guide from pacing-guide text OUT OF BAND (several model
    calls, up to a couple of minutes) and write the result onto the pre-created
    SavedGuide, so the HTTP request that triggered it returns immediately. Runs in
    a threadpool with its own DB session."""
    from app.ai import generate_guide_from_pacing
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        standards = _resolve_standards(db, benchmark_codes) if benchmark_codes else []
        # Seed with lessons already parsed from the document (roadmap days), so a
        # long/multi-file upload can't collapse the guide to a plain template just
        # because the skeleton call struggled — the lesson LIST is guaranteed.
        seed_lessons = []
        if topic_id:
            _tp = db.get(PacingTopic, topic_id)
            if _tp and _tp.lessons:
                seed_lessons = [
                    {"code": L.get("code", ""), "title": L.get("title", ""),
                     "benchmarks": L.get("benchmarks", []),
                     "focus": L.get("focus", "")}
                    for L in _tp.lessons
                    if (L or {}).get("code") or (L or {}).get("kind") == "lesson"
                ]
        if not seed_lessons:
            # Fallback: parse a roadmap straight out of the generation text (works
            # for a combined 'all files' upload whose AIR carries the day table, and
            # for topics uploaded before roadmap parsing existed).
            try:
                from app.roadmap import parse_roadmap
                _r = parse_roadmap(text)
                if _r and _r.get("days"):
                    seed_lessons = [
                        {"code": d["code"], "title": d["title"],
                         "benchmarks": d["benchmarks"], "focus": d.get("focus", "")}
                        for d in _r["days"]
                        if d.get("code") or d.get("kind") == "lesson"
                    ]
            except Exception:
                seed_lessons = seed_lessons or []
        guide = generate_guide_from_pacing(
            text, standards, grade_level, subject or "MATH", topic_name, mode=mode,
            seed_lessons=seed_lessons)
        # Record WHAT this guide was built from so a mismatch (wrong file/topic)
        # is visible on the guide itself.
        guide["source_document"] = source_name
        guide["source_benchmarks"] = list(benchmark_codes or [])
        an = _assessment_note(grade_level, assessment_code)
        if an:
            guide.setdefault("quick_facts", {})["assessment_date"] = an
        if topic_id and guide.get("lessons"):
            topic = db.get(PacingTopic, topic_id)
            # Don't overwrite a roadmap-parsed lesson list: it carries the real
            # per-day DATES the calendar needs. Only fill lessons from the AI when
            # the topic has none with dates (a plain pacing guide, not a roadmap).
            if topic and not any((L or {}).get("date")
                                 for L in (topic.lessons or [])):
                topic.lessons = _lesson_stubs(guide)
                db.add(topic)
        rec = db.get(SavedGuide, guide_id)
        if rec:
            rec.content = guide
            rec.title = guide.get("title", rec.title)
            rec.ai_generated = bool(guide.get("ai_generated"))
            # An empty guide (no lessons) means generation couldn't produce the
            # lesson-by-lesson content — surface WHY instead of a silent blank.
            if not guide.get("lessons"):
                rec.status = "error"
                rec.error = guide.get("ai_status") or (
                    "No lessons could be built from this document. Turn on the AI "
                    "key (AI_PROVIDER=anthropic, AI_API_KEY, AI_MODEL) so the guide "
                    "can be written from your pacing guide.")
            else:
                rec.status = "ready"
                rec.error = ""
            db.add(rec)
        db.commit()
    except Exception as e:  # never let a background failure go silent
        db.rollback()
        rec = db.get(SavedGuide, guide_id)
        if rec:
            rec.status = "error"
            rec.error = f"{type(e).__name__}: {str(e)[:400]}"
            db.add(rec)
            db.commit()
    finally:
        db.close()


def _run_topic_guide_job(guide_id: str, topic_id: str):
    """Background generation for the topic-based guide (own DB session)."""
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        t = db.get(PacingTopic, topic_id)
        if not t:
            raise ValueError("Pacing topic not found")
        standards = _resolve_standards(db, t.benchmarks)
        topic_ctx = {
            "topic_code": t.topic_code, "chapter": t.chapter, "name": t.name,
            "grade_level": t.grade_level, "subject": t.subject, "quarter": t.quarter,
            "learning_target": t.learning_target,
            "success_criteria": t.success_criteria, "vocabulary": t.vocabulary,
            "time_frame": t.time_frame, "topic_focus": t.topic_focus,
            "ald_focus": t.ald_focus, "mtr_practices": t.mtr_practices,
            "materials": t.materials, "lessons": t.lessons,
            "assessment_date": _assessment_note(t.grade_level, t.topic_code),
        }
        guide = generate_planning_guide(topic_ctx, standards)
        rec = db.get(SavedGuide, guide_id)
        if rec:
            rec.content = guide
            rec.title = guide.get("title", rec.title)
            rec.ai_generated = bool(guide.get("ai_generated"))
            if not guide.get("lessons"):
                rec.status = "error"
                rec.error = guide.get("ai_status") or (
                    "No lessons on this topic yet. Turn on the AI key "
                    "(AI_PROVIDER=anthropic, AI_API_KEY, AI_MODEL), or upload the "
                    "topic's pacing guide and use 'Generate guide' on it.")
            else:
                rec.status = "ready"
                rec.error = ""
            db.add(rec)
        db.commit()
    except Exception as e:
        db.rollback()
        rec = db.get(SavedGuide, guide_id)
        if rec:
            rec.status = "error"
            rec.error = f"{type(e).__name__}: {str(e)[:400]}"
            db.add(rec)
            db.commit()
    finally:
        db.close()


def _run_simplify_guide_job(guide_id: str):
    """Rewrite an existing guide's prose into plain language in place (own DB
    session). Keeps every problem, number and equation exactly as written."""
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        rec = db.get(SavedGuide, guide_id)
        if not rec:
            raise ValueError("Saved guide not found")
        new_guide, changed, err = simplify_guide_text(rec.content or {})
        if err and changed == 0:
            rec.status = "error"
            rec.error = err
            db.add(rec)
            db.commit()
            return
        rec.content = new_guide
        rec.status = "ready"
        rec.error = ""
        db.add(rec)
        db.commit()
    except Exception as e:
        db.rollback()
        rec = db.get(SavedGuide, guide_id)
        if rec:
            rec.status = "error"
            rec.error = f"{type(e).__name__}: {str(e)[:400]}"
            db.add(rec)
            db.commit()
    finally:
        db.close()


class AssistantIn(BaseModel):
    message: str
    history: list[dict] = []


def _school_context(db: Session, user: User) -> dict:
    """A comprehensive, live snapshot of the whole system for the AI Coach —
    goal progress, per-teacher standing, pacing, saved guides, coaching notes,
    and upcoming key dates — so it can answer questions about what's actually
    happening. Student data stays aggregate/teacher-level (no student names)."""
    from datetime import date as _date
    from app.routers.reports import school_goal as _school_goal
    from app.routers.reports import teachers as _teachers_report

    tenant_id = user.tenant_id
    school = db.query(School).filter(School.tenant_id == tenant_id).first()
    students = active_students(
        db.query(Student).filter(Student.tenant_id == tenant_id)).all()
    by_grade: dict[str, int] = {}
    for s in students:
        by_grade[s.grade_level] = by_grade.get(s.grade_level, 0) + 1
    topics = db.query(PacingTopic).filter(PacingTopic.tenant_id == tenant_id).all()

    goal = _school_goal(db=db, user=user)
    tr = _teachers_report(db=db, user=user)
    teachers_detail = [
        {"name": t["name"], "grades": t.get("grades", []),
         "students": t.get("students", 0), "pct_level_3_plus": t.get("pct_level_3_plus")}
        for t in tr.get("teachers", [])
    ]

    # Coaching notes / open follow-ups.
    notes = db.query(CoachNote).filter(CoachNote.tenant_id == tenant_id).all()
    tname = {u.id: u.name for u in db.query(User).filter(
        User.tenant_id == tenant_id).all()}
    today = _date.today().isoformat()
    open_followups = [
        {"teacher": tname.get(n.teacher_id, ""), "task": n.body,
         "due": n.due_date, "overdue": bool(n.due_date and n.due_date < today)}
        for n in notes if n.kind == "next_step" and not n.done]
    focus_areas = [
        {"teacher": tname.get(n.teacher_id, ""), "focus": n.body}
        for n in notes if n.kind == "focus"]

    # Saved planning guides by grade/topic.
    guides = db.query(SavedGuide).filter(SavedGuide.tenant_id == tenant_id).all()
    guides_by_grade: dict[str, int] = {}
    for g in guides:
        guides_by_grade[g.grade_level or "?"] = guides_by_grade.get(g.grade_level or "?", 0) + 1

    # Math + Math-DI schedule (from the master schedule), summarized per teacher.
    sched = _schedule_grouped(db, tenant_id)
    schedule_summary = []
    for grade, ts in sched.items():
        for t in ts:
            if not t.get("teaches_math"):
                continue
            math_times = sorted({f"{m['start']}-{m['end']}"
                                 for d in t["days"].values() for m in d["math"]})
            di_times = sorted({f"{x['start']}-{x['end']}"
                               for d in t["days"].values() for x in d["di"]})
            schedule_summary.append({
                "grade": grade, "room": t["room"], "teacher": t["teacher"],
                "program": t.get("program", ""),
                "math_times": math_times, "di_windows": di_times})
    # Per-grade planning windows (math planning where distinguishable).
    planning_by_grade: dict = {}
    for grade, ts in sched.items():
        wins = set()
        for t in ts:
            for d in t["days"].values():
                for p in d.get("planning", []):
                    if p.get("subject") in ("Planning", "Math CP"):
                        wins.add(f"{p['start']}-{p['end']} ({p['subject']})")
        if wins:
            planning_by_grade[grade] = sorted(wins)

    return {
        "school": school.name if school else "",
        "coach": user.name,
        "today": today,
        "students": len(students),
        "teachers": tr.get("diagnostics", {}).get("teachers_with_students", 0),
        "classes": tr.get("diagnostics", {}).get("total_classes", 0),
        "by_grade": dict(sorted(by_grade.items())),
        "goal_statement": goal.get("goal", ""),
        "goal_school_pct": goal.get("school", {}).get("goal_both_pct"),
        "goal_by_grade": {g: b.get("goal_both_pct") for g, b in goal.get("by_grade", {}).items()},
        "fast_math_by_grade": {
            g: b.get("fast_math", {}) for g, b in goal.get("by_grade", {}).items()},
        "iready_math_by_grade": {
            g: b.get("iready_math", {}) for g, b in goal.get("by_grade", {}).items()},
        "teachers_detail": teachers_detail,
        "open_followups": open_followups,
        "focus_areas": focus_areas,
        "pacing_topics": [f"G{t.grade_level} {t.topic_code} {t.name} "
                          f"({len(t.lessons or [])} lessons)" for t in topics],
        "saved_guides_by_grade": guides_by_grade,
        "standards_count": db.query(Standard).count(),
        "upcoming_dates": _upcoming_dates(db, tenant_id, within_days=60, limit=12),
        "math_schedule": schedule_summary,
        "planning_by_grade": planning_by_grade,
        "framework": _framework_context(),
        "framework_applications": [
            {"grade": a.grade, "topic": f"{a.topic_code}: {a.topic_name}",
             "component": a.component_name}
            for a in db.query(FrameworkApplication).filter(
                FrameworkApplication.tenant_id == tenant_id).all()],
        "collab_meetings": _collab_context(db, tenant_id),
        "goal_rubric": _goal_rubric_context(),
        "staff_directory": [
            {"section": s["section"], "grade": g, "program": s["program"] or "Gen Ed",
             "teacher": s["name"], "room": s["room"], "teaches_math": s["teaches_math"],
             "birthday": s["birthday"], "math_times": s.get("math_times", []),
             "di_windows": s.get("di_windows", [])}
            for g, ts in _staff_grouped(db, tenant_id).items() for s in ts],
        "assessments": [
            {"grade": f.grade, "topic": f.topic_code, "test_name": f.test_name,
             "items": f.item_count, "points": f.total_points,
             "standards": f.standards or [],
             "results": _assessment_results_brief(db, f)}
            for f in db.query(AssessmentForm).filter(
                AssessmentForm.tenant_id == tenant_id).order_by(
                AssessmentForm.grade, AssessmentForm.topic_code).all()],
        "tier2_by_grade": _tier2_context(db),
    }


def _goal_rubric_context() -> dict:
    """The Math Goal Setting Rubric crosswalk (Level-3 thresholds) for the AI."""
    from app.goal_rubric import level3_thresholds
    return {"level3": level3_thresholds()}


def _tier2_context(db) -> dict:
    """Top Tier 2 academic words per K-3 grade (from the standards) for the AI."""
    from app.tier2_vocab import tier2_for_standards
    out = {}
    for g in ("K", "1", "2", "3"):
        words = tier2_for_standards(_standards_as_dicts(db, g))
        out[g] = [e["word"] for e in words[:14]]
    return out


def _ab_week(db, tenant_id) -> str:
    """Which A/B rotation side this week is. Uses the coach's anchor ('this week
    is A/B') when set, alternating weekly from it; else the calendar default."""
    from datetime import date, timedelta
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    s = db.query(AppSetting).filter(
        AppSetting.tenant_id == tenant_id, AppSetting.key == "ab_anchor").first()
    if s and s.value and s.value.get("date") and s.value.get("letter"):
        try:
            anchor = date.fromisoformat(s.value["date"])
            weeks = (monday - anchor).days // 7
            letter = s.value["letter"]
            return letter if weeks % 2 == 0 else ("B" if letter == "A" else "A")
        except Exception:
            pass
    from app.framework import current_ab_week
    return current_ab_week()


def _collab_context(db, tenant_id) -> dict:
    """This week's A/B collaborative-planning meetings for the AI snapshot."""
    cur = _ab_week(db, tenant_id)
    rows = db.query(CollabMeeting).filter(
        CollabMeeting.tenant_id == tenant_id, CollabMeeting.week == cur).all()
    meetings = [
        {"day": m.day, "time": m.time, "grade": m.grade, "group": m.group,
         "host": m.host}
        for m in sorted(rows, key=lambda x: (x.day, x.time))]
    return {"current_week": cur, "this_week": meetings}


def _framework_context() -> dict:
    """The Framework of Effective Instruction + this week's coaching lens, so the
    AI Coach can lead planning through it and elaborate as the expert."""
    from app.framework import load_framework, current_week_focus, planning_week_focus
    fw = load_framework()
    return {
        "this_week": current_week_focus(),
        "planning_for": planning_week_focus(),
        "components": [{"name": c["name"], "essence": c["essence"],
                        "in_math": c.get("in_math", "")}
                       for c in fw["components"]],
    }


_CHAT_HISTORY_TURNS = 40  # how many prior turns to feed the model


def _load_chat_history(db, user, limit=_CHAT_HISTORY_TURNS) -> list[dict]:
    """This coach's most recent conversation turns, oldest-first."""
    rows = (db.query(ChatMessage)
            .filter(ChatMessage.tenant_id == user.tenant_id,
                    ChatMessage.user_id == user.id)
            .order_by(ChatMessage.created_at.desc()).limit(limit).all())
    return [{"role": m.role, "content": m.content} for m in reversed(rows)]


class NewTopicIn(BaseModel):
    grade_level: str
    subject: str = "MATH"
    topic_code: str
    name: str
    benchmarks: list[str] = []
    learning_target: str = ""
    quarter: str = ""


class ClearIn(BaseModel):
    grade_level: str = ""


_MAX_DOC_BYTES = 75 * 1024 * 1024  # 75 MB per file (fits a full textbook chapter)


def _doc_role(filename: str, size: int, all_sizes: list) -> str:
    """Guess what a document is FOR so the AI knows how to use it in one guide.
    Filename wins (AIR = pacing guide, iPE = the book, B1G-M = the standards);
    size is the tie-breaker (the pacing guide is small, the textbook is huge)."""
    f = (filename or "").lower()
    if any(k in f for k in ("air", "pacing", "q1", "q2", "q3", "q4", "quarter", "scope")):
        return "PACING GUIDE (the day-by-day sequence and dates)"
    if any(k in f for k in ("ipe", "pupil", "textbook", "book", "student edition", "se_")):
        return "TEXTBOOK (the real lessons — page numbers, examples, practice)"
    if any(k in f for k in ("b1g", "big-m", "big_m", "bigm", "standard", "benchmark", "ald")):
        return "STANDARDS (B1G-M benchmarks and ALDs)"
    # No filename hint: the largest file in the folder is almost certainly the
    # textbook; a small one is the pacing guide.
    if all_sizes and size == max(all_sizes) and size > 2 * 1024 * 1024:
        return "TEXTBOOK (the real lessons — page numbers, examples, practice)"
    return "PACING GUIDE (the day-by-day sequence and dates)"


class _CombinedReq(BaseModel):
    grade_level: str
    topic_code: str
    subject: str = "MATH"
    mode: str = "full"  # "full" = detailed lesson plans; "one_pager" = low cost


def _recover_stale_guide(db, g, minutes=25) -> None:
    """If a guide has been 'generating' far longer than any real run takes, the
    background job was lost (usually a server restart / redeploy mid-run). Flip
    it to error so the UI stops waiting and the coach can regenerate."""
    if (g.status or "ready") != "generating":
        return
    from datetime import datetime, timezone, timedelta
    started = g.updated_at or g.created_at
    if not started:
        return
    now = datetime.now(timezone.utc)
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    if now - started > timedelta(minutes=minutes):
        g.status = "error"
        g.error = ("Generation didn't finish — the server likely restarted while "
                   "it was running. Please click Generate again.")
        db.add(g)
        db.commit()


def _guard_ready(db, g) -> None:
    """Raise a clear error when a guide isn't a usable, ready guide (for the
    one-pager / template endpoints). Recovers stale 'generating' guides first."""
    _recover_stale_guide(db, g)
    status = g.status or "ready"
    if status == "error":
        raise HTTPException(400, g.error or "This guide failed to generate. "
                                            "Please generate it again.")
    if status == "generating":
        raise HTTPException(409, "This guide is still generating — try again in a "
                                 "moment.")
    if not (g.content or {}).get("lessons"):
        raise HTTPException(400, "This guide has no lessons yet — please generate "
                                 "it again (the AI must be on).")


class NoteIn(BaseModel):
    kind: str = "note"          # note | focus | next_step
    body: str
    due_date: str = ""


def _date_row(d, today):
    """Serialize a KeyDate with a computed days-until for the active end of the
    event (a window is 'active/soon' until its end_date passes)."""
    from datetime import date as _date
    ref = d.end_date or d.date
    try:
        days = (_date.fromisoformat(d.date) - _date.fromisoformat(today)).days
        days_to_end = (_date.fromisoformat(ref) - _date.fromisoformat(today)).days
    except ValueError:
        days = days_to_end = None
    return {
        "id": d.id, "title": d.title, "category": d.category, "date": d.date,
        "end_date": d.end_date, "grade": d.grade, "note": d.note,
        "source": d.source, "days_until": days,
        "active": days_to_end is not None and days is not None
        and days <= 0 < days_to_end + 1,
    }


def _upcoming_dates(db, tenant_id, within_days=45, limit=8):
    """Dates whose window hasn't ended yet, soonest first, within a horizon."""
    from datetime import date as _date, timedelta
    today = _date.today()
    horizon = (today + timedelta(days=within_days)).isoformat()
    today_iso = today.isoformat()
    rows = db.query(KeyDate).filter(KeyDate.tenant_id == tenant_id).all()
    upcoming = []
    for d in rows:
        end = d.end_date or d.date
        if end >= today_iso and d.date <= horizon:
            upcoming.append(d)
    upcoming.sort(key=lambda d: d.date)
    return [_date_row(d, today_iso) for d in upcoming[:limit]]


def _upcoming_birthdays(db, tenant_id, within_days=30, limit=10):
    """Staff birthdays coming up within the horizon, soonest first. Birthdays
    are stored as 'M/D'; we compute the next occurrence from today (wrapping
    across the new year) so the Home page can celebrate them."""
    from datetime import date as _date, timedelta
    today = _date.today()
    out = []
    for s in db.query(StaffMember).filter(
            StaffMember.tenant_id == tenant_id, StaffMember.active == True).all():  # noqa: E712
        raw = (s.birthday or "").strip()
        if not raw or "/" not in raw:
            continue
        try:
            mo, da = [int(x) for x in raw.split("/")[:2]]
            year = today.year
            try:
                nxt = _date(year, mo, da)
            except ValueError:
                continue  # e.g. 2/29 in a non-leap year
            if nxt < today:
                try:
                    nxt = _date(year + 1, mo, da)
                except ValueError:
                    continue
        except Exception:
            continue
        days = (nxt - today).days
        if days <= within_days:
            out.append({
                "name": s.name, "section": s.section, "grade": s.grade,
                "program": s.program, "teaches_math": s.teaches_math,
                "date": f"{mo}/{da}", "days_until": days,
                "is_today": days == 0})
    out.sort(key=lambda x: x["days_until"])
    return out[:limit]


class KeyDateIn(BaseModel):
    title: str
    category: str = "custom"
    date: str
    end_date: str = ""
    grade: str = ""
    note: str = ""


def _guide_framework_lens(db, tenant_id, grade, topic_code) -> dict | None:
    """The most recent scripted framework application for this grade+topic, so
    the one-pager carries the week's coaching lens for the same content."""
    if not topic_code:
        return None
    r = (db.query(FrameworkApplication)
         .filter(FrameworkApplication.tenant_id == tenant_id,
                 FrameworkApplication.grade == grade,
                 FrameworkApplication.topic_code == topic_code)
         .order_by(FrameworkApplication.created_at.desc()).first())
    if not r:
        return None
    return {"component_name": r.component_name, "week_focus": r.week_focus,
            "content": r.content}


def _build_template(db, g: SavedGuide) -> dict:
    """Assemble the teacher planning-template (walkout) for a saved guide:
    coach summary + Tier 2/3 vocabulary + the gradual-release scaffold."""
    from app.coach_summary import build_coach_summary
    from app.ai import classify_vocabulary
    from app.planning_template import build_planning_template

    from app.tier2_vocab import tier2_for_standards

    summary = build_coach_summary(g.content)
    standards = _resolve_standards(db, [b.get("code", "")
                                        for b in summary.get("benchmarks", [])])
    # _resolve_standards returns dicts (not ORM rows).
    std_ctx = [{"code": s.get("code", ""), "description": s.get("description", "")}
               for s in standards]
    # Tier 2 = the academic words mined from THIS topic's standards (the year's
    # focus). Tier 3 = the subject-specific words from the lesson vocabulary.
    # use_ai=False so this stays an instant Word download (no edge-proxy timeout).
    t2 = tier2_for_standards(standards)
    lesson_tiers = classify_vocabulary(summary.get("vocabulary", []), std_ctx,
                                       g.grade_level, use_ai=False)
    tiers = {
        "tier2": [{"word": e["word"], "meaning": e["meaning"],
                   "why": "appears in the test questions for "
                          + ", ".join(e["standards"][:3])} for e in t2],
        "tier3": lesson_tiers.get("tier3", []),
        "ai_generated": False,
    }
    return build_planning_template(g.content, summary, tiers)


def _standards_as_dicts(db, grade: str) -> list[dict]:
    """All MATH standards for a grade as dicts (code + B1G-M details) for the
    Tier 2 miner."""
    rows = db.query(Standard).filter(
        Standard.subject == "MATH", Standard.grade_level == grade).all()
    return [{"code": s.code, "description": s.description, **(s.details or {})}
            for s in rows]


def _aces_scaffold(desc: str, tier2: list[str]) -> list[dict]:
    """A plain-language ACES reteach scaffold for Red / Yellow / Green groups,
    weaving in the standard's Tier 2 academic words. Deterministic (instant)."""
    words = ", ".join(tier2[:5]) or "the academic words for this standard"
    return [
        {"tier": "Level 1 — Red", "color": "Red", "hex": "C0392B",
         "goal": "Build the idea from scratch with hands-on models.",
         "moves": [
             "I Do: model the skill with manipulatives (concrete) and think aloud "
             "using the words " + words + ".",
             "We Do: do 2-3 together, students copy each step on whiteboards.",
             "Post a sentence frame with the Tier 2 words and have every student "
             "say it.",
             "Keep numbers small; check after every step."]},
        {"tier": "Level 2 — Yellow", "color": "Yellow", "hex": "F1C40F",
         "goal": "Move from pictures to numbers with guided practice.",
         "moves": [
             "Connect concrete → pictorial → abstract for the same problem.",
             "Guided practice with CUBS on a word problem; students explain using "
             + words + ".",
             "Partner practice (Rally Coach), then a quick check."]},
        {"tier": "Level 3+ — Green (enrichment)", "color": "Green", "hex": "27AE60",
         "goal": "Deepen and extend — reason and justify.",
         "moves": [
             "Multi-step / word problems at or above grade level.",
             "Students justify and explain their reasoning out loud and in writing, "
             "using " + words + ".",
             "Extension: create their own problem for a partner to solve."]},
    ]


_DI_ROTATION = [
    {"name": "Intensive", "stars": 1, "band": "0-49%", "lo": 0, "hi": 50,
     "tlc_sessions": 2,
     "rotation": ["i-Ready", "TLC", "IXL/Skill Trainer/Independent Practice",
                  "i-Ready", "TLC", "OPM", "Data Chat"]},
    {"name": "Cusp", "stars": 2, "band": "50-68%", "lo": 50, "hi": 69,
     "tlc_sessions": 2,
     "rotation": ["TLC", "IXL/Skill Trainer/Independent Practice", "i-Ready",
                  "TLC", "IXL/Skill Trainer/Independent Practice", "OPM", "Data Chat"]},
    {"name": "Strategic", "stars": 3, "band": "69-100%", "lo": 69, "hi": 100,
     "tlc_sessions": 1,
     "rotation": ["IXL/Skill Trainer/Independent Practice", "i-Ready", "TLC",
                  "IXL/Skill Trainer/Independent Practice", "i-Ready", "OPM", "Data Chat"]},
]


def _di_tier_for(pct: float):
    for t in _DI_ROTATION:
        if t["lo"] <= pct < t["hi"] or (t["hi"] == 100 and pct >= 100):
            return t
    return _DI_ROTATION[-1] if pct >= 69 else _DI_ROTATION[0]


def _teachers_list(teacher: str) -> list:
    """A DI packet's teacher field can be one class or a comma-joined GROUP of
    classes that share the same deficiency (one packet for all of them)."""
    return [t.strip() for t in (teacher or "").split(",") if t.strip()]


# A class whose evidence-backed weakest standard is at/above this % is treated
# as proficient — enrichment, not reteach.
_DI_PROFICIENT_CUT = 85.0
# Standards assessed by this many questions or fewer are "thin evidence" and are
# not used as a DI target on their own (they can still show, flagged ⚠).
_DI_MIN_QUESTIONS = 2


def _di_target(by_standard: list) -> dict:
    """The evidence-backed DI target for a class: the WEAKEST standard assessed by
    at least _DI_MIN_QUESTIONS questions (a 1-question standard's % is too noisy to
    prescribe on). Marks needs_di False when even that weakest is at proficiency."""
    ranked = sorted((s for s in by_standard if s.get("percent") is not None),
                    key=lambda s: s["percent"])
    solid = [s for s in ranked if (s.get("questions") or 0) >= _DI_MIN_QUESTIONS]
    pick = solid[0] if solid else (ranked[0] if ranked else None)
    if not pick:
        return {"standard": "", "percent": None, "needs_di": False, "note": ""}
    note = ""
    if not solid:
        note = "thin evidence (few questions) — confirm with i-Ready/FAST"
    needs = pick["percent"] < _DI_PROFICIENT_CUT
    if not needs:
        note = f"already proficient ({pick['percent']}%) — enrichment, not reteach"
    return {"standard": pick["standard"], "percent": pick["percent"],
            "needs_di": needs, "note": note}


def _teacher_name_key(name: str) -> tuple:
    """Teacher↔master-schedule name key. Canonical impl in app.norm."""
    return norm.teacher_name_key(name)


def _wrong_grade_teachers(db, f: AssessmentForm) -> set:
    """Teacher names in THIS form's results that the Master Schedule places in a
    DIFFERENT grade than the form (e.g. Kindergarten teachers on a Grade-1 test).
    Teachers the schedule doesn't know are never excluded, so it only removes a
    teacher we can positively show belongs to another grade. Empty when there's
    no schedule to check against."""
    fg = (f.grade or "").strip().upper()
    if not fg:
        return set()
    sched: dict = {}
    for name, g in db.query(ScheduleBlock.teacher_name, ScheduleBlock.grade).filter(
            ScheduleBlock.tenant_id == f.tenant_id).all():
        k = _teacher_name_key(name)
        if k:
            sched.setdefault(k, set()).add((g or "").strip().upper())
    if not sched:
        return set()
    bad = set()
    for (name,) in db.query(TopicResult.teacher_name).filter(
            TopicResult.form_id == f.id).distinct().all():
        if not name:
            continue
        grades = sched.get(_teacher_name_key(name))
        if grades and fg not in grades:   # known to the schedule, but not this grade
            bad.add(name)
    return bad


def _di_grouping(db, f: AssessmentForm) -> list:
    """Recommend which classes can SHARE one DI packet vs. need their own, by
    comparing what each class actually missed. Classes with the same weakest
    benchmark AND overlapping most-missed questions are grouped — so the coach
    generates one packet for the group instead of three identical ones.
    Deterministic (no AI / no tokens)."""
    a = _results_analysis(db, f)
    bad = _wrong_grade_teachers(db, f)   # drop other-grade (e.g. Kinder) classes
    reteach, enrichment, unmatched = [], [], []
    for c in a.get("classes", []):
        if c.get("teacher") in bad:
            continue
        prof = {"teacher": c["teacher"],
                # Use the EVIDENCE-BACKED target (weakest standard with >=2
                # questions), not a 1-question artifact.
                "standard": c.get("di_target", ""),
                "missed": {m["position"] for m in (c.get("most_missed") or [])[:4]},
                "avg": c.get("avg_percent"), "students": c.get("students", 0),
                "red": c.get("red_on_target", 0),
                "yellow": c.get("yellow_on_target", 0)}
        if not c.get("teacher") or c["teacher"] == "—":
            unmatched.append(prof)          # students whose class didn't match roster
        elif not c.get("needs_di", True):
            enrichment.append(prof)         # every kid Green on the weakest — enrichment
        else:
            reteach.append(prof)            # has Red/Yellow — tiered reteach packet

    clusters, used = [], set()
    for i, p in enumerate(reteach):
        if p["teacher"] in used:
            continue
        group = [p]
        used.add(p["teacher"])
        for q in reteach[i + 1:]:
            if q["teacher"] in used:
                continue
            if q["standard"] and q["standard"] == p["standard"] \
                    and len(p["missed"] & q["missed"]) >= 2:
                group.append(q)
                used.add(q["teacher"])
        shared = (sorted(set.intersection(*[g["missed"] for g in group]))
                  if len(group) > 1 else sorted(group[0]["missed"]))
        clusters.append({
            "kind": "share" if len(group) > 1 else "own",
            "standard": p["standard"],
            "teachers": [g["teacher"] for g in group],
            "class_count": len(group),
            "students": sum(g["students"] for g in group),
            "red": sum(g.get("red", 0) for g in group),
            "yellow": sum(g.get("yellow", 0) for g in group),
            "shared_questions": [f"Q{n}" for n in shared],
            "shared": len(group) > 1,
        })
    clusters.sort(key=lambda c: -c["class_count"])
    if enrichment:
        clusters.append({
            "kind": "enrichment", "standard": "",
            "teachers": [g["teacher"] for g in enrichment],
            "class_count": len(enrichment),
            "students": sum(g["students"] for g in enrichment),
            "shared_questions": [], "shared": False})
    if unmatched:
        clusters.append({
            "kind": "unmatched", "standard": "",
            "teachers": ["Unmatched students (fix roster)"],
            "class_count": len(unmatched),
            "students": sum(g["students"] for g in unmatched),
            "shared_questions": [], "shared": False})
    return clusters


def _class_missed_on_standard(db, f: AssessmentForm, standard: str,
                              teacher: str = "") -> list:
    """Most-missed questions on ONE benchmark, for ONE class (teacher) or grade-wide
    when teacher is empty. Ranked by how many students missed each item, with the
    correct answer and captured question text so DI targets that group's misses."""
    q = db.query(TopicResult).filter(TopicResult.form_id == f.id)
    tl = _teachers_list(teacher)
    if tl:
        q = q.filter(TopicResult.teacher_name.in_(tl))
    else:
        bad = _wrong_grade_teachers(db, f)
        if bad:
            q = q.filter(~TopicResult.teacher_name.in_(bad))
    rows = q.all()
    items = {it.position: it for it in db.query(AssessmentItem).filter(
        AssessmentItem.form_id == f.id).all()}
    n = len(rows)
    cnt: dict = {}
    for r in rows:
        for pos in (r.missed_positions or []):
            it = items.get(pos)
            if it and it.standard == standard:
                cnt[pos] = cnt.get(pos, 0) + 1
    out = []
    for pos, c in cnt.items():
        it = items[pos]
        out.append({"position": pos, "missed": c,
                    "miss_pct": round(100.0 * c / n, 1) if n else 0,
                    "standard": standard, "correct_response": it.correct_response,
                    "stem": (it.stem or "")[:300]})
    return sorted(out, key=lambda m: -m["missed"])


def _class_top_missed(db, f: AssessmentForm, teacher: str = "", limit: int = 8) -> list:
    """The class's (or grade's) most-missed questions ACROSS ALL standards — so the
    'Fix the Misses' page can also target questions that fall outside the packet's
    reteach standard. Ranked by how many students missed each item."""
    q = db.query(TopicResult).filter(TopicResult.form_id == f.id)
    tl = _teachers_list(teacher)
    if tl:
        q = q.filter(TopicResult.teacher_name.in_(tl))
    else:
        bad = _wrong_grade_teachers(db, f)
        if bad:
            q = q.filter(~TopicResult.teacher_name.in_(bad))
    rows = q.all()
    items = {it.position: it for it in db.query(AssessmentItem).filter(
        AssessmentItem.form_id == f.id).all()}
    n = len(rows)
    cnt: dict = {}
    for r in rows:
        for pos in (r.missed_positions or []):
            cnt[pos] = cnt.get(pos, 0) + 1
    out = []
    for pos, c in cnt.items():
        it = items.get(pos)
        if not it:
            continue
        out.append({"position": pos, "missed": c,
                    "miss_pct": round(100.0 * c / n, 1) if n else 0,
                    "standard": it.standard, "correct_response": it.correct_response,
                    "stem": (it.stem or "")[:300]})
    return sorted(out, key=lambda m: -m["missed"])[:limit]


def _di_students_by_tier(db, f: AssessmentForm, standard: str,
                         teacher: str = "") -> dict:
    """Group this test's students into the three rotation tiers by their score ON
    THE CHOSEN STANDARD (falling back to their overall topic %), so each packet
    lists exactly who is in it and how big each group is. Scoped to ONE class when
    teacher is given, else grade-wide."""
    groups = {t["name"]: [] for t in _DI_ROTATION}
    q = db.query(TopicResult).filter(TopicResult.form_id == f.id)
    tl = _teachers_list(teacher)
    if tl:
        q = q.filter(TopicResult.teacher_name.in_(tl))
    else:
        bad = _wrong_grade_teachers(db, f)   # keep other-grade classes out of the packet
        if bad:
            q = q.filter(~TopicResult.teacher_name.in_(bad))
    for r in q.all():
        by = (r.by_standard or {}).get(standard)
        if by and by.get("possible"):
            pct = round(100.0 * by.get("earned", 0.0) / by["possible"], 1)
        else:
            pct = r.percent
        t = _di_tier_for(pct)
        groups[t["name"]].append({
            "student_name": r.student_name, "student_id": r.student_id,
            "teacher": r.teacher_name, "percent": pct})
    for v in groups.values():
        v.sort(key=lambda x: x["percent"])
    return groups


def _form_number_ceiling(db, form) -> int | None:
    """The largest math number that appears on THIS test (from the item stems +
    their answer choices), so DI packets never use numbers bigger than the test
    did. Ignores 4-digit years and long ids. None if no numbers are captured."""
    import re as _re
    if not form:
        return None
    items = db.query(AssessmentItem).filter(
        AssessmentItem.form_id == form.id).all()
    nums = []
    for it in items:
        for m in _re.findall(r"\d+", it.stem or ""):
            n = int(m)
            if len(m) <= 3 and n <= 200:  # skip test ids / years like 2026
                nums.append(n)
    return max(nums) if nums else None


# When a test is picture-based (e.g. a Kindergarten counting test), its PDF has
# almost no extractable number text, so _form_number_ceiling returns None and the
# generator would otherwise invent numbers far above grade (e.g. "29 + 1 = 30" for
# Kinder). These conservative per-grade caps keep an un-detected test bounded to a
# sane range; the teacher can always raise/lower it with the manual override.
_GRADE_CEILING = {"PK": 5, "K": 5, "1": 20, "2": 100, "3": 1000}


def _effective_number_max(auto: int | None, override: int | None,
                          grade: str) -> int | None:
    """Priority: teacher's explicit override -> number detected on the test ->
    a conservative grade default (so a picture test is never unbounded)."""
    if override and override > 0:
        return override
    if auto and auto > 0:
        return auto
    return _GRADE_CEILING.get((grade or "").upper())


def _ensure_answer_in_choices(it: dict, seed: str) -> None:
    """Guarantee a multiple-choice item's correct answer is actually one of the
    choices. Numeric items (bar-derived or a plain-number answer) get choices
    rebuilt from the answer with common-error distractors; items with a worded
    answer have the correct answer injected if it's missing. No-op when the item
    has no choices (a write-in / show-your-work problem)."""
    import re as _re
    from app.export_html import bar_answer, bar_choices
    if not isinstance(it, dict):
        return
    ch = it.get("choices")
    if not isinstance(ch, list) or not ch:
        return  # not multiple choice — nothing to reconcile
    a = str(it.get("answer", "")).strip()
    # A bare choice LETTER (A-H) is a KEY that points at a choice, not a value, so
    # the choices are already correct — never rewrite them. This protects the
    # true/false and "which equation" items (answer "A"/"B", worded options).
    if _re.fullmatch(r"[A-Ha-h]", a):
        return
    # 1) A numeric answer we can verify: from the structured bar, or a plain-integer
    #    answer whose options are ALL numbers. Rebuild so the answer is always a
    #    choice (with near-miss distractors) — covers computation, word problems,
    #    and find-the-unknown. Leaves true/false (worded) options alone.
    ans_num = bar_answer(it["bar"]) if isinstance(it.get("bar"), dict) else None
    all_numeric = all(_re.fullmatch(r"-?\d+", str(c).strip()) for c in ch)
    if ans_num is None and all_numeric and _re.fullmatch(r"-?\d+", a):
        ans_num = int(a)
    if ans_num is not None:
        it["answer"] = str(ans_num)
        it["choices"] = bar_choices(ans_num, seed=seed)
        return
    # 2) Worded / non-numeric answer: make sure the stated answer is a choice.
    if a and not any(str(c).strip() == a for c in ch):
        ch = [str(c) for c in ch]
        ch[-1] = a                       # replace a distractor with the real answer
        it["choices"] = ch


def _fix_bar_answers(packet: dict) -> None:
    """Reconcile EVERY multiple-choice problem so the keyed answer and the choices
    can never disagree (the correct answer is always one of the options), across
    the practice, exit ticket, quick check, and the fix-the-misses samples."""
    for t in packet.get("tiers", []) or []:
        tier = t.get("tier", "")
        for day in t.get("days", []) or []:
            dn = day.get("day", "")
            for i, it in enumerate(day.get("on_your_own") or []):
                _ensure_answer_in_choices(it, seed=f"{tier}|{dn}|oyo|{i}")
            ex = day.get("exit_ticket") or day.get("exit_slip")
            _ensure_answer_in_choices(ex, seed=f"{tier}|{dn}|exit")
        for i, it in enumerate(t.get("opm") or []):
            _ensure_answer_in_choices(it, seed=f"{tier}|opm|{i}")
    # Fix-the-misses + extra-review samples carry their own choices too.
    for ci, cl in enumerate(packet.get("target_the_misses") or []):
        for i, s in enumerate(cl.get("fix_samples") or []):
            _ensure_answer_in_choices(s, seed=f"miss|{ci}|{i}")


def _run_di_packet_job(packet_id: str, grade: str, standard: str, form_id: str,
                       teacher: str = "", asd: bool = False,
                       number_max_override: int | None = None):
    """Background generation of the three-tier DI packet (own DB session). When
    teacher is set, everything (most-missed + tier groups) is scoped to THAT
    class, so each teacher gets a packet for their own class's deficiencies. When
    asd is set the packet is adapted for students with autism."""
    from app.db.session import SessionLocal
    from app.tier2_vocab import tier2_for_standards

    db = SessionLocal()
    try:
        rec = db.get(DiPacket, packet_id)
        if not rec:
            return
        sd = _resolve_standards(db, [standard])
        s = sd[0] if sd else {"code": standard, "description": ""}
        tier2 = [e["word"] for e in tier2_for_standards([s])]

        # Most-missed questions on this standard, scoped to the class (or grade).
        missed = []
        f = db.get(AssessmentForm, form_id) if form_id else None
        forms = [f] if f else db.query(AssessmentForm).filter(
            AssessmentForm.tenant_id == rec.tenant_id,
            AssessmentForm.grade == grade).all()
        for form in [x for x in forms if x]:
            missed.extend(_class_missed_on_standard(db, form, standard, teacher))
        missed.sort(key=lambda m: -m.get("miss_pct", 0))

        # A teacher can be flagged ASD once (on the Teachers page); their packets
        # then always get autism-friendly supports, even if the box wasn't ticked.
        if not asd:
            names = _teachers_list(teacher)
            if names:
                flagged = db.query(User).filter(
                    User.tenant_id == rec.tenant_id, User.role == "teacher",
                    User.name.in_(names)).all()
                if any((u.scope or {}).get("asd") for u in flagged):
                    asd = True
        auto_max = _form_number_ceiling(db, f)
        number_max = _effective_number_max(auto_max, number_max_override, grade)

        # The ACTUAL test questions for THIS standard (stem already includes the
        # answer choices), so the packet can ADAPT real items instead of inventing.
        real_items = []
        for form in [x for x in forms if x]:
            for it in (db.query(AssessmentItem)
                       .filter(AssessmentItem.form_id == form.id,
                               AssessmentItem.standard == standard)
                       .order_by(AssessmentItem.position).all()):
                stem = (it.stem or "").strip()
                if stem:
                    real_items.append({"position": it.position, "stem": stem,
                                       "answer": it.correct_response})

        # Kindergarten number-sense benchmarks (count a set, order, decompose) are
        # built deterministically (always-in-range visuals, correct every time,
        # zero tokens) — but ONLY when we have no captured test questions to work
        # from. When the teacher has uploaded the actual test, prefer the grounded
        # AI generator so the packet MIRRORS those real questions and their models
        # (number line, make-10, partner numbers, join word problems) instead of a
        # generic count/order template that would not match the test.
        from app.count_match import build_count_match_packet, is_count_match_standard
        if (is_count_match_standard(s.get("code", ""), s.get("description", ""), grade)
                and not real_items):
            packet = build_count_match_packet(s, grade, _DI_ROTATION,
                                              number_max=number_max, missed=missed)
            packet["teacher"] = teacher
            packet["items_captured"] = 0
        else:
            packet = generate_di_packets(s, missed, grade, _DI_ROTATION, tier2,
                                         asd=asd, number_max=number_max,
                                         real_items=real_items[:12])
            _fix_bar_answers(packet)
            packet["items_captured"] = len(real_items)
            packet["number_max"] = number_max  # the ceiling actually used (UI)
            packet["number_max_auto"] = auto_max  # what was detected from test text
            packet["test_items"] = missed[:8]  # which missed questions we reteach
            packet["teacher"] = teacher
            # Layer 2: target the class's most-missed questions ACROSS ALL standards
            # (only forms that exist), so the 'Fix the Misses' page also hits
            # questions outside the packet's reteach standard.
            all_missed = []
            for form in [x for x in forms if x]:
                all_missed.extend(_class_top_missed(db, form, teacher, limit=8))
            all_missed.sort(key=lambda m: -m.get("missed", 0))
            misses = generate_target_the_misses(
                s, all_missed[:8], grade, packet.get("model", "none"))
            # Label every cluster with the ITEM BANK'S true standard for its
            # questions (not the model's guess), so the extra-review block and the
            # Fix-the-Misses page detect off-standard misses reliably.
            pos_std = {m["position"]: (m.get("standard") or "") for m in all_missed}
            for cl in misses:
                for q in (cl.get("questions") or []):
                    digits = "".join(ch for ch in str(q) if ch.isdigit())
                    if digits and int(digits) in pos_std and pos_std[int(digits)]:
                        cl["standard"] = pos_std[int(digits)]
                        break
            packet["target_the_misses"] = misses
            packet["stems_captured"] = any(
                (m.get("stem") or "").strip() for m in all_missed)

        # Attach the student groups (who is in each tier + counts), scoped to class.
        groups = _di_students_by_tier(db, f, standard, teacher) if f else {}
        for t in packet.get("tiers", []):
            g = groups.get(t.get("tier"), [])
            t["students"] = g
            t["student_count"] = len(g)
        packet["groups_total"] = sum(len(v) for v in groups.values()) if groups else 0
        # Stamp the topic/chapter onto the packet so it's clear WHICH topic test
        # this reteaches — the same standard can appear on more than one topic.
        if f:
            packet["topic_code"] = f.topic_code or ""
            packet["test_name"] = f.test_name or ""
        from app.packet_qa import qa_normalize
        _issues = qa_normalize(packet, grade)  # final safety net
        packet["_qa"] = {"issues": _issues, "ok": not _issues}

        rec.content = packet
        rec.ai_generated = bool(packet.get("ai_generated"))
        if not packet.get("tiers"):
            rec.status = "error"
            rec.error = packet.get("ai_status") or "No packets could be generated."
        else:
            rec.status = "ready"
            rec.error = ""
        db.add(rec)
        db.commit()
    except Exception as e:
        db.rollback()
        rec = db.get(DiPacket, packet_id)
        if rec:
            rec.status = "error"
            rec.error = f"{type(e).__name__}: {str(e)[:300]}"
            db.add(rec)
            db.commit()
    finally:
        db.close()


def _enrichment_standards(db, f: AssessmentForm, teacher: str = "") -> list:
    """The evidence-backed benchmarks on this test (>= _DI_MIN_QUESTIONS questions)
    — the 'both benchmarks' an enrichment packet extends. Scoped to a class when
    teacher is set, else grade-wide. Returns resolved standard dicts (weakest
    first), so a thin-evidence 1-question item is never dragged in."""
    a = _results_analysis(db, f)
    by_std = a.get("by_standard", [])
    if teacher:
        names = set(_teachers_list(teacher))
        for c in a.get("classes", []):
            if c.get("teacher") in names and c.get("by_standard"):
                by_std = c["by_standard"]
                break
    codes = [s["standard"] for s in by_std
             if (s.get("questions") or 0) >= _DI_MIN_QUESTIONS]
    if not codes:  # fall back to whatever standards exist
        codes = [s["standard"] for s in by_std]
    return _resolve_standards(db, codes)


def _enrichment_student_count(db, f: AssessmentForm, teacher: str = "") -> int:
    """How many students get the enrichment packet — the class size (all Green)
    for the teacher(s), or the whole grade when teacher is blank."""
    q = db.query(TopicResult).filter(TopicResult.form_id == f.id)
    if teacher:
        q = q.filter(TopicResult.teacher_name.in_(_teachers_list(teacher)))
    return q.count()


def _run_enrichment_packet_job(packet_id: str, grade: str, form_id: str,
                               teacher: str = "",
                               number_max_override: int | None = None):
    """Background generation of the ENRICHMENT / Dig Deeper packet for an all-Green
    class (or grade-wide), covering every evidence-backed benchmark on the test at
    above-grade rigor."""
    from app.db.session import SessionLocal
    from app.tier2_vocab import tier2_for_standards

    db = SessionLocal()
    try:
        rec = db.get(DiPacket, packet_id)
        if not rec:
            return
        f = db.get(AssessmentForm, form_id) if form_id else None
        standards = _enrichment_standards(db, f, teacher) if f else \
            _resolve_standards(db, [rec.standard] if rec.standard else [])
        tier2 = [e["word"] for e in tier2_for_standards(standards)]
        number_max = _effective_number_max(
            _form_number_ceiling(db, f), number_max_override, grade)
        packet = generate_enrichment_packet(
            standards, grade, tier2, number_max=number_max)
        _fix_bar_answers(packet)  # keep every MC answer inside its choices
        packet["number_max"] = number_max
        packet["teacher"] = teacher
        n = _enrichment_student_count(db, f, teacher) if f else 0
        for t in packet.get("tiers", []):
            t["student_count"] = n
        packet["groups_total"] = n
        if f:
            packet["topic_code"] = f.topic_code or ""
            packet["test_name"] = f.test_name or ""
        from app.packet_qa import qa_normalize
        _issues = qa_normalize(packet, grade)  # final safety net
        packet["_qa"] = {"issues": _issues, "ok": not _issues}

        rec.content = packet
        rec.ai_generated = bool(packet.get("ai_generated"))
        if not packet.get("tiers"):
            rec.status = "error"
            rec.error = packet.get("ai_status") or "No enrichment packet could be generated."
        else:
            rec.status = "ready"
            rec.error = ""
        db.add(rec)
        db.commit()
    except Exception as e:
        db.rollback()
        rec = db.get(DiPacket, packet_id)
        if rec:
            rec.status = "error"
            rec.error = f"{type(e).__name__}: {str(e)[:300]}"
            db.add(rec)
            db.commit()
    finally:
        db.close()


_MATH_DOMAINS = {
    "NSO": "Number Sense & Operations",
    "FR": "Fractions",
    "AR": "Algebraic Reasoning",
    "M": "Measurement",
    "GR": "Geometric Reasoning",
    "DP": "Data Analysis & Probability",
}
_DOMAIN_ORDER = ["NSO", "FR", "AR", "M", "GR", "DP"]


def _strand_of(code: str) -> str:
    """The domain/strand token of a B.E.S.T. math code (MA.<grade>.<STRAND>.…)."""
    parts = (code or "").split(".")
    return parts[2] if len(parts) >= 3 else ""


def _review_scope(db, tenant_id: str, grade: str) -> tuple:
    """Every standard this GRADE has been assessed on so far — the union of the
    topic-test blueprints and the FAST benchmark item export — grouped by domain
    and ordered weakest-first (by class proficiency), so a cumulative PM2 review
    covers all of it, emphasizing where students struggled. Each standard carries
    its resolved benchmark context and a weak_pct (None when no scores yet)."""
    grade = (grade or "").strip()
    tok = f"MA.{grade.upper()}."
    topic_codes: set = set()   # standards seen on topic tests
    fast_codes: set = set()    # standards seen in the FAST item export

    # 1) Topic-test standards for this grade — but ONLY from tests that have
    #    actually been SUBMITTED (have results). Match the grade tolerantly
    #    ('2' == '02' == 'Grade 2', 'K' == 'KG') so a form whose grade was stored
    #    in another format is never silently left out. A blueprint with no results
    #    yet (a topic not given) does not drive the review — the cumulative PM2
    #    review reflects what's been tested, not what's merely been planned.
    gk = _grade_key(grade)
    forms = [f for f in db.query(AssessmentForm).filter(
                 AssessmentForm.tenant_id == tenant_id).all()
             if _grade_key(f.grade) == gk]
    form_ids = [f.id for f in forms]

    # All stored topic results for this grade, in one pass. The per-standard
    # keys here are authoritative: they're exactly the standards each submitted
    # test scored, so they catch standards that never made it into the stored
    # blueprint (f.standards / AssessmentItem).
    topic_rows = (db.query(TopicResult).filter(TopicResult.form_id.in_(form_ids))
                  .all() if form_ids else [])
    submitted_ids = {r.form_id for r in topic_rows}
    std_by_form: dict = {}          # form_id -> set(standards scored)
    for r in topic_rows:
        s = std_by_form.setdefault(r.form_id, set())
        for std in (r.by_standard or {}):
            if std:
                s.add(std)
                topic_codes.add(std)
    # Round out each submitted test's standards with its blueprint (form-level
    # list + item standards), so a test whose results didn't carry per-standard
    # keys still contributes the standards it was built to assess.
    for f in forms:
        if f.id not in submitted_ids:
            continue
        for c in (f.standards or []):
            if c:
                topic_codes.add(c)
                std_by_form.setdefault(f.id, set()).add(c)
    if submitted_ids:
        for fid, c in (db.query(AssessmentItem.form_id, AssessmentItem.standard)
                       .filter(AssessmentItem.form_id.in_(list(submitted_ids)))
                       .distinct().all()):
            if c:
                topic_codes.add(c)
                std_by_form.setdefault(fid, set()).add(c)

    # Provenance per test: which have been submitted, and how many standards each
    # contributes to the review. Submitted tests first.
    topic_tests = [{"topic_code": f.topic_code or "", "test_name": f.test_name or "",
                    "item_count": f.item_count or 0,
                    "submitted": f.id in submitted_ids,
                    "standards": len(std_by_form.get(f.id, ()))}
                   for f in forms]
    topic_tests.sort(key=lambda t: (not t["submitted"], t["topic_code"]))

    # 2) FAST benchmark codes for this grade (grade token keeps it grade-scoped),
    #    with proficiency = points earned / possible across the grade's students.
    fast_pct: dict = {}
    fast_agg: dict = {}
    for r in (db.query(StudentBenchmarkResult)
              .filter(StudentBenchmarkResult.tenant_id == tenant_id,
                      StudentBenchmarkResult.subject == "MATH",
                      StudentBenchmarkResult.benchmark_code.like(f"{tok}%"))
              .all()):
        fast_codes.add(r.benchmark_code)
        e = fast_agg.setdefault(r.benchmark_code, [0.0, 0.0])
        e[0] += r.points_earned or 0.0
        e[1] += r.points_possible or 0.0
    for code, (earned, possible) in fast_agg.items():
        if possible:
            fast_pct[code] = 100.0 * earned / possible

    codes: set = topic_codes | fast_codes

    def _source(c: str) -> str:
        if c in topic_codes and c in fast_codes:
            return "both"
        return "topic" if c in topic_codes else "fast"

    # 3) Topic-test proficiency per standard (aggregate across submitted tests).
    topic_pct: dict = {}
    agg: dict = {}
    for r in topic_rows:
        for std, v in (r.by_standard or {}).items():
            e = agg.setdefault(std, [0.0, 0.0])
            e[0] += v.get("earned", 0.0)
            e[1] += v.get("possible", 0.0)
    for std, (earned, possible) in agg.items():
        if possible:
            topic_pct[std] = 100.0 * earned / possible

    def weak(code):
        vals = [x for x in (topic_pct.get(code), fast_pct.get(code))
                if x is not None]
        return sum(vals) / len(vals) if vals else None

    resolved = {s["code"]: s for s in _resolve_standards(db, sorted(codes))}
    by_strand: dict = {}
    for code in codes:
        by_strand.setdefault(_strand_of(code), []).append(code)

    domains = []
    strands = _DOMAIN_ORDER + [s for s in by_strand if s not in _DOMAIN_ORDER]
    seen = set()
    for strand in strands:
        if strand in seen or strand not in by_strand:
            continue
        seen.add(strand)
        cs = by_strand[strand]
        cs.sort(key=lambda c: (weak(c) is None,
                               weak(c) if weak(c) is not None else 999.0, c))
        std_dicts = []
        for c in cs:
            w = weak(c)
            std_dicts.append({**resolved.get(c, {"code": c, "description": ""}),
                              "weak_pct": (round(w, 1) if w is not None else None),
                              "source": _source(c)})
        dom_weak = [weak(c) for c in cs if weak(c) is not None]
        domains.append({
            "strand": strand, "name": _MATH_DOMAINS.get(strand, strand or "Other"),
            "standards": std_dicts,
            "_avg": (sum(dom_weak) / len(dom_weak)) if dom_weak else None})
    domains.sort(key=lambda d: (d["_avg"] is None,
                                d["_avg"] if d["_avg"] is not None else 999.0))

    # Provenance so the UI and the packet can say exactly what this is built from
    # (and, just as important, what is NOT in it — e.g. FAST PM1 not uploaded).
    coverage = {
        "grade": grade,
        "topic_tests": topic_tests,
        "topic_test_count": len(submitted_ids),
        "topic_tests_submitted": len(submitted_ids),
        "topic_tests_blueprint_only": len(forms) - len(submitted_ids),
        "fast_present": bool(fast_codes),
        "standards_total": len(codes),
        "from_topic_only": sum(1 for c in codes if _source(c) == "topic"),
        "from_fast_only": sum(1 for c in codes if _source(c) == "fast"),
        "from_both": sum(1 for c in codes if _source(c) == "both"),
    }
    return domains, coverage


def _condense_domains(domains: list, max_standards: int) -> tuple:
    """Keep only the `max_standards` WEAKEST standards across all domains, holding
    the existing domain grouping and weakest-first order. Returns (domains, kept,
    dropped) so the packet can say how many standards were set aside.

    For a short (e.g. 2-day) review you can't reteach everything, so this focuses
    the packet on where the class is weakest — standards with no score yet (weak
    None) come last and are the first to be dropped."""
    flat = [s for d in domains for s in d.get("standards", [])]
    total = len(flat)
    if max_standards is None or total <= max_standards:
        return domains, total, 0
    ranked = sorted(
        flat,
        key=lambda s: (s.get("weak_pct") is None,
                       s.get("weak_pct") if s.get("weak_pct") is not None else 999.0,
                       s.get("code", "")))
    keep = {s.get("code") for s in ranked[:max_standards]}
    out = []
    for d in domains:
        kept = [s for s in d.get("standards", []) if s.get("code") in keep]
        if kept:
            out.append({**d, "standards": kept})
    return out, len(keep), total - len(keep)


def _run_review_packet_job(packet_id: str, grade: str,
                           number_max_override: int | None = None,
                           max_standards: int | None = None,
                           practice_per: int | None = None,
                           compact: bool = False,
                           reference_charts: bool = True):
    """Background generation of the cumulative PM2 review packet for a grade:
    gather every tested standard (topic tests + FAST), then write a worked example
    + practice per standard, grouped by domain. Runs in its own DB session.

    Condensed knobs (for a short pre-test review): `max_standards` caps to the
    weakest N, `practice_per` sets problems per standard, `compact` picks a
    tighter print layout and `reference_charts` can drop the reference pages."""
    from app.db.session import SessionLocal
    from app.tier2_vocab import tier2_for_standards

    db = SessionLocal()
    try:
        rec = db.get(DiPacket, packet_id)
        if not rec:
            return
        domains, coverage = _review_scope(db, rec.tenant_id, grade)
        domains, kept_n, dropped_n = _condense_domains(domains, max_standards)
        coverage = {**coverage, "standards_in_packet": kept_n,
                    "standards_dropped": dropped_n,
                    "condensed": bool(max_standards)}
        # Flatten resolved standards for Tier-2 vocabulary.
        all_std = [s for d in domains for s in d.get("standards", [])]
        tier2 = [e["word"] for e in tier2_for_standards(all_std)] if all_std else []
        number_max = _effective_number_max(None, number_max_override, grade)

        from sqlalchemy.orm.attributes import flag_modified

        def _progress(done, total, name):
            # Live progress so the page can show '3 of 6 domains — Fractions…'
            try:
                rec.content = {**(rec.content or {}), "_progress": {
                    "done": done, "total": total, "name": name}}
                db.add(rec)
                db.commit()
            except Exception:
                db.rollback()

        packet = generate_review_packet(domains, grade, number_max=number_max,
                                        tier2=tier2, progress_cb=_progress,
                                        practice_per=practice_per)
        # Keep every multiple-choice answer inside its choices (study worked
        # examples + practice), reusing the DI answer-reconciler per item.
        for d in packet.get("domains", []):
            for i, s in enumerate(d.get("standards", [])):
                w = s.get("worked")
                if isinstance(w, dict) and w.get("choices"):
                    _ensure_answer_in_choices(w, f"rw{i}")
                for j, p in enumerate(s.get("practice", []) or []):
                    if isinstance(p, dict) and p.get("choices"):
                        _ensure_answer_in_choices(p, f"rp{i}-{j}")
        packet["number_max"] = number_max
        std_total = sum(len(d.get("standards", [])) for d in packet.get("domains", []))
        packet["standards_total"] = std_total
        packet["coverage"] = coverage  # what this review is (and isn't) built from
        # Layout hints for the renderer (a tighter, fewer-pages print for a short
        # pre-test review).
        packet["compact"] = bool(compact)
        packet["reference_charts"] = bool(reference_charts)
        packet["condensed"] = bool(max_standards)
        from app.packet_qa import qa_normalize
        _issues = qa_normalize(packet, grade)  # final safety net: fix/flag problems
        packet["_qa"] = {"issues": _issues, "ok": not _issues}

        rec.content = packet
        rec.ai_generated = bool(packet.get("ai_generated"))
        if not packet.get("domains"):
            rec.status = "error"
            rec.error = (packet.get("ai_status")
                         or "No tested standards were found for this grade yet.")
        else:
            rec.status = "ready"
            rec.error = ""
        db.add(rec)
        db.commit()
    except Exception as e:
        db.rollback()
        rec = db.get(DiPacket, packet_id)
        if rec:
            rec.status = "error"
            rec.error = f"{type(e).__name__}: {str(e)[:300]}"
            db.add(rec)
            db.commit()
    finally:
        db.close()


class _DiPacketReq(BaseModel):
    grade: str
    standard: str = ""
    form_id: str = ""
    teacher: str = ""  # "" = grade-wide; else target this class's deficiencies
    enrichment: bool = False  # True = Dig Deeper packet for the all-Green kids
    asd: bool = False  # True = adapt the packet for a class of students with autism
    number_max: int | None = None  # cap the biggest number used (overrides auto)


class _ReviewReq(BaseModel):
    grade: str
    number_max: int | None = None  # cap the biggest number used (overrides default)
    # Length of the review:
    #   "full"  — every tested standard, full practice (the default, heaviest)
    #   "light" — every tested standard but ONE quick problem each + compact layout
    #             (covers it all, far fewer pages)
    #   "focused" — only the ~10 weakest standards (deficiency-focused, shortest)
    # `condensed: true` is kept for back-compat and means "focused".
    mode: str = ""
    condensed: bool = False
    max_standards: int | None = None     # cap to the weakest N standards
    practice_per: int | None = None      # practice problems per standard
    reference_charts: bool | None = None  # include the reference pages


class _ProblemRef(BaseModel):
    domain: int           # index into content["domains"]
    standard: int         # index into that domain's "standards"
    slot: str = "practice"  # "worked" | "practice"
    index: int | None = None  # which practice item (ignored for "worked")


class _ProblemEditReq(_ProblemRef):
    patch: dict = {}      # fields to merge into the problem (text, answer, choices…)


def _review_rec(db, user, packet_id: str) -> DiPacket:
    """The review DiPacket for these per-problem edits (404 if missing / not a
    ready review packet)."""
    rec = db.get(DiPacket, packet_id)
    if not rec or rec.tenant_id != user.tenant_id:
        raise HTTPException(404, "Packet not found")
    if not isinstance(rec.content, dict) or rec.content.get("format") != "review":
        raise HTTPException(400, "This is not a review packet.")
    return rec


def _review_locate(content: dict, ref: _ProblemRef):
    """Return (standard_dict, item_dict) for a problem reference, or None."""
    doms = content.get("domains") or []
    if not (0 <= ref.domain < len(doms)):
        return None
    stds = (doms[ref.domain] or {}).get("standards") or []
    if not (0 <= ref.standard < len(stds)):
        return None
    s = stds[ref.standard]
    if ref.slot == "worked":
        return s, (s.get("worked") or {})
    prac = s.get("practice") or []
    if ref.index is None or not (0 <= ref.index < len(prac)):
        return None
    return s, prac[ref.index]


def _review_store(content: dict, ref: _ProblemRef, item: dict) -> None:
    s = content["domains"][ref.domain]["standards"][ref.standard]
    if ref.slot == "worked":
        s["worked"] = item
    else:
        s.setdefault("practice", [])[ref.index] = item


class _ApproveReq(BaseModel):
    approved: bool = True


def _last_name(name: str) -> str:
    return (name or "").strip().split(" ")[-1].lower()


def _staff_index(db, tenant_id) -> tuple[dict, dict]:
    """Index the staff directory two ways so we can connect it to the master
    schedule: by teacher name (full + last), and by SECTION CODE. The code index
    matters because ASD rows on the master schedule carry the code (A13) as the
    'teacher', with no real name — this is how we resolve them to a person."""
    by_name: dict = {}
    by_section: dict = {}
    for s in db.query(StaffMember).filter(
            StaffMember.tenant_id == tenant_id, StaffMember.active == True).all():  # noqa: E712
        entry = {"section": s.section, "grade": s.grade, "program": s.program,
                 "name": s.name, "room": s.room, "role": s.role,
                 "teaches_math": s.teaches_math, "birthday": s.birthday}
        if s.name:
            by_name[s.name.lower()] = entry
            by_name.setdefault(_last_name(s.name), entry)
        if s.section:
            by_section[s.section.strip().upper()] = entry
    return by_name, by_section


def _resolve_teacher(raw: str, by_name: dict, by_section: dict) -> dict | None:
    """Match a master-schedule teacher label to a directory person — by full
    name, last name, or (for ASD rows) the section code it was stored under."""
    if not raw:
        return None
    return (by_name.get(raw.lower())
            or by_section.get(raw.strip().upper())
            or by_name.get(_last_name(raw)))


def _schedule_grouped(db, tenant_id) -> dict:
    """Rebuild the per-grade / per-teacher / per-day view from stored blocks."""
    from app.schedule_import import DAY_ORDER
    rows = db.query(ScheduleBlock).filter(
        ScheduleBlock.tenant_id == tenant_id).all()
    by_name, by_section = _staff_index(db, tenant_id)
    def _blank():
        return {"math": [], "di": [], "planning": []}
    teachers: dict = {}
    for b in rows:
        key = (b.grade, b.room, b.teacher_name)
        t = teachers.setdefault(key, {
            "grade": b.grade, "room": b.room, "teacher": b.teacher_name,
            "program": getattr(b, "program", "") or "",
            "days": {d: _blank() for d in DAY_ORDER}})
        day = t["days"].setdefault(b.day, _blank())
        if b.kind == "math":
            day["math"].append({"start": b.start_time, "end": b.end_time})
        elif b.kind == "planning":
            day.setdefault("planning", []).append(
                {"subject": b.subject, "start": b.start_time, "end": b.end_time})
        else:
            day["di"].append({"subject": b.subject, "start": b.start_time, "end": b.end_time})
    for t in teachers.values():
        for d in t["days"].values():
            for k in ("math", "di", "planning"):
                d.setdefault(k, []).sort(key=lambda x: x["start"])
        t["teaches_math"] = any(t["days"][d]["math"] for d in t["days"])
        # Connect this Math/DI row to the staff directory: stamp the section code
        # and, for ASD rows that carry the code as the 'teacher', resolve it to
        # the real person so the schedule, visit planner and host lists all show
        # a name instead of a bare code.
        raw = t["teacher"]
        match = _resolve_teacher(raw, by_name, by_section)
        t["code"] = raw.strip().upper() if raw.strip().upper() in by_section else ""
        t["section"] = (match["section"] if match else "") or t.get("code", "")
        if match:
            if match.get("name"):
                t["teacher"] = match["name"]
            if not t.get("program"):
                t["program"] = match.get("program", "")
            t["teaches_math"] = t["teaches_math"] or bool(match.get("teaches_math"))
            t["unmatched"] = False
        else:
            t["unmatched"] = True
    by_grade: dict = {}
    for t in sorted(teachers.values(), key=lambda x: (x["grade"], x["room"], x["teacher"])):
        by_grade.setdefault(t["grade"], []).append(t)
    return by_grade


# --- Staff / section directory ------------------------------------------------

def _schedule_conn(db, tenant_id) -> dict:
    """A lookup from the master schedule keyed by teacher name AND section code,
    giving each teacher's Math times and DI windows — so the Staff directory can
    show, per person, when they teach math and when they can run Math DI."""
    conn: dict = {}
    for grade, ts in _schedule_grouped(db, tenant_id).items():
        for t in ts:
            math_times = sorted({f"{m['start']}-{m['end']}"
                                 for d in t["days"].values() for m in d["math"]})
            di_windows = sorted({f"{x['start']}-{x['end']}"
                                 for d in t["days"].values() for x in d["di"]})
            info = {"math_times": math_times, "di_windows": di_windows}
            if t.get("teacher"):
                conn[t["teacher"].lower()] = info
            if t.get("section"):
                conn[t["section"].strip().upper()] = info
    return conn


def _staff_grouped(db, tenant_id) -> dict:
    """The staff directory grouped by grade, sections sorted, for the Staff page
    and the AI. Each row says whose class a code belongs to AND — connected to
    the master schedule — that teacher's Math time and DI window."""
    order = {"K": 0, "1": 1, "2": 2, "3": 3, "PK": 4, "VPK": 5}
    rows = db.query(StaffMember).filter(
        StaffMember.tenant_id == tenant_id, StaffMember.active == True).all()  # noqa: E712
    conn = _schedule_conn(db, tenant_id)
    by_grade: dict = {}
    for s in rows:
        sched = conn.get(s.name.lower()) or conn.get((s.section or "").strip().upper()) or {}
        by_grade.setdefault(s.grade, []).append({
            "section": s.section, "grade": s.grade, "program": s.program,
            "name": s.name, "room": s.room, "role": s.role,
            "teaches_math": s.teaches_math, "ext": s.ext, "birthday": s.birthday,
            "math_times": sched.get("math_times", []),
            "di_windows": sched.get("di_windows", []),
            "in_schedule": bool(sched)})
    for g in by_grade:
        by_grade[g].sort(key=lambda x: (x["program"], x["section"]))
    return dict(sorted(by_grade.items(), key=lambda kv: order.get(kv[0], 99)))


def _form_summary(db, form: AssessmentForm) -> dict:
    """One form's standards breakdown (items + points per standard)."""
    items = db.query(AssessmentItem).filter(
        AssessmentItem.form_id == form.id).order_by(AssessmentItem.position).all()
    per_std: dict = {}
    for it in items:
        if not it.standard:
            continue
        e = per_std.setdefault(it.standard, {"standard": it.standard,
                                             "items": 0, "points": 0.0,
                                             "positions": []})
        e["items"] += 1
        e["points"] += it.points
        e["positions"].append(it.position)
    # How many items carry captured question text (a "stem"). DI mirrors the real
    # questions only when these are present — captured when the TEST pdf is
    # attached at import (vision reads its figures). Surfacing this lets a coach
    # see at a glance whether a test is ready to drive a question-faithful DI
    # packet, or needs re-uploading WITH the test pdf.
    stems_n = sum(1 for it in items if (it.stem or "").strip())
    return {
        "id": form.id, "test_name": form.test_name, "test_id": form.test_id,
        "grade": form.grade, "topic_code": form.topic_code,
        "subject": form.subject, "item_count": form.item_count,
        "total_points": form.total_points, "standards": form.standards or [],
        "by_standard": sorted(per_std.values(), key=lambda x: -x["points"]),
        "questions_captured": stems_n,
        "stems_captured": stems_n > 0,
    }


def _std_desc_map(db) -> dict:
    """code -> short standard description, to label the standards we track."""
    out: dict = {}
    for s in db.query(Standard).all():
        out[s.code] = s.description
    return out


def _color_for(grade: str, pct: float | None) -> dict:
    """Level (1-5) + color name/hex for a percent, via the Math Goal rubric."""
    from app.goal_rubric import topic_color
    tc = topic_color(grade, pct) if pct is not None else None
    return tc or {"level": 0, "color": "", "hex": ""}


def _norm_grade_key(g) -> str:
    return norm.grade_key(g)


def _grade_label(g: str) -> str:
    return norm.grade_label(g)


def _roster_students_for_rows(db, tenant_id, rows) -> list:
    """Roster Student for each results row that matches (district id, then
    name in either order). Unmatched rows are skipped."""
    students = active_students(
        db.query(Student).filter(Student.tenant_id == tenant_id)).all()
    by_did = {_id_key(s.district_student_id): s for s in students if s.district_student_id}
    by_name = {}
    for s in students:
        by_name[_name_key(f"{s.first_name} {s.last_name}")] = s
    out = []
    for r in rows:
        sid = r.get("student_id") if isinstance(r, dict) else r.student_id
        nm = r.get("student_name") if isinstance(r, dict) else r.student_name
        stu = by_did.get(_id_key(sid)) or by_name.get(_name_key(nm or ""))
        if stu:
            out.append(stu)
    return out


def _grade_mismatch(db, tenant_id, f: AssessmentForm, rows) -> str:
    """A message when most roster-matched students in this upload are NOT in
    the test's grade; '' when the grades agree or too few students match."""
    want = _norm_grade_key(f.grade)
    matched = _roster_students_for_rows(db, tenant_id, rows)
    if len(matched) < 3 or not want:
        return ""
    counts: dict = {}
    for s in matched:
        g = _norm_grade_key(s.grade_level)
        counts[g] = counts.get(g, 0) + 1
    other = sum(n for g, n in counts.items() if g != want)
    if other / len(matched) <= 0.5:
        return ""
    top = max((g for g in counts if g != want), key=lambda g: counts[g])
    return (f"These results look like {_grade_label(top)} students "
            f"({counts[top]} of {len(matched)} matched on the roster), but this test is "
            f"{_grade_label(want)} {f.topic_code}. Nothing was saved. Upload them to the "
            f"{_grade_label(top)} test instead (add its answer key first if it isn't there).")


def _topic_period(topic_code: str) -> str:
    """'Topic 1' -> 'TP1'. The period key Reports/Analysis read topic scores by."""
    import re as _re
    m = _re.search(r"(\d+)", topic_code or "")
    return f"TP{m.group(1)}" if m else (topic_code or "TP").replace(" ", "").upper()


def _student_teacher_map(db, tenant_id) -> dict:
    """student.id -> teacher display name, from the roster (Enrollment ->
    ClassRoom -> teacher User). Prefers the student's MATH class, then homeroom,
    then any class, so a topic-test result lands under the right teacher."""
    q = (db.query(Enrollment, ClassRoom, User)
         .join(ClassRoom, Enrollment.class_id == ClassRoom.id)
         .join(User, ClassRoom.teacher_id == User.id)
         .filter(ClassRoom.tenant_id == tenant_id))
    rank = {"MATH": 0, "HOMEROOM": 1}
    best: dict = {}
    for en, cls, tch in q.all():
        r = rank.get((cls.subject or "").upper(), 2)
        name = (tch.name or "").strip() or (cls.name or "").strip()
        if not name:
            continue
        cur = best.get(en.student_id)
        if cur is None or r < cur[0]:
            best[en.student_id] = (r, name)
    return {sid: v[1] for sid, v in best.items()}


def _id_key(v) -> str:
    """Student-id key (ignores leading zeros). Canonical impl in app.norm."""
    return norm.id_key(v)


def _name_key(name: str) -> str:
    """Roster student-name key. Canonical impl in app.norm."""
    return norm.roster_name_key(name)


def _grade_key(g: str) -> str:
    """Grade key ('K'/'KG'/'Kinder'/'0' == 'K', '01'/'Grade 1' == '1'). Canonical
    impl in app.norm."""
    return norm.grade_key(g)


def _fill_teacher_from_roster(db, tenant_id, rows, grade: str = "") -> int:
    """When the results file has no teacher/class column, look each student up in
    the roster (by district id, then by name) and fill their teacher, so the
    per-class breakdown and DI packets still work. Mutates rows; returns how many
    teachers were filled.

    When `grade` is given it is GRADE-SCOPED: a student is matched only if their
    grade matches the form's, and on a duplicate district id across grades the
    form-grade student wins. A match in another grade is NOT used (the row stays
    unmatched) so a Kinder student can never stamp a Grade-1 result with a
    Kindergarten teacher. Falls back to grade-agnostic when no student is in the
    form's grade, so a grade-label mismatch can't blank the whole upload."""
    if not rows or all((r.get("teacher_name") or "").strip() for r in rows):
        return 0
    students = active_students(
        db.query(Student).filter(Student.tenant_id == tenant_id)).all()
    fg = _grade_key(grade)
    scoped = fg and any(_grade_key(s.grade_level) == fg for s in students)

    def _better(a, b):   # prefer a form-grade student when ids/names collide
        if not scoped:
            return False
        return (_grade_key(a.grade_level) == fg) and (_grade_key(b.grade_level) != fg)

    by_did: dict = {}
    for s in students:
        if s.district_student_id:
            k = _id_key(s.district_student_id)
            if k not in by_did or _better(s, by_did[k]):
                by_did[k] = s
    by_name: dict = {}
    def _add_name(key, s):
        if key and (key not in by_name or _better(s, by_name[key])):
            by_name[key] = s
    for s in students:
        full = f"{s.first_name} {s.last_name}"
        _add_name(full.strip().lower(), s)
        _add_name(f"{s.last_name} {s.first_name}".strip().lower(), s)
        _add_name(_name_key(full), s)   # order/punctuation-insensitive
    tmap = _student_teacher_map(db, tenant_id)
    filled = 0
    for r in rows:
        if (r.get("teacher_name") or "").strip():
            continue
        stu = by_did.get(_id_key(r.get("student_id")))
        if not stu:
            raw = r.get("student_name") or ""
            nm = " ".join(raw.replace(",", " ").split()).lower()
            stu = by_name.get(nm) or by_name.get(_name_key(raw))
        # Never label a result with a different grade's teacher — leave it
        # unmatched instead (shows as 'fix roster', not a Kinder class).
        if stu and scoped and _grade_key(stu.grade_level) != fg:
            continue
        if stu and tmap.get(stu.id):
            r["teacher_name"] = tmap[stu.id]
            filled += 1
    return filled


def _link_topic_results_to_students(db, tenant_id, f: AssessmentForm, rows) -> int:
    """Upsert a StudentAssessment (source=TOPIC) per matched roster student so a
    topic test's percents appear in Reports and Goal Analysis. Match by district
    student id, then by full name. Percent is stored as a 0-1 fraction (the shape
    Reports expects). Returns how many were linked."""
    students = active_students(
        db.query(Student).filter(Student.tenant_id == tenant_id)).all()
    by_did = {_id_key(s.district_student_id): s for s in students if s.district_student_id}
    by_name = {}
    for s in students:
        by_name[f"{s.first_name} {s.last_name}".strip().lower()] = s
        by_name.setdefault(f"{s.last_name} {s.first_name}".strip().lower(), s)
    period = _topic_period(f.topic_code)
    subject = (f.subject or "MATH").upper()
    n = 0
    for r in rows:
        stu = by_did.get(_id_key(r.get("student_id")))
        if not stu:
            # Names may arrive as "Last, First" (Performance Matters) — drop the
            # comma so it matches the roster's "last first" key.
            nm = (r.get("student_name") or "").replace(",", " ")
            nm = " ".join(nm.split()).lower()
            stu = by_name.get(nm)
        if not stu:
            continue
        frac = round(r["percent"] / 100.0, 4)
        existing = db.query(StudentAssessment).filter(
            StudentAssessment.tenant_id == tenant_id,
            StudentAssessment.student_id == stu.id,
            StudentAssessment.source == "TOPIC",
            StudentAssessment.subject == subject,
            StudentAssessment.period == period).first()
        if existing:
            existing.percent = frac
            existing.label = f.topic_code
            db.add(existing)
        else:
            db.add(StudentAssessment(
                tenant_id=tenant_id, student_id=stu.id, source="TOPIC",
                subject=subject, period=period, percent=frac, label=f.topic_code))
        n += 1
    return n


def _results_analysis(db, f: AssessmentForm) -> dict:
    """Class averages, per-standard mastery, and most-missed questions — grade
    wide and by class — all color-coded, from stored TopicResult rows."""
    rows = db.query(TopicResult).filter(TopicResult.form_id == f.id).all()
    # Drop rows for teachers the Master Schedule places in another grade (e.g. a
    # Kindergarten teacher whose class got attached to a Grade-1 test), so this
    # grade's analysis — averages, classes, most-missed — is not polluted.
    bad = _wrong_grade_teachers(db, f)
    if bad:
        rows = [r for r in rows if r.teacher_name not in bad]
    if not rows:
        return {"students": 0, "classes": [], "by_standard": [],
                "most_missed": [], "students_list": []}
    items = {it.position: it for it in db.query(AssessmentItem).filter(
        AssessmentItem.form_id == f.id).all()}
    desc = _std_desc_map(db)
    # How many questions on the test assess each standard — so proficiency % is
    # read WITH the evidence behind it (0% on 1 item is weaker than 40% on 9).
    std_items: dict = {}
    for it in items.values():
        if it.scored:
            std_items[it.standard] = std_items.get(it.standard, 0) + 1

    def std_block(subset):
        agg: dict = {}
        for r in subset:
            for std, v in (r.by_standard or {}).items():
                e = agg.setdefault(std, {"earned": 0.0, "possible": 0.0})
                e["earned"] += v.get("earned", 0.0)
                e["possible"] += v.get("possible", 0.0)
        n = len(subset)
        out = []
        for std, v in agg.items():
            pct = round(100.0 * v["earned"] / v["possible"], 1) if v["possible"] else None
            nq = std_items.get(std, 0)
            # Average questions correct per student on this standard.
            avg_correct = round(v["earned"] / n, 1) if n else None
            out.append({"standard": std, "description": desc.get(std, ""),
                        "percent": pct, "questions": nq,
                        "avg_correct": avg_correct, "students": n,
                        **_color_for(f.grade, pct)})
        return sorted(out, key=lambda x: (x["percent"] if x["percent"] is not None else 999))

    def missed_block(subset, n):
        cnt: dict = {}
        for r in subset:
            for pos in (r.missed_positions or []):
                cnt[pos] = cnt.get(pos, 0) + 1
        out = []
        for pos, c in cnt.items():
            it = items.get(pos)
            out.append({
                "position": pos, "missed": c,
                "miss_pct": round(100.0 * c / n, 1) if n else 0,
                "standard": it.standard if it else "",
                "correct_response": it.correct_response if it else "",
                "stem": (it.stem if it else "")[:240]})
        return sorted(out, key=lambda x: -x["missed"])

    # By class.
    by_class: dict = {}
    for r in rows:
        by_class.setdefault(r.teacher_name or "—", []).append(r)
    classes = []
    for cls, subset in sorted(by_class.items()):
        avg = round(sum(r.percent for r in subset) / len(subset), 1)
        bs = std_block(subset)
        di = _di_target(bs)
        # Count the tier of each student ON THE TARGET STANDARD, so a
        # high-average class that still has Red (Intensive) kids is never
        # dismissed as pure enrichment.
        tcounts = {t["name"]: 0 for t in _DI_ROTATION}
        for r in subset:
            by = (r.by_standard or {}).get(di["standard"])
            p = (100.0 * by["earned"] / by["possible"]
                 if by and by.get("possible") else r.percent)
            tcounts[_di_tier_for(p)["name"]] += 1
        red = tcounts.get("Intensive", 0)
        yellow = tcounts.get("Cusp", 0)
        green = tcounts.get("Strategic", 0)
        # A class needs a reteach packet on its weakest standard whenever ANY
        # student is below proficient (Red or Yellow) — the packet tiers them.
        # Enrichment-only when every kid is Green (proficient).
        needs_di = (red > 0 or yellow > 0)
        note = di["note"] if di["note"] and "already proficient" not in di["note"] else ""
        if not needs_di:
            note = "every student is proficient (Green) on the weakest standard"
        classes.append({
            "teacher": cls, "students": len(subset), "avg_percent": avg,
            **_color_for(f.grade, avg),
            "by_standard": bs,
            "di_target": di["standard"], "di_target_pct": di["percent"],
            "needs_di": needs_di, "di_note": note,
            "red_on_target": red, "yellow_on_target": yellow,
            "green_on_target": green,
            "most_missed": missed_block(subset, len(subset))[:5]})

    grade_avg = round(sum(r.percent for r in rows) / len(rows), 1)
    students_list = sorted(
        [{"student_name": r.student_name, "student_id": r.student_id,
          "teacher": r.teacher_name, "percent": r.percent,
          **_color_for(f.grade, r.percent),
          "missed": r.missed_positions or []} for r in rows],
        key=lambda x: (x["teacher"], -x["percent"]))
    return {
        "students": len(rows), "grade_avg": grade_avg,
        **_color_for(f.grade, grade_avg),
        "classes": classes,
        "by_standard": std_block(rows),
        "most_missed": missed_block(rows, len(rows))[:10],
        "students_list": students_list,
    }


def _assessment_results_brief(db, f: AssessmentForm) -> dict | None:
    """A compact results snapshot for the AI Coach: grade avg, per-class avgs,
    the weakest standard, and the most-missed questions. None if no results."""
    n = db.query(TopicResult).filter(TopicResult.form_id == f.id).count()
    if not n:
        return None
    a = _results_analysis(db, f)
    weakest = a["by_standard"][0] if a.get("by_standard") else None
    return {
        "students": a["students"], "grade_avg": a.get("grade_avg"),
        "color": a.get("color"),
        "classes": [{"teacher": c["teacher"], "avg": c["avg_percent"],
                     "color": c["color"]} for c in a.get("classes", [])],
        "weakest_standard": weakest and {
            "standard": weakest["standard"], "percent": weakest["percent"],
            "color": weakest["color"]},
        "most_missed": [{"q": m["position"], "standard": m["standard"],
                         "miss_pct": m["miss_pct"]} for m in a.get("most_missed", [])[:5]],
    }


def _home_results_focus(db, tenant_id) -> list[dict]:
    """Per grade, the most recent topic test WITH results — its grade average,
    the weakest standard to target for DI, and the lowest class — so Home shows
    the coach where to put DI energy this week."""
    forms = (db.query(AssessmentForm)
             .filter(AssessmentForm.tenant_id == tenant_id)
             .order_by(AssessmentForm.grade, AssessmentForm.created_at.desc()).all())
    seen, out = set(), []
    for f in forms:
        if f.grade in seen:
            continue
        brief = _assessment_results_brief(db, f)
        if not brief:
            continue
        seen.add(f.grade)
        classes = brief.get("classes", [])
        lowest = min(classes, key=lambda c: c["avg"]) if classes else None
        out.append({
            "grade": f.grade, "topic": f.topic_code, "form_id": f.id,
            "grade_avg": brief.get("grade_avg"), "color": brief.get("color"),
            "weakest_standard": brief.get("weakest_standard"),
            "lowest_class": lowest,
            "most_missed": brief.get("most_missed", [])[:3]})
    order = {"K": 0, "1": 1, "2": 2, "3": 3, "4": 4}
    out.sort(key=lambda x: order.get(x["grade"], 99))
    return out


def _collab_host_suggestions(db, tenant_id) -> dict:
    """Per grade, this year's math teachers split by Gen Ed / ASD — to assign a
    meeting host from real teachers instead of last year's names."""
    grouped = _schedule_grouped(db, tenant_id)
    out: dict = {}
    for grade, ts in grouped.items():
        gen = sorted({t["teacher"] for t in ts if t.get("teaches_math") and not t.get("program")})
        asd = sorted({t["teacher"] for t in ts if t.get("teaches_math") and t.get("program") == "ASD"})
        out[grade] = {"Gen Ed": gen, "ASD": asd}
    return out


class CollabIn(BaseModel):
    week: str = "A"
    day: str = ""
    time: str = ""
    grade: str = ""
    group: str = ""
    host: str = ""
    note: str = ""


class FrameworkTopicIn(BaseModel):
    grade: str
    topic_code: str
    component_key: str = ""   # blank -> use next week's (planning) lens




# Re-export every module-level name (helpers, models, router, imported
# symbols) so domain submodules can `from ._common import *` and keep the
# route handlers byte-for-byte identical to the original single file.
__all__ = [n for n in dir() if not n.startswith("__")]
