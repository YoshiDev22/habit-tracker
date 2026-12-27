"""
Habits marked by time (1.35): a rule per habit says "when these projects, groups or
tags add up to N minutes in a day, mark it". The mark goes to habit_entries like any
other, so the streak does not know about rules.

What counts: focus sessions that are not waiting for confirmation (needs_review), on
their LOCAL session_date. A group adds its member projects. A session that matches
several sources of a habit counts once; one session can count for two habits.

The past is not touched. The rule works from the day it was created, each day keeps
the minimum it had (habit_time_minimums), and a day that is over never loses a mark:
time logged late can only add one. Today, correcting or deleting time takes the mark
away again, but only if the rule put it there. A day the user unmarked by hand is
left alone.

The time here comes only from pomodoro_sessions and nothing in this file writes one,
so a habit can never feed its own rule.
"""
from collections import defaultdict
from datetime import date as date_type
from typing import Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.dates import resolve_client_today
from backend.models import (
    Habit, HabitAutoMark, HabitEntry, HabitTimeMinimum, HabitTimeSource, PomodoroSession, Project, TaskTag, User,
)

AUTO = "auto"
OFF = "off"


def rule_today(session: Session, user: User, client_today: Optional[date_type]) -> date_type:
    """The user's today: the one the client sent, or the one of their time zone when a
    tab with the old JS does not send it (the server runs in UTC)."""
    if client_today is not None:
        return resolve_client_today(client_today)
    from backend.reports import local_today  # here: backend.reports imports the reports
    return local_today(session, user)


def _enabled(session: Session, user_id: int) -> bool:
    from backend.routers.auth import user_modules  # here: the routers import this file
    return user_modules(session, user_id)["habits"]["enabled"]


def _minimums(session: Session, user_id: int) -> Dict[int, List[HabitTimeMinimum]]:
    """habit_id -> its minimums, oldest first."""
    by_habit: Dict[int, List[HabitTimeMinimum]] = defaultdict(list)
    for row in session.exec(select(HabitTimeMinimum).where(HabitTimeMinimum.user_id == user_id)
                            .order_by(HabitTimeMinimum.from_date)).all():
        by_habit[row.habit_id].append(row)
    return by_habit


def _minutes_on(minimums: Iterable[HabitTimeMinimum], day: date_type) -> Optional[int]:
    minutes = None
    for row in minimums:
        if row.from_date <= day:
            minutes = row.minutes
    return minutes


def _seconds(session: Session, user_id: int, start: date_type, end: date_type) -> Dict[Tuple[int, date_type], int]:
    """(habit_id, day) -> seconds of its sources between two dates, both included."""
    sources = session.exec(select(HabitTimeSource).where(HabitTimeSource.user_id == user_id)).all()
    if not sources:
        return {}
    members: Dict[int, Set[int]] = defaultdict(set)
    for project_id, parent_id in session.exec(select(Project.id, Project.parent_id).where(
            Project.user_id == user_id, Project.parent_id.is_not(None))).all():
        members[parent_id].add(project_id)
    tasks_by_tag: Dict[int, Set[int]] = defaultdict(set)
    tag_ids = {s.tag_id for s in sources if s.tag_id is not None}
    if tag_ids:
        for tag_id, task_id in session.exec(select(TaskTag.tag_id, TaskTag.task_id).where(
                TaskTag.user_id == user_id, TaskTag.tag_id.in_(tag_ids))).all():
            tasks_by_tag[tag_id].add(task_id)

    totals: Dict[Tuple[int, date_type], int] = defaultdict(int)
    for worked in session.exec(select(PomodoroSession).where(
            PomodoroSession.user_id == user_id, PomodoroSession.mode == "focus",
            PomodoroSession.needs_review == False,  # noqa: E712
            PomodoroSession.session_date >= start, PomodoroSession.session_date <= end)).all():
        habit_ids = set()    # a set: two sources of a habit do not count the session twice
        for source in sources:
            if worked.session_date < source.from_date:
                continue
            if source.project_id is not None:
                matches = (worked.project_id == source.project_id
                           or worked.project_id in members.get(source.project_id, ()))
            else:
                matches = worked.task_id is not None and worked.task_id in tasks_by_tag.get(source.tag_id, ())
            if matches:
                habit_ids.add(source.habit_id)
        for habit_id in habit_ids:
            totals[(habit_id, worked.session_date)] += worked.duration_seconds
    return totals


def _apply(session: Session, user: User, days: Set[date_type], today: date_type, can_unmark: bool) -> None:
    minimums = _minimums(session, user.id)
    if not minimums or not _enabled(session, user.id):
        return
    habits = [h for h in session.exec(select(Habit).where(Habit.user_id == user.id, Habit.is_active == True)).all()  # noqa: E712
              if h.id in minimums]
    totals = _seconds(session, user.id, min(days), max(days))
    entries = {e.entry_date: e for e in session.exec(select(HabitEntry).where(
        HabitEntry.user_id == user.id, HabitEntry.entry_date.in_(days))).all()}
    marks = {(m.habit_key, m.entry_date): m for m in session.exec(select(HabitAutoMark).where(
        HabitAutoMark.user_id == user.id, HabitAutoMark.entry_date.in_(days))).all()}

    for day in sorted(days):
        entry = entries.get(day)
        before = dict(entry.habits_data or {}) if entry else {}
        data = dict(before)
        for habit in habits:
            minutes = _minutes_on(minimums[habit.id], day)
            if minutes is None:
                continue
            seconds = totals.get((habit.id, day), 0)
            mark = marks.get((habit.key, day))
            if data.get(habit.key):
                # Against the minimum it was marked with: raising it later the same day
                # does not take away what the day already earned
                if (can_unmark and day == today and mark and mark.state == AUTO
                        and seconds < (mark.minutes or minutes) * 60):
                    data.pop(habit.key)
                    session.delete(mark)
            elif seconds >= minutes * 60 and not (mark and mark.state == OFF):
                data[habit.key] = True
                if mark:
                    mark.minutes = minutes
                    session.add(mark)
                else:
                    session.add(HabitAutoMark(user_id=user.id, habit_key=habit.key, entry_date=day,
                                              state=AUTO, minutes=minutes))
        if data == before:
            continue
        if entry:
            entry.habits_data = data    # the whole dict: SQLAlchemy does not see it mutate
        else:
            entry = HabitEntry(user_id=user.id, entry_date=day, habits_data=data)
        session.add(entry)
    session.commit()


def sync_rules(session: Session, user: User, days: Iterable[date_type], today: date_type,
               can_unmark: bool = False) -> None:
    """
    Applies the rules to those days, and commits. Call it after committing the change
    that moved the time: the time is saved even if this fails. `can_unmark` is for
    correcting or deleting a session, the only thing that takes an automatic mark
    away, and only today.
    """
    days = set(days)
    if not days:
        return
    try:
        _apply(session, user, days, today, can_unmark)
    except IntegrityError:
        # Two requests wrote the same day at once: the second one reads it again
        session.rollback()
        _apply(session, user, days, today, can_unmark)


def record_manual(session: Session, user_id: int, habit_key: str, day: date_type, done: bool, was_done: bool) -> None:
    """A mark made by hand wins over the rule for that day. Does not commit."""
    if done == was_done:
        return
    mark = session.exec(select(HabitAutoMark).where(
        HabitAutoMark.user_id == user_id, HabitAutoMark.habit_key == habit_key,
        HabitAutoMark.entry_date == day)).first()
    if done:
        if mark:
            session.delete(mark)
        return
    if not mark:
        has_rule = session.exec(select(HabitTimeMinimum.id).join(Habit, Habit.id == HabitTimeMinimum.habit_id).where(
            HabitTimeMinimum.user_id == user_id, Habit.key == habit_key)).first()
        if not has_rule:
            return
        mark = HabitAutoMark(user_id=user_id, habit_key=habit_key, entry_date=day, state=OFF)
    mark.state = OFF
    mark.minutes = None
    session.add(mark)


def set_rule(session: Session, user_id: int, habit_id: int, minutes: int, project_ids: Set[int], tag_ids: Set[int],
             today: date_type) -> None:
    """Creates or changes the rule of a habit from today on. Does not commit."""
    minimums = _minimums(session, user_id).get(habit_id, [])
    if _minutes_on(minimums, today) != minutes:
        current = next((m for m in minimums if m.from_date == today), None)
        if current:
            current.minutes = minutes
        else:
            current = HabitTimeMinimum(user_id=user_id, habit_id=habit_id, from_date=today, minutes=minutes)
        session.add(current)

    wanted = {("project", i) for i in project_ids} | {("tag", i) for i in tag_ids}
    for source in session.exec(select(HabitTimeSource).where(
            HabitTimeSource.user_id == user_id, HabitTimeSource.habit_id == habit_id)).all():
        key = ("project", source.project_id) if source.project_id is not None else ("tag", source.tag_id)
        if key in wanted:
            wanted.discard(key)
        else:
            session.delete(source)
    for kind, source_id in sorted(wanted):
        session.add(HabitTimeSource(user_id=user_id, habit_id=habit_id, from_date=today, **{f"{kind}_id": source_id}))


def remove_rule(session: Session, user_id: int, habit_id: int) -> None:
    """Removes the rule and leaves the days it marked. Does not commit."""
    for model in (HabitTimeSource, HabitTimeMinimum):
        for row in session.exec(select(model).where(model.user_id == user_id, model.habit_id == habit_id)).all():
            session.delete(row)


def forget_source(session: Session, user_id: int, *, project_id: Optional[int] = None,
                  tag_id: Optional[int] = None) -> None:
    """A project or a tag is being deleted: its rules lose that source, and a rule
    with no source left ends. Does not commit."""
    column = HabitTimeSource.project_id == project_id if project_id is not None else HabitTimeSource.tag_id == tag_id
    gone = session.exec(select(HabitTimeSource).where(HabitTimeSource.user_id == user_id, column)).all()
    for source in gone:
        left = [s for s in session.exec(select(HabitTimeSource).where(
            HabitTimeSource.user_id == user_id, HabitTimeSource.habit_id == source.habit_id)).all() if s.id != source.id]
        if left:
            session.delete(source)
        else:
            remove_rule(session, user_id, source.habit_id)


def forget_marks(session: Session, user_id: int, habit_key: str) -> None:
    """The habit is being deleted, with its history. Does not commit."""
    for mark in session.exec(select(HabitAutoMark).where(
            HabitAutoMark.user_id == user_id, HabitAutoMark.habit_key == habit_key)).all():
        session.delete(mark)


def rules(session: Session, user_id: int, today: date_type) -> List[dict]:
    """The rules as they are today, in the order of the habits."""
    minimums = _minimums(session, user_id)
    sources = session.exec(select(HabitTimeSource).where(HabitTimeSource.user_id == user_id)
                           .order_by(HabitTimeSource.id)).all()
    result = []
    for habit in session.exec(select(Habit).where(Habit.user_id == user_id).order_by(Habit.order, Habit.id)).all():
        if habit.id not in minimums:
            continue
        rows = minimums[habit.id]
        own = [s for s in sources if s.habit_id == habit.id]
        result.append({
            "habit_id": habit.id,
            "habit_key": habit.key,
            # rows[-1] when the clock went back a day after creating it (a trip west)
            "minutes": _minutes_on(rows, today) or rows[-1].minutes,
            "since": rows[0].from_date,
            "project_ids": [s.project_id for s in own if s.project_id is not None],
            "tag_ids": [s.tag_id for s in own if s.tag_id is not None],
        })
    return result


def progress(session: Session, user_id: int, start: date_type, end: date_type) -> List[dict]:
    """Per day and habit: the seconds so far, the minimum of THAT day, and its state
    (HabitAutoMark: "auto", "off" or None). A day the rule marked stays in the list
    after the rule is gone."""
    minimums = _minimums(session, user_id)
    habits = session.exec(select(Habit).where(Habit.user_id == user_id).order_by(Habit.order, Habit.id)).all()
    states = {(m.habit_key, m.entry_date): m.state for m in session.exec(select(HabitAutoMark).where(
        HabitAutoMark.user_id == user_id,
        HabitAutoMark.entry_date >= start, HabitAutoMark.entry_date <= end)).all()}
    totals = _seconds(session, user_id, start, end) if minimums else {}
    result = []
    for ordinal in range(start.toordinal(), end.toordinal() + 1):
        day = date_type.fromordinal(ordinal)
        for habit in habits:
            minutes = _minutes_on(minimums.get(habit.id, ()), day) if habit.is_active else None
            state = states.get((habit.key, day))
            if minutes is None and state != AUTO:
                continue
            result.append({
                "date": day, "habit_key": habit.key, "minutes": minutes, "state": state,
                "seconds": totals.get((habit.id, day), 0) if minutes is not None else None,
            })
    return result
