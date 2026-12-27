"""Habits marked by time (backend/habit_time.py): which time counts, when a day gets its
mark, and what never changes: days that are over and what the user marked by hand."""
from datetime import date, timedelta

import pytest
from sqlmodel import Session, select

from conftest import client_today, log_time, utc_now
from backend.database import engine
from backend.models import HabitAutoMark, HabitEntry, HabitTimeMinimum, HabitTimeSource

MIN = 60


class Rules:
    """An account with a habit "tesis", a group with two projects, and a tag."""

    def __init__(self, api, email="tiempo@test.com"):
        self.api = api.login(email)
        self.today = client_today()
        self.habit = self.new_habit("tesis")
        self.group = self.project("Maestría")
        self.thesis = self.project("Tesis", parent_id=self.group)
        self.class_ = self.project("Clases", parent_id=self.group)
        self.other = self.project("Otro")
        self.tag = api.call("POST", "/api/tags", {"name": "escribir"}, expect=201)[1]["id"]

    def new_habit(self, key):
        return self.api.call("POST", "/api/habits/definitions", {"key": key, "label": key.title()}, expect=201)[1]["id"]

    def project(self, name, **extra):
        return self.api.call("POST", "/api/projects", {"name": name, **extra}, expect=201)[1]["id"]

    def task(self, project_id, **extra):
        return self.api.call("POST", "/api/tasks", {"title": "x", "project_id": project_id, **extra}, expect=201)[1]["id"]

    def rule(self, minutes=60, projects=(), tags=(), habit=None, day=None):
        day = day or self.today
        return self.api.call("PUT", f"/api/habits/definitions/{habit or self.habit}/time-rule?today={day}",
                             {"minutes": minutes, "project_ids": list(projects), "tag_ids": list(tags)}, expect=200)[1]

    def old_rule(self, days, minutes=60, **kwargs):
        """A rule created `days` ago (the API only creates them today)."""
        self.rule(minutes, **kwargs)
        start = self.today - timedelta(days=days)
        with Session(engine) as db:
            for row in [*db.exec(select(HabitTimeMinimum)).all(), *db.exec(select(HabitTimeSource)).all()]:
                row.from_date = start
                db.add(row)
            db.commit()

    def log(self, project_id, minutes, day=None, task_id=None, **kwargs):
        return log_time(self.api, project_id, task_id, minutes * MIN, day=day or self.today, **kwargs)["id"]

    def fix(self, session_id, expect=200, **changes):
        self.api.call("PATCH", f"/api/pomodoro/{session_id}?today={self.today}", changes, expect=expect)

    def delete(self, session_id):
        self.api.call("DELETE", f"/api/pomodoro/{session_id}?today={self.today}", expect=204)

    def mark(self, done, day=None, key="tesis"):
        self.api.call("PATCH", f"/api/habits/day/{day or self.today}", {"habit_key": key, "done": done}, expect=200)

    def done(self, day=None, key="tesis"):
        entries = self.api.call("GET", f"/api/habits?today={self.today}", expect=200)[1]["entries"]
        data = next((e["habits_data"] for e in entries if e["date"] == str(day or self.today)), {})
        return bool(data.get(key))

    def progress(self, day=None, key="tesis"):
        day = day or self.today
        days = self.api.call("GET", f"/api/habits/time-progress?date_from={day}&date_to={day}", expect=200)[1]["days"]
        return next((d for d in days if d["habit_key"] == key), None)


@pytest.fixture
def r(api):
    return Rules(api)


def test_reaching_the_minimum_marks_the_day(r):
    rule = r.rule(60, projects=[r.thesis])
    assert rule == {"habit_id": r.habit, "habit_key": "tesis", "minutes": 60, "since": str(r.today),
                    "project_ids": [r.thesis], "tag_ids": []}
    r.log(r.thesis, 40)
    r.log(r.other, 90)
    assert not r.done()
    assert r.progress() == {"date": str(r.today), "habit_key": "tesis", "seconds": 2400, "minutes": 60, "state": None}
    r.log(r.thesis, 20)
    assert r.done()
    assert r.progress()["state"] == "auto"


def test_a_group_adds_its_projects_and_nothing_counts_twice(r):
    task = r.task(r.thesis, tag_ids=[r.tag])
    # The same session matches the group, the project and the tag
    r.rule(60, projects=[r.group, r.thesis], tags=[r.tag])
    r.log(r.thesis, 30, task_id=task)
    assert r.progress()["seconds"] == 30 * MIN
    r.log(r.class_, 20)
    r.log(r.group, 10)
    assert r.progress()["seconds"] == 60 * MIN and r.done()


def test_a_tag_counts_time_of_any_project(r):
    r.rule(30, tags=[r.tag])
    r.log(r.other, 30, task_id=r.task(r.other))
    assert not r.done()
    r.log(r.other, 30, task_id=r.task(r.other, tag_ids=[r.tag]))
    assert r.done()


def test_one_session_can_mark_two_habits(r):
    r.rule(30, projects=[r.thesis])
    r.rule(20, projects=[r.group], habit=r.new_habit("proyectos"))
    r.log(r.thesis, 30)
    assert r.done() and r.done(key="proyectos")


def test_only_confirmed_focus_time_counts(r):
    r.rule(30, projects=[r.thesis])
    r.log(r.thesis, 40, mode="short_break", source="timer")
    start = utc_now() - timedelta(hours=8)
    pending = r.api.call("POST", f"/api/pomodoro?today={r.today}", {
        "project_id": r.thesis, "session_date": str(r.today), "started_at": start.isoformat(),
        "ended_at": utc_now().isoformat(), "duration_seconds": 8 * 3600, "source": "timer", "needs_review": True,
    }, expect=201)[1]["id"]
    assert not r.done() and r.progress()["seconds"] == 0
    r.fix(pending, needs_review=False)
    assert r.done()


def test_creating_a_rule_marks_today_but_not_the_past(r):
    yesterday = r.today - timedelta(days=1)
    r.log(r.thesis, 60, day=yesterday)
    r.log(r.thesis, 60)
    r.rule(60, projects=[r.thesis])
    assert r.done() and not r.done(yesterday)
    # Neither does logging more time on a day before the rule
    r.log(r.thesis, 60, day=yesterday)
    assert not r.done(yesterday) and r.progress(yesterday) is None


def test_correcting_today_takes_the_automatic_mark_away(r):
    r.rule(60, projects=[r.thesis])
    session = r.log(r.thesis, 70)
    r.fix(session, duration_seconds=65 * MIN)
    assert r.done()
    r.fix(session, duration_seconds=40 * MIN)
    assert not r.done() and r.progress()["state"] is None
    # And getting there again marks it again: nobody unmarked it by hand
    r.log(r.thesis, 20)
    assert r.done()
    r.delete(session)
    assert not r.done()


def test_a_past_day_never_loses_its_mark(r):
    r.old_rule(5, projects=[r.thesis])
    past = r.today - timedelta(days=2)
    session = r.log(r.thesis, 60, day=past)
    assert r.done(past) and r.progress(past)["state"] == "auto"
    r.fix(session, duration_seconds=5 * MIN)
    assert r.done(past)
    r.delete(session)
    assert r.done(past) and r.progress(past)["state"] == "auto"


def test_moving_a_session_to_another_day_looks_at_both(r):
    r.old_rule(5, projects=[r.thesis])
    session = r.log(r.thesis, 60)
    assert r.done()
    past = r.today - timedelta(days=1)
    r.fix(session, session_date=str(past))
    assert not r.done() and r.done(past)


def test_unmarking_by_hand_wins_that_day(r):
    r.old_rule(5, projects=[r.thesis])
    r.log(r.thesis, 60)
    r.mark(False)
    r.log(r.thesis, 60)
    assert not r.done() and r.progress()["state"] == "off"
    # Marking it again by hand makes it manual
    r.mark(True)
    assert r.done() and r.progress()["state"] is None
    # Another day is not affected
    past = r.today - timedelta(days=1)
    r.log(r.thesis, 60, day=past)
    assert r.done(past)


def test_saving_the_whole_day_also_counts_as_by_hand(r):
    r.rule(60, projects=[r.thesis])
    r.log(r.thesis, 60)
    r.api.call("POST", "/api/habits", {"date": str(r.today), "habits": {"tesis": True, "gym": True}}, expect=200)
    assert r.progress()["state"] == "auto"       # it did not change
    r.api.call("POST", "/api/habits", {"date": str(r.today), "habits": {"gym": True}}, expect=200)
    r.log(r.thesis, 60)
    assert not r.done()


def test_a_manual_mark_is_never_taken_away(r):
    r.rule(60, projects=[r.thesis])
    r.mark(True)
    session = r.log(r.thesis, 60)
    assert r.progress()["state"] is None
    r.delete(session)
    assert r.done()


def test_changing_the_minimum_counts_from_today(r):
    r.old_rule(5, projects=[r.thesis])
    past = r.today - timedelta(days=2)
    r.log(r.thesis, 60, day=past)
    r.log(r.thesis, 60)
    r.rule(120, projects=[r.thesis])
    # Nothing already marked changes, today included, and the past keeps its minimum
    assert r.done(past) and r.done()
    assert r.progress(past)["minutes"] == 60 and r.progress()["minutes"] == 120
    other = r.today - timedelta(days=3)
    r.log(r.thesis, 60, day=other)
    assert r.done(other)
    # Going back the same day changes today's row, it does not pile up
    r.rule(90, projects=[r.thesis])
    with Session(engine) as db:
        assert [m.minutes for m in db.exec(select(HabitTimeMinimum).order_by(HabitTimeMinimum.from_date)).all()] == [60, 90]


def test_raising_the_minimum_does_not_undo_today_on_a_small_correction(r):
    r.rule(60, projects=[r.thesis])
    session = r.log(r.thesis, 70)
    r.rule(120, projects=[r.thesis])
    r.fix(session, duration_seconds=65 * MIN)
    assert r.done()
    r.fix(session, duration_seconds=50 * MIN)
    assert not r.done()


def test_lowering_the_minimum_marks_today(r):
    r.rule(60, projects=[r.thesis])
    r.log(r.thesis, 40)
    r.rule(30, projects=[r.thesis])
    assert r.done()


def test_a_new_source_does_not_reach_back(r):
    r.old_rule(5, projects=[r.thesis])
    r.rule(60, projects=[r.thesis, r.other])
    past = r.today - timedelta(days=1)
    r.log(r.other, 60, day=past)
    assert not r.done(past)
    r.log(r.other, 60)
    assert r.done()


def test_moving_a_task_or_a_project_can_complete_today(r):
    r.rule(60, projects=[r.group])
    task = r.task(r.other)
    r.log(r.other, 60, task_id=task)
    r.api.call("PATCH", f"/api/tasks/{task}?today={r.today}", {"project_id": r.thesis}, expect=200)
    assert r.done()
    # Moving it out leaves the mark: only correcting or deleting time takes it away
    r.api.call("PATCH", f"/api/tasks/{task}?today={r.today}", {"project_id": r.other}, expect=200)
    assert r.done()


def test_tagging_a_task_can_complete_today(r):
    r.rule(60, tags=[r.tag])
    task = r.task(r.other)
    r.log(r.other, 60, task_id=task)
    r.api.call("PATCH", f"/api/tasks/{task}?today={r.today}", {"tag_ids": [r.tag]}, expect=200)
    assert r.done()


def test_resending_a_session_does_not_double_it(r):
    r.rule(60, projects=[r.thesis])
    body = {"project_id": r.thesis, "session_date": str(r.today), "started_at": (utc_now() - timedelta(minutes=30)).isoformat(),
            "ended_at": utc_now().isoformat(), "duration_seconds": 1800, "source": "timer", "idempotency_key": "k1"}
    r.api.call("POST", "/api/pomodoro", body, expect=201)
    r.api.call("POST", "/api/pomodoro", body, expect=200)
    assert r.progress()["seconds"] == 1800 and not r.done()
    # A retry also applies the rules, in case the first try stopped after saving the time
    r.log(r.thesis, 30)
    with Session(engine) as db:      # as if that mark had been lost
        db.delete(db.exec(select(HabitAutoMark)).one())
        db.delete(db.exec(select(HabitEntry)).one())
        db.commit()
    r.api.call("POST", "/api/pomodoro", body, expect=200)
    assert r.done()


def test_a_hidden_habit_and_the_module_off_pause_the_rule(r):
    r.rule(30, projects=[r.thesis])
    r.api.call("PATCH", f"/api/habits/definitions/{r.habit}", {"is_active": False}, expect=200)
    r.log(r.thesis, 30)
    assert not r.done() and r.progress() is None
    r.api.call("PATCH", f"/api/habits/definitions/{r.habit}", {"is_active": True}, expect=200)
    r.api.call("PUT", "/api/auth/me/modules/habits", {"enabled": False}, expect=200)
    r.log(r.thesis, 30)
    assert not r.done()
    r.api.call("PUT", "/api/auth/me/modules/habits", {"enabled": True}, expect=200)
    r.log(r.thesis, 1)
    assert r.done()


def test_removing_the_rule_keeps_its_days(r):
    r.rule(30, projects=[r.thesis])
    session = r.log(r.thesis, 30)
    r.api.call("DELETE", f"/api/habits/definitions/{r.habit}/time-rule", expect=204)
    assert r.api.call("GET", "/api/habits/time-rules", expect=200)[1]["rules"] == []
    assert r.done()
    assert r.progress() == {"date": str(r.today), "habit_key": "tesis", "seconds": None, "minutes": None, "state": "auto"}
    r.delete(session)
    assert r.done()


def test_deleting_a_source_the_last_one_ends_the_rule(r):
    r.rule(30, projects=[r.thesis], tags=[r.tag])
    r.api.call("DELETE", f"/api/projects/{r.thesis}", expect=204)
    rule = r.api.call("GET", "/api/habits/time-rules", expect=200)[1]["rules"][0]
    assert rule["project_ids"] == [] and rule["tag_ids"] == [r.tag]
    r.api.call("DELETE", f"/api/tags/{r.tag}", expect=204)
    assert r.api.call("GET", "/api/habits/time-rules", expect=200)[1]["rules"] == []


def test_deleting_the_habit_leaves_nothing(r):
    r.rule(30, projects=[r.thesis])
    r.log(r.thesis, 30)
    r.api.call("DELETE", "/api/habits/delete-habit", {"habit_key": "tesis"}, expect=200)
    r.api.call("DELETE", f"/api/habits/definitions/{r.habit}", expect=204)
    with Session(engine) as db:
        for model in (HabitTimeSource, HabitTimeMinimum, HabitAutoMark):
            assert db.exec(select(model)).all() == []


def test_a_tab_without_today_uses_the_time_zone_of_the_account(r):
    """The old JS does not send ?today=: the day still comes from the account's zone."""
    from backend.models import User
    from backend.reports import local_today
    with Session(engine) as db:
        today = local_today(db, db.exec(select(User).where(User.email == "tiempo@test.com")).first())
    r.api.call("PUT", f"/api/habits/definitions/{r.habit}/time-rule",
               {"minutes": 30, "project_ids": [r.thesis]}, expect=200)
    session = r.log(r.thesis, 30, day=today)
    assert r.done(today)
    r.api.call("DELETE", f"/api/pomodoro/{session}", expect=204)
    assert not r.done(today)


def test_the_streak_counts_an_automatic_mark(r):
    r.old_rule(5, projects=[r.thesis])
    for days in (2, 1, 0):
        r.log(r.thesis, 60, day=r.today - timedelta(days=days))
    assert r.api.call("GET", f"/api/habits/streak?today={r.today}", expect=200)[1]["streak"] == 3
