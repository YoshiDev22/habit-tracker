"""Where the work was done (BACKLOG 33): Organizar, the card, the timer bar, by hand and in Reportes."""
import asyncio
import datetime as dt
import json

import api
from api import call
from cdp import Browser
from ui_board import seed, CLOSE_WELCOME, BASE

LOCAL_OFFSET_H = round(dt.datetime.now().astimezone().utcoffset().total_seconds() / 3600)
BAR = """({shown: !document.getElementById('pomodoroBarPlaceBtn').hidden, text: document.getElementById('pomodoroBarPlaceBtn').textContent,
    label: document.getElementById('pomodoroBarLabel').textContent})"""
CARD = """({value: document.getElementById('cardPlace').value,
    text: document.getElementById('cardPlace').selectedOptions[0].textContent})"""
CHANGE = "(() => {{ const s = {select}; s.value = '{value}'; s.dispatchEvent(new Event('change', {{bubbles: true}})); }})()"


async def main():
    token, _ = seed()
    _, tl = call("GET", "/api/tasks", expect=200)
    kanban = next(t for t in tl["tasks"] if t["title"].startswith("Revisión de idea"))
    today = dt.date.today()
    b = Browser()
    await b.start()
    results = []

    def check(cond, label):
        results.append(("OK  " if cond else "FAIL") + " " + label)

    async def sessions_until(ok):
        body = await api.wait_api(f"/api/pomodoro?task_id={kanban['id']}", lambda d: ok(d["sessions"]))
        return body["sessions"]

    async def open_card():
        await b.js(f"openCardModal({kanban['id']})")
        await b.wait_for("!document.getElementById('cardModal').classList.contains('hidden')")

    try:
        await b.viewport(390, 844, mobile=True)
        await b.goto(BASE + "/api/health")   # same origin, without starting the app
        await b.js(f"localStorage.setItem('access_token', {json.dumps(token)}); localStorage.setItem('last_view', 'projects');")
        await b.goto(BASE + "/", wait=2.5)
        await b.js(CLOSE_WELCOME)

        # Nobody uses places yet: the bar looks as always
        await b.js(f"startStopwatchForTask({kanban['project_id']}, {kanban['id']}, 'Kanban')")
        await asyncio.sleep(0.8)
        st = await b.js(BAR)
        check(not st["shown"], f"without places, the bar doesn't mention them ({st})")

        # Organizar › Lugares
        await b.js("openBoardConfig()")
        await b.wait_for("document.querySelectorAll('#configPlaces .config-row').length === 5")
        names = await b.js("[...document.querySelectorAll('#configPlaces .config-name')].map(i => i.value)")
        check(names == ["Escuela", "Oficina", "Casa", "Lugar público", "Otro"], f"the starting five ({names})")
        await b.js("document.querySelector('#configPlaceForm input[type=text]').value = 'Biblioteca';"
                   "document.getElementById('configPlaceForm').requestSubmit()")
        await b.wait_for("document.querySelectorAll('#configPlaces .config-row').length === 6")
        await b.js("[...document.querySelectorAll('#configPlaces .config-row')].pop().querySelector('[data-delta=\"-1\"]').click()")
        await b.wait_for("[...document.querySelectorAll('#configPlaces .config-name')][4].value === 'Biblioteca'")
        await b.js("[...document.querySelectorAll('#configPlaces .config-row')].pop().querySelector('.config-delete-place').click()")
        await b.wait_for("document.querySelectorAll('#configPlaces .config-row').length === 5")
        _, listed = call("GET", "/api/places", expect=200)
        place = {p["name"]: p["id"] for p in listed["places"]}
        check(list(place) == ["Escuela", "Oficina", "Casa", "Lugar público", "Biblioteca"],
              f"add, arrange and delete ({list(place)})")
        await b.js(CHANGE.format(select="document.querySelector('#configBoardPlaces select')", value=place["Escuela"]))
        boards = await api.wait_api("/api/boards", lambda d: d["boards"][0]["place_id"] == place["Escuela"])
        check(boards["boards"][0]["place_id"] == place["Escuela"], "the board's place is saved")
        await b.js("document.getElementById('configPlaces').scrollIntoView({block: 'center'})")
        await asyncio.sleep(0.4)
        wide = await b.js("document.querySelector('.config-modal').scrollWidth - document.querySelector('.config-modal').clientWidth")
        check(wide <= 0, f"Organizar has no sideways scroll on a phone ({wide}px)")
        await b.shot("places_config_phone", full=False)
        await b.js("document.getElementById('closeBoardConfigBtn').click()")

        # The running stopwatch takes it right away, and a tap changes only this record
        ok = await b.wait_for(f"{BAR}.text === '📍 Escuela' && {BAR}.shown")
        st = await b.js(BAR)
        check(ok and "Kanban" in st["label"], f"the bar shows the board's place ({st})")
        await b.js("document.getElementById('pomodoroBarPlaceBtn').click()")
        await asyncio.sleep(0.4)
        st = await b.js("""({options: [...document.querySelectorAll('.timer-place-option')].map(e => e.textContent),
            on: document.querySelector('.timer-place-option[aria-pressed=true]').textContent, view: currentViewId})""")
        check(st == {"options": [*place, "Sin lugar"], "on": "Escuela", "view": "projects"}, f"the choices ({st})")
        await b.shot("places_timer_phone", full=False)
        await b.js("[...document.querySelectorAll('.timer-place-option')].find(e => e.textContent === 'Casa').click()")
        check((await b.js(BAR))["text"] == "📍 Casa", "chosen in the bar")
        await b.shot("places_bar_phone", full=False)
        bar = await b.js("document.getElementById('pomodoroBar').getBoundingClientRect().height")
        check(bar <= 76, f"the bar still fits in the room the page leaves it ({bar}px)")
        await b.goto(BASE + "/", wait=2.0)
        await b.js(CLOSE_WELCOME)
        check((await b.js(BAR))["text"] == "📍 Casa", "a reload keeps it")
        await b.js("pomoState.startedEpochMs -= 90 * 60 * 1000; savePomoState(); stopTimer({ skipConfirm: true })")
        saved = await sessions_until(lambda s: any(x["place_id"] for x in s))
        check(saved[0]["place_id"] == place["Casa"] and saved[0]["source"] == "stopwatch", "the record was saved in Casa")

        # The card: the task's own place, over its board's
        await b.wait_for(f"boardState.tasks.some(t => t.id === {kanban['id']})")
        await open_card()
        st = await b.js(CARD)
        check(st == {"value": "", "text": "Escuela (el del tablero)"}, f"the card says where it comes from ({st})")
        await b.wait_for("[...document.querySelectorAll('#cardHistory .session-detail')].some(e => e.textContent.includes('📍 Casa'))")
        details = await b.js("[...document.querySelectorAll('#cardHistory .session-detail')].map(e => e.textContent)")
        check(details[0].endswith("· 📍 Casa"), f"the history says the place ({details[:2]})")
        await b.js(CHANGE.format(select="document.getElementById('cardPlace')", value=place["Biblioteca"]))
        tasks = await api.wait_api("/api/tasks", lambda d: any(t["place_id"] for t in d["tasks"]))
        check(next(t for t in tasks["tasks"] if t["id"] == kanban["id"])["place_id"] == place["Biblioteca"], "saved in the task")
        await b.shot("places_card_phone", full=False)

        # By hand: it starts with the task's place, and can be another one
        await b.js("document.querySelector('[data-timer=manual]').click()")
        await b.wait_for(f"document.getElementById('logTimePlace').value === '{place['Biblioteca']}'")
        check(await b.js("document.getElementById('logTimePlace').selectedOptions[0].textContent") == "Biblioteca",
              "by hand it starts with the task's place")
        yesterday = today - dt.timedelta(days=1)
        await b.js(CHANGE.format(select="document.getElementById('logTimePlace')", value=place["Oficina"]))
        await b.js(f"document.getElementById('logTimeDate').value = '{yesterday}'; document.getElementById('logTimeStart').value = '20:00';"
                   "document.getElementById('logTimeEnd').value = '21:00'; document.getElementById('logTimeForm').requestSubmit()")
        saved = await sessions_until(lambda s: any(x["place_id"] == place["Oficina"] for x in s))
        manual = next(s for s in saved if s["source"] == "manual" and s["place_id"])
        check(manual["place_id"] == place["Oficina"], "and is saved with the chosen one")

        # Correcting one keeps its own place, not the task's
        await b.wait_for("document.getElementById('logTimeModal').classList.contains('hidden')")
        await b.wait_for(f"!!document.querySelector('#cardHistory [data-session-id=\"{manual['id']}\"]')")
        await b.js(f"document.querySelector('#cardHistory [data-session-id=\"{manual['id']}\"] .session-edit').click()")
        await b.wait_for("!document.getElementById('logTimeSubmitBtn').disabled && !document.getElementById('logTimeModal').classList.contains('hidden')")
        check(await b.js("document.getElementById('logTimePlace').value") == str(place["Oficina"]), "correcting it shows its own")
        await b.js("document.getElementById('logTimeNote').value = 'corregido'; document.getElementById('logTimeForm').requestSubmit()")
        saved = await sessions_until(lambda s: any(x["note"] == "corregido" for x in s))
        check(next(s for s in saved if s["id"] == manual["id"])["place_id"] == place["Oficina"], "and keeps it")
        await b.wait_for("document.getElementById('logTimeModal').classList.contains('hidden')")
        await b.js("document.getElementById('closeCardModalBtn').click()")

        # A place with records can't be deleted, and Organizar says why
        await b.js("openBoardConfig()")
        await b.wait_for("document.querySelectorAll('#configPlaces .config-row').length === 5")
        await b.js("[...document.querySelectorAll('#configPlaces .config-row')].find(r => r.querySelector('.config-name').value === 'Casa')"
                   ".querySelector('.config-delete-place').click()")
        await b.wait_for("!document.getElementById('boardConfigError').classList.contains('hidden')")
        check("1 registro" in await b.js("document.getElementById('boardConfigError').textContent"), "Casa has records and stays")
        await b.js("document.getElementById('closeBoardConfigBtn').click()")

        # Reportes: a week in the past with day, night and a day off, so nothing depends on the hour
        monday = today - dt.timedelta(days=today.weekday() + 21)

        def log(day, hour, minutes, place_name):
            start = dt.datetime.combine(day, dt.time(0)) + dt.timedelta(hours=hour - LOCAL_OFFSET_H)
            call("POST", "/api/pomodoro", {
                "task_id": kanban["id"], "session_date": day.isoformat(), "started_at": start.isoformat(),
                "ended_at": (start + dt.timedelta(minutes=minutes)).isoformat(), "duration_seconds": minutes * 60,
                "source": "manual", "place_id": place.get(place_name)}, expect=201)

        call("PUT", "/api/days/settings", {"timezone": await b.js("Intl.DateTimeFormat().resolvedOptions().timeZone")}, expect=200)
        log(monday, 9, 180, "Escuela")
        log(monday + dt.timedelta(days=1), 20, 60, "Casa")
        log(monday + dt.timedelta(days=5), 10, 60, "Casa")
        await b.js("goToView('reports', {animate: false})")
        await b.js(f"setRange('custom', dateFromKey('{monday}'), dateFromKey('{monday + dt.timedelta(days=6)}'))")
        await b.wait_for("[...document.querySelectorAll('#reportsBody .report-card-title')].some(t => t.textContent === 'Por lugar')")
        rows = """[...[...document.querySelectorAll('%s .report-card')].find(c => c.querySelector('.report-card-title').textContent === '%s')
            .querySelectorAll('.report-bar-row')].map(r => r.querySelector('.report-bar-name').textContent + ' | ' + r.querySelector('.report-bar-value').textContent)"""
        got = await b.js(rows % ("#reportsBody", "Por lugar"))
        check(got[:2] == ["Escuela | 3h 0m · 60%", "Casa | 2h 0m · 40%"], f"time per place ({got})")
        detail = await b.js("document.querySelector('.report-bar-detail').textContent")
        check(detail == "1h 0m de noche · 1h 0m en días no hábiles", f"what was taken home ({detail})")
        await b.js("[...document.querySelectorAll('#reportsBody .report-card-title')].find(t => t.textContent === 'Por lugar').scrollIntoView({block: 'center'})")
        await asyncio.sleep(0.4)
        await b.shot("places_report_phone", full=False)
        header = await b.js("CSV_HEADER[CSV_HEADER.length - 1]")
        check(header == "Lugar", "the CSV has the place at the end")

        # And in a saved report, on a computer
        await b.viewport(1280, 900)
        _, report = call("POST", "/api/reports", {"kind": "week", "period_start": monday.isoformat(), "today": today.isoformat()}, expect=200)
        await b.js(f"openSavedModal(); openSavedReportById({report['id']})")
        await b.wait_for("[...document.querySelectorAll('.report-card-title')].some(t => t.textContent === '¿Dónde trabajaste?')")
        text = await b.js("[...document.querySelectorAll('.report-card')].find(c => c.querySelector('.report-card-title').textContent === '¿Dónde trabajaste?').textContent")
        check("Trabajaste 3.0 h en Escuela (60 %) y 2.0 h en Casa (40 %)." in text, f"the saved report tells it ({text[:120]})")
        await b.js("[...document.querySelectorAll('.report-card-title')].find(t => t.textContent === '¿Dónde trabajaste?').scrollIntoView({block: 'center'})")
        await asyncio.sleep(0.4)
        await b.shot("places_saved_desktop", full=False)
    finally:
        await b.close()

    print("\n".join(results))
    errors = [c for c in b.console if c.startswith(("[error]", "[exception]")) and "409" not in c]
    print("console errors:", errors or "none")
    if any(r.startswith("FAIL") for r in results) or errors:
        raise AssertionError("\n".join(r for r in results if not r.startswith("OK")) + f"\nconsole errors: {errors}")


def test_places():
    asyncio.run(main())
