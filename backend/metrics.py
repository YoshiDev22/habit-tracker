"""
Capa de métricas (épica 30, Fase 3): las cifras de los reportes, calculadas una
sola vez en el backend. Las usarán la vista de reportes, la IA (que recibe este
JSON, nunca los registros crudos) y el export.

Mismo criterio que Reportes, la Lista y las tarjetas: solo sesiones `focus`, por
`session_date` (la fecha LOCAL que mandó el cliente). Las horas del día
(nocturnas, horario habitual) se calculan con el huso del usuario
(backend/days.py) sobre `started_at`/`ended_at`, que están en UTC.

Nada se excluye: el tiempo por confirmar (needs_review), las sesiones largas,
los solapes y las duraciones raras se cuentan y se listan en `to_review`, para
que el usuario decida.
"""
import statistics
from collections import Counter, defaultdict
from datetime import date as date_type, datetime, time, timedelta, timezone
from typing import Dict, List, Optional

from sqlmodel import Session, select

from backend.days import work_calendar
from backend.models import Place, PomodoroSession, Project, Tag, Task, TaskTag, User

NIGHT_FROM = time(23, 0)          # "sesiones nocturnas: después de las 23 h"
NIGHT_UNTIL = time(5, 0)          # ...y de madrugada
AFTERNOON_FROM = time(16, 0)      # "0.9 h después de las 16 h"
LONG_SESSION_SECONDS = 4 * 3600   # el brief las listaba aparte
POMODORO_CUT_MARGIN = 60          # un pomodoro de 25 min con menos de 24 está cortado
TOP_TASKS = 10
# The hours of the day a place is crossed with ("office work taken home at night"),
# each from its start to the next one's
DAY_PARTS = (("early", time(0)), ("morning", time(5)), ("afternoon", time(12)), ("evening", time(19)))


def _local(moment: datetime, zone) -> datetime:
    return moment.replace(tzinfo=timezone.utc).astimezone(zone)


def _clock(moment: datetime) -> str:
    return moment.strftime("%H:%M")


def _hours_since(day: date_type, moment: datetime) -> float:
    """Horas desde la medianoche local de `day`: una sesión del lunes que acaba
    a las 00:30 del martes termina a las 24.5 h del lunes, no a las 0.5 h."""
    midnight = datetime.combine(day, time(0), tzinfo=moment.tzinfo)
    return (moment - midnight).total_seconds() / 3600


def _overlap_seconds(start: datetime, end: datetime, window_start: datetime, window_end: datetime) -> int:
    return max(0, int((min(end, window_end) - max(start, window_start)).total_seconds()))


def _is_night(start: datetime, end: datetime) -> bool:
    if end.date() > start.date():
        return True
    return any(t.time() >= NIGHT_FROM or t.time() < NIGHT_UNTIL for t in (start, end))


def _day_parts(start: datetime, end: datetime, seconds: int) -> Counter:
    """How many of a session's seconds fall in each part of the day. A paused session
    lasts less than its clock says, so the seconds go in proportion and add up exactly.
    Before 5:00 still counts as the night before."""
    parts = Counter()
    edges = []
    day = start.date()
    while day <= end.date():
        edges += [(datetime.combine(day, at, tzinfo=start.tzinfo), name) for name, at in DAY_PARTS]
        day += timedelta(days=1)
    edges.append((datetime.combine(day, time(0), tzinfo=start.tzinfo), None))
    for (since, name), (until, _) in zip(edges, edges[1:]):
        parts["night" if name in ("early", "evening") else name] += _overlap_seconds(start, end, since, until)
    span = sum(parts.values())
    if not span:
        return Counter({max(parts, key=parts.get) if parts else "morning": seconds})
    shares = Counter({name: value * seconds // span for name, value in parts.items() if value})
    shares[shares.most_common(1)[0][0]] += seconds - sum(shares.values())
    return shares


def _by_place(rows, calendar, places: Dict[int, Place], total: int) -> List[dict]:
    """Time per place, the longest first, with the part of the day and how much was on
    non-working days. The records without a place are one more row (place_id None)."""
    out: Dict[Optional[int], dict] = {}
    for s, start, end in rows:
        place = places.get(s.place_id)
        entry = out.setdefault(place.id if place else None, {
            "place_id": place.id if place else None, "name": place.name if place else "Sin lugar",
            "color": place.color if place else None, "seconds": 0,
            "morning_seconds": 0, "afternoon_seconds": 0, "night_seconds": 0, "off_day_seconds": 0})
        entry["seconds"] += s.duration_seconds
        for part, seconds in _day_parts(start, end, s.duration_seconds).items():
            entry[f"{part}_seconds"] += seconds
        if not calendar.is_workday(s.session_date):
            entry["off_day_seconds"] += s.duration_seconds
    for entry in out.values():
        entry["pct"] = round(entry["seconds"] * 100 / total) if total else None
    return sorted(out.values(), key=lambda e: (e["place_id"] is None, -e["seconds"]))


def compute_metrics(session: Session, user: User, date_from: date_type, date_to: date_type,
                    today: date_type) -> dict:
    calendar = work_calendar(session, user.id, date_from, date_to)
    zone = calendar.zone
    last_day = min(date_to, today)

    sessions = session.exec(
        select(PomodoroSession).where(
            PomodoroSession.user_id == user.id,
            PomodoroSession.mode == "focus",
            PomodoroSession.session_date >= date_from,
            PomodoroSession.session_date <= date_to,
        ).order_by(PomodoroSession.started_at)
    ).all()

    task_ids = {s.task_id for s in sessions if s.task_id is not None}
    tasks = {t.id: t for t in session.exec(select(Task).where(Task.user_id == user.id)).all()} if task_ids else {}
    projects = {p.id: p for p in session.exec(select(Project).where(Project.user_id == user.id)).all()}
    tags_by_task: Dict[int, List[Tag]] = defaultdict(list)
    if task_ids:
        for task_id, tag in session.exec(
            select(TaskTag.task_id, Tag).join(Tag, Tag.id == TaskTag.tag_id)
            .where(TaskTag.user_id == user.id, TaskTag.task_id.in_(list(task_ids)))
        ).all():
            tags_by_task[task_id].append(tag)

    rows = []
    for s in sessions:
        start, end = _local(s.started_at, zone), _local(s.ended_at, zone)
        rows.append((s, start, end))

    total = sum(s.duration_seconds for s in sessions)
    by_day = Counter()
    for s in sessions:
        by_day[s.session_date] += s.duration_seconds

    # Días del periodo (hasta hoy) y cuáles eran hábiles
    days = [date_from + timedelta(days=i) for i in range((last_day - date_from).days + 1)] if last_day >= date_from else []
    workdays = [d for d in days if calendar.is_workday(d)]
    active_days = sorted(d for d in by_day if by_day[d] > 0)
    active_values = [by_day[d] for d in active_days]

    # Lugar: [] mientras la cuenta no lo use en el periodo
    places = {p.id: p for p in session.exec(select(Place).where(Place.user_id == user.id)).all()}
    by_place = _by_place(rows, calendar, places, total) if any(s.place_id in places for s in sessions) else []

    # Origen y pomodoros
    by_source = Counter()
    for s in sessions:
        by_source[s.source] += s.duration_seconds
    pomodoros = [s for s in sessions if s.source == "timer" and s.planned_seconds > 0]
    cut = [s for s in pomodoros if not s.was_completed or s.duration_seconds < s.planned_seconds - POMODORO_CUT_MARGIN]

    # Horario: primera hora de inicio y última de fin de cada día hábil con tiempo
    first_start: Dict[date_type, datetime] = {}
    last_end: Dict[date_type, datetime] = {}
    after_afternoon = 0
    night = []
    for s, start, end in rows:
        if s.session_date not in first_start or start < first_start[s.session_date]:
            first_start[s.session_date] = start
        if s.session_date not in last_end or end > last_end[s.session_date]:
            last_end[s.session_date] = end
        afternoon = datetime.combine(start.date(), AFTERNOON_FROM, tzinfo=start.tzinfo)
        midnight = datetime.combine(start.date() + timedelta(days=1), time(0), tzinfo=start.tzinfo)
        after_afternoon += _overlap_seconds(start, end, afternoon, midnight)
        if _is_night(start, end):
            night.append({"date": s.session_date.isoformat(), "start": _clock(start), "end": _clock(end),
                          "seconds": s.duration_seconds})
    work_with_time = [d for d in active_days if calendar.is_workday(d)]
    schedule = None
    if work_with_time:
        schedule = {
            "usual_start": round(statistics.median(_hours_since(d, first_start[d]) for d in work_with_time), 1),
            "usual_end": round(statistics.median(_hours_since(d, last_end[d]) for d in work_with_time), 1),
        }

    # En qué se fue el tiempo
    by_project = Counter()
    by_task = Counter()
    task_sessions = Counter()
    task_days: Dict[int, set] = defaultdict(set)
    by_tag = Counter()
    untagged = 0
    for s in sessions:
        by_project[s.project_id] += s.duration_seconds
        if s.task_id is not None:
            by_task[s.task_id] += s.duration_seconds
            task_sessions[s.task_id] += 1
            task_days[s.task_id].add(s.session_date)
        task_tags = tags_by_task.get(s.task_id, []) if s.task_id is not None else []
        if not task_tags:
            untagged += s.duration_seconds
        for tag in task_tags:
            by_tag[tag.id] += s.duration_seconds
    tag_info = {tag.id: tag for tags in tags_by_task.values() for tag in tags}

    def pct(seconds: int) -> Optional[int]:
        return round(seconds * 100 / total) if total else None

    # Grupos (1.34): un grupo es un proyecto con proyectos dentro. Cada fila dice
    # a qué grupo suma (el propio, si es el grupo) y by_group da los subtotales
    group_ids = {p.parent_id for p in projects.values() if p.parent_id in projects}

    def group_of(project: Optional[Project]) -> Optional[Project]:
        if project is None:
            return None
        if project.id in group_ids:
            return project
        return projects.get(project.parent_id) if project.parent_id in group_ids else None

    projects_out = []
    groups: Dict[int, dict] = {}
    for project_id, seconds in by_project.most_common():
        project = projects.get(project_id)
        group = group_of(project)
        projects_out.append({
            "project_id": project_id,
            "name": project.name if project else "Sin proyecto",
            "color": project.color if project else None,
            "seconds": seconds,
            "pct": pct(seconds),
            "group": group.name if group else None,
            "is_group": group is not None and group is project,
        })
        if group is not None:
            entry = groups.setdefault(group.id, {"group_id": group.id, "name": group.name, "color": group.color,
                                                 "seconds": 0, "own_seconds": 0, "projects": []})
            entry["seconds"] += seconds
            if group is project:
                entry["own_seconds"] = seconds
            else:
                entry["projects"].append(project.name)
    groups_out = sorted(groups.values(), key=lambda g: -g["seconds"])
    for entry in groups_out:
        entry["pct"] = pct(entry["seconds"])
    tasks_out = []
    for task_id, seconds in by_task.most_common(TOP_TASKS):
        task = tasks.get(task_id)
        project = projects.get(task.project_id) if task else None
        tasks_out.append({
            "task_id": task_id,
            "title": task.title if task else "Tarea borrada",
            "project": project.name if project else None,
            "color": project.color if project else None,
            "seconds": seconds,
            "sessions": task_sessions[task_id],   # "Asesor: 3 sesiones en 3 días"
            "days": len(task_days[task_id]),
        })
    tags_out = [
        {"tag_id": tag_id, "name": tag_info[tag_id].name, "color": tag_info[tag_id].color, "seconds": seconds}
        for tag_id, seconds in by_tag.most_common()
    ]

    # El proyecto principal por etiqueta ("Tesis por actividad"): una sesión
    # cuenta en cada etiqueta de su tarea, así que no se suman entre sí
    top_project_tags = None
    if by_project:
        top_id = by_project.most_common(1)[0][0]
        top_tags = Counter()
        top_untagged = 0
        for s in sessions:
            if s.project_id != top_id:
                continue
            task_tags = tags_by_task.get(s.task_id, []) if s.task_id is not None else []
            if not task_tags:
                top_untagged += s.duration_seconds
            for tag in task_tags:
                top_tags[tag.id] += s.duration_seconds
        top = projects.get(top_id)
        top_project_tags = {
            "project": top.name if top else "Sin proyecto",
            "seconds": by_project[top_id],
            "tags": [{"name": tag_info[tag_id].name, "color": tag_info[tag_id].color, "seconds": seconds}
                     for tag_id, seconds in top_tags.most_common()],
            "untagged_seconds": top_untagged,
        }

    # Para revisar: nada se excluye, se lista
    def describe(s: PomodoroSession, start: datetime, end: datetime) -> dict:
        task = tasks.get(s.task_id) if s.task_id is not None else None
        return {"session_id": s.id, "date": s.session_date.isoformat(), "start": _clock(start), "end": _clock(end),
                "seconds": s.duration_seconds, "task": task.title if task else None}

    unconfirmed = [describe(s, a, b) for s, a, b in rows if s.needs_review]
    long_sessions = [describe(s, a, b) for s, a, b in rows if s.duration_seconds > LONG_SESSION_SECONDS]
    inconsistent = [describe(s, a, b) for s, a, b in rows
                    if s.duration_seconds > (s.ended_at - s.started_at).total_seconds() + 60]
    overlaps = []
    for (s1, a1, b1), (s2, a2, b2) in zip(rows, rows[1:]):
        if (b1 - a2).total_seconds() > 60:
            overlaps.append({"first": describe(s1, a1, b1), "second": describe(s2, a2, b2)})

    return {
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "through": last_day.isoformat(),
        "timezone": calendar.timezone,
        "country": calendar.country,
        "total_seconds": total,
        "unconfirmed_seconds": sum(item["seconds"] for item in unconfirmed),
        "session_count": len(sessions),
        "avg_session_seconds": round(total / len(sessions)) if sessions else None,
        "days": len(days),
        "workdays": len(workdays),
        "active_days": len(active_days),
        "active_workdays": len(work_with_time),
        "missing_workdays": [d.isoformat() for d in workdays if by_day[d] == 0 and d != today],
        "non_working_days": [{"date": d.isoformat(), "reason": why}
                             for d, why in sorted(calendar.off_days.items()) if date_from <= d <= last_day],
        "avg_seconds_per_active_day": round(statistics.mean(active_values)) if active_values else None,
        "median_seconds_per_active_day": round(statistics.median(active_values)) if active_values else None,
        "by_day": [{"date": d.isoformat(), "seconds": by_day[d], "workday": calendar.is_workday(d)} for d in days],
        "by_source": dict(by_source),
        "manual_pct": pct(by_source.get("manual", 0)),
        "pomodoros": len(pomodoros),
        "pomodoros_cut": len(cut),
        "night_sessions": night,
        "weekend_seconds": sum(seconds for d, seconds in by_day.items() if d.weekday() >= 5),
        "schedule": schedule,
        "seconds_after_16h": after_afternoon,
        "by_project": projects_out,
        "by_group": groups_out,
        "top_tasks": tasks_out,
        "by_tag": tags_out,
        "by_place": by_place,
        "untagged_seconds": untagged,
        "top_project_tags": top_project_tags,
        "to_review": {
            "unconfirmed": unconfirmed,
            "long_sessions": long_sessions,
            "overlaps": overlaps,
            "inconsistent": inconsistent,
        },
    }
