"""Where the time was worked (BACKLOG 33): board, task and record, and the time per place."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from backend.metrics import _day_parts
from backend.report_ai import ai_payload
from backend.report_text import build_text
from test_metrics import MON, SAT, SUN, TUE, post

TODAY = date.today().isoformat()


def setup(api, email):
    api.login(email)
    _, project = api.call("POST", "/api/projects", {"name": "Tesis"}, expect=201)
    _, task = api.call("POST", "/api/tasks", {"project_id": project["id"], "title": "Capítulo 2"}, expect=201)
    _, listed = api.call("GET", "/api/places", expect=200)
    return project, task, {p["name"]: p["id"] for p in listed["places"]}


def set_board(api, board_id, place_id):
    return api.call("PATCH", f"/api/boards/{board_id}", {"place_id": place_id}, expect=200)[1]


def test_the_starting_five_and_how_they_change(api):
    _, _, places = setup(api, "lugares@test.com")
    assert list(places) == ["Escuela", "Oficina", "Casa", "Lugar público", "Otro"]
    assert api.call("POST", "/api/places", {"name": " Casa "})[0] == 409
    _, new = api.call("POST", "/api/places", {"name": " Biblioteca ", "color": "#112233"}, expect=201)
    assert new["name"] == "Biblioteca" and new["session_count"] == 0
    api.call("PATCH", f"/api/places/{new['id']}", {"name": "Biblio", "order": -1}, expect=200)
    assert api.call("PATCH", f"/api/places/{new['id']}", {"name": "Casa"})[0] == 409
    _, listed = api.call("GET", "/api/places", expect=200)
    assert [p["name"] for p in listed["places"]][:2] == ["Biblio", "Escuela"]
    # Deleting all but one: the last stays, or the starting five would come back
    for p in listed["places"][1:]:
        api.call("DELETE", f"/api/places/{p['id']}", expect=204)
    assert api.call("DELETE", f"/api/places/{new['id']}")[0] == 409


def test_the_most_specific_place_wins_and_the_history_keeps_it(api):
    project, task, places = setup(api, "niveles@test.com")
    assert post(api, project, task, MON, 9, 30)["place_id"] is None, "nobody said a place"

    board = set_board(api, task["board_id"], places["Escuela"])
    assert board["place_id"] == places["Escuela"]
    at_school = post(api, project, task, MON, 10, 30)
    assert at_school["place_id"] == places["Escuela"]

    _, changed = api.call("PATCH", f"/api/tasks/{task['id']}", {"place_id": places["Casa"]}, expect=200)
    assert changed["place_id"] == places["Casa"]
    at_home = post(api, project, task, MON, 11, 30)
    assert at_home["place_id"] == places["Casa"]
    # Without a task there is nowhere to take it from
    assert post(api, project, None, MON, 12, 30)["place_id"] is None

    # The record's own place, and the one that is explicitly none
    body = {"task_id": task["id"], "session_date": TUE.isoformat(), "started_at": f"{TUE}T15:00:00",
            "ended_at": f"{TUE}T16:00:00", "duration_seconds": 3600, "source": "manual"}
    _, own = api.call("POST", "/api/pomodoro", {**body, "place_id": places["Oficina"]}, expect=201)
    _, none = api.call("POST", "/api/pomodoro", {**body, "place_id": None}, expect=201)
    assert (own["place_id"], none["place_id"]) == (places["Oficina"], None)
    _, fixed = api.call("PATCH", f"/api/pomodoro/{none['id']}", {"place_id": places["Otro"]}, expect=200)
    assert fixed["place_id"] == places["Otro"]
    _, fixed = api.call("PATCH", f"/api/pomodoro/{none['id']}", {"note": "sin tocar el lugar"}, expect=200)
    assert fixed["place_id"] == places["Otro"]
    _, fixed = api.call("PATCH", f"/api/pomodoro/{none['id']}", {"place_id": None}, expect=200)
    assert fixed["place_id"] is None

    # Changing the board and the task afterwards rewrites nothing
    set_board(api, task["board_id"], None)
    api.call("PATCH", f"/api/tasks/{task['id']}", {"place_id": None}, expect=200)
    _, saved = api.call("GET", "/api/pomodoro", expect=200)
    by_id = {s["id"]: s["place_id"] for s in saved["sessions"]}
    assert by_id[at_school["id"]] == places["Escuela"] and by_id[at_home["id"]] == places["Casa"]
    # A rename doesn't clear the board's place, nor does it need sending it
    set_board(api, task["board_id"], places["Escuela"])
    _, renamed = api.call("PATCH", f"/api/boards/{task['board_id']}", {"name": "Tesis"}, expect=200)
    assert renamed["place_id"] == places["Escuela"]


def test_a_place_with_records_is_not_deleted(api):
    project, task, places = setup(api, "borrar-lugar@test.com")
    set_board(api, task["board_id"], places["Escuela"])
    api.call("PATCH", f"/api/tasks/{task['id']}", {"place_id": places["Casa"]}, expect=200)
    record = post(api, project, task, MON, 9, 30)
    status, body = api.call("DELETE", f"/api/places/{places['Casa']}")
    assert status == 409 and "1 registro" in body["detail"]
    api.call("DELETE", f"/api/pomodoro/{record['id']}", expect=204)
    # Without records it goes, and whatever had it by default is left without a place
    for name in ("Casa", "Escuela"):
        api.call("DELETE", f"/api/places/{places[name]}", expect=204)
    assert [t["place_id"] for t in api.call("GET", "/api/tasks", expect=200)[1]["tasks"]] == [None]
    assert api.call("GET", "/api/boards", expect=200)[1]["boards"][0]["place_id"] is None
    # A timer that was still running with it doesn't lose its time
    _, timed = api.call("POST", "/api/pomodoro", {
        "task_id": task["id"], "session_date": MON.isoformat(), "started_at": f"{MON}T15:00:00",
        "ended_at": f"{MON}T16:00:00", "duration_seconds": 3600, "source": "stopwatch",
        "place_id": places["Casa"]}, expect=201)
    assert timed["place_id"] is None


def test_time_per_place_in_metrics_and_reports(api):
    project, task, places = setup(api, "tiempo-lugar@test.com")
    url = f"/api/metrics?date_from={MON}&date_to={SUN}&today={TODAY}"
    post(api, project, task, MON, 8, 60)
    assert api.call("GET", url, expect=200)[1]["by_place"] == [], "nothing until a place is used"

    set_board(api, task["board_id"], places["Escuela"])
    post(api, project, task, MON, 10, 180)       # 10 to 13: 2 h in the morning, 1 h in the afternoon
    api.call("PATCH", f"/api/tasks/{task['id']}", {"place_id": places["Casa"]}, expect=200)
    post(api, project, task, MON, 18, 120)       # 18 to 20: 1 h in the afternoon, 1 h at night
    post(api, project, task, SAT, 23, 120)       # Saturday, 23 to 1: all at night, on a day off
    _, m = api.call("GET", url, expect=200)
    keys = ("name", "seconds", "morning_seconds", "afternoon_seconds", "night_seconds", "off_day_seconds", "pct")
    H = 3600
    assert [tuple(p[k] for k in keys) for p in m["by_place"]] == [
        ("Casa", 4 * H, 0, 1 * H, 3 * H, 2 * H, 50),
        ("Escuela", 3 * H, 2 * H, 1 * H, 0, 0, 38),
        ("Sin lugar", 1 * H, 1 * H, 0, 0, 0, 12),
    ]
    assert sum(p["seconds"] for p in m["by_place"]) == m["total_seconds"]

    _, report = api.call("POST", "/api/reports", {"kind": "week", "period_start": MON.isoformat(), "today": TODAY},
                         expect=200)
    assert report["text"]["places"] == (
        "Trabajaste 4.0 h en Casa (50 %) y 3.0 h en Escuela (38 %). De noche (después de las 19 h): 3.0 h en Casa. "
        "En días no hábiles: 2.0 h en Casa. Sin lugar anotado: 1.0 h.")
    # Where the person works is not sent to the AI
    assert "Casa" not in str(ai_payload("week", report["metrics"], report["text"]))
    # A report from before places still writes its text
    old = {k: v for k, v in report["metrics"].items() if k != "by_place"}
    assert build_text("week", old)["places"] == ""


def test_the_parts_of_the_day_add_up_exactly():
    zone = ZoneInfo("America/Mexico_City")
    start = datetime(2026, 9, 1, 11, 0, tzinfo=timezone.utc).astimezone(zone).replace(hour=11)
    # Paused: 100 minutes of work in 3 hours of clock, two of them after noon
    parts = _day_parts(start, start + timedelta(hours=3), 6001)
    assert sum(parts.values()) == 6001 and 1990 <= parts["morning"] <= 2010
    # Two in the morning is the night before, not the next morning
    assert _day_parts(start.replace(hour=2), start.replace(hour=4), 7200) == {"night": 7200}


def test_the_frontend_file_is_served(client):
    assert client.get("/places.js").status_code == 200
