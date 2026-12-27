"""Habits marked by time: the page of a rule in Configuración, the progress in the day's
popover and the message when today's mark changes. On a phone and on a desktop."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import api
from api import call, login
from cdp import Browser

BASE = api.BASE
TODAY = date.today()
results = []


def check(cond, label):
    results.append(("OK  " if cond else "FAIL") + " " + label)


def log_time(project_id, seconds):
    """A session of today that has just ended."""
    end = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    call("POST", "/api/pomodoro", {
        "project_id": project_id, "session_date": TODAY.isoformat(), "duration_seconds": seconds, "source": "manual",
        "started_at": (end - timedelta(seconds=seconds)).isoformat(), "ended_at": end.isoformat()}, expect=201)


def visible(selector):
    return f"!document.querySelector('{selector}').classList.contains('hidden')"


async def main():
    login("yoshi@test.com")
    token = api.TOKEN
    _, thesis_habit = call("POST", "/api/habits/definitions", {"key": "tesis", "label": "Tesis", "icon": "🎓"}, expect=201)
    call("POST", "/api/habits/definitions", {"key": "gym", "label": "Gym", "icon": "🏋"}, expect=201)
    _, group = call("POST", "/api/projects", {"name": "Maestría", "color": "#9b59b6"}, expect=201)
    _, thesis = call("POST", "/api/projects", {"name": "Escribir la tesis", "parent_id": group["id"]}, expect=201)
    _, other = call("POST", "/api/projects", {"name": "Otro"}, expect=201)
    _, tag = call("POST", "/api/tags", {"name": "lectura", "color": "#e67e22"}, expect=201)
    log_time(thesis["id"], 40 * 60)

    b = Browser()
    await b.start()
    cell = f"document.querySelector('.day-cell[data-date=\"{TODAY}\"]')"
    row = "document.querySelector('#habitsList .habit-row:has(.habit-btn[data-habit=tesis])')"
    option = "document.querySelector('.habit-option[data-habit-key=tesis]')"
    source = lambda kind, i: f"document.querySelector('#habitTimeForm input[data-kind={kind}][value=\"{i}\"]')"

    async def fits():
        return await b.js("document.documentElement.scrollWidth <= innerWidth + 1")

    async def popover_text():
        await b.js("hideHabitPopover()")
        await b.js(f"{cell}.click()")
        return await b.wait_for(f"{row} && {row}.querySelector('.habit-time-text').textContent")

    def rules():
        return call("GET", "/api/habits/time-rules", expect=200)[1]["rules"]

    try:
        await b.viewport(390, 844, mobile=True)
        await b.goto(BASE + "/api/health")   # same origin, without starting the app
        await b.js(f"localStorage.clear(); localStorage.setItem('access_token', {json.dumps(token)})")
        await b.goto(BASE + "/", wait=2.5)
        await b.js("document.getElementById('habitsSetupModal').classList.add('hidden')")

        # The rule, from the ⏱ of its habit
        await b.js("openSettings('habits')")
        await b.wait_for(f"{option} && {option}.querySelector('.habit-time-btn')")
        await asyncio.sleep(0.4)
        check(await b.js(f"{option}.querySelector('.habit-name').getBoundingClientRect().width > 90") and await fits(),
              "on a phone the row keeps room for the name")
        await b.shot("habit_time_list_phone", full=False)
        await b.js(f"{option}.querySelector('.habit-time-btn').click()")
        await b.wait_for("settingsPage === 'habit-time'")
        st = await b.js("""({title: setupTitle.textContent, habit: habitTimeHabit.textContent,
            footer: getComputedStyle(document.querySelector('#habitsSetupModal .setup-footer')).display,
            remove: habitTimeRemove.hidden, sources: habitTimeProjects.querySelectorAll('input').length})""")
        check(st["title"] == "Marcar por tiempo" and st["habit"] == "🎓 Tesis" and st["footer"] == "none" and st["remove"]
              and st["sources"] >= 3, f"its page: the habit, the projects and no Guardar Hábitos ({st})")

        # Missing data is said on the page
        await b.js("habitTimeForm.requestSubmit()")
        check(await b.js("habitTimeError.textContent") == "Los minutos van de 1 a 1440.", "it asks for the minutes")
        await b.js("habitTimeMinutes.value = '60'; habitTimeForm.requestSubmit()")
        check("al menos un proyecto" in await b.js("habitTimeError.textContent"), "and for a source")

        # A group brings its projects: they show checked and locked
        await b.js(f"{source('project', group['id'])}.click()")
        st = await b.js(f"(i => ({{checked: i.checked, disabled: i.disabled}}))({source('project', thesis['id'])})")
        check(st == {"checked": True, "disabled": True}, f"checking the group locks its projects ({st})")
        await b.js(f"{source('tag', tag['id'])}.click()")

        # Leaving with changes asks first
        await b.js("settingsBack.click()")
        await b.wait_for(visible("#confirmModal"))
        await b.js("document.getElementById('confirmModalCancelBtn').click()")
        await asyncio.sleep(0.2)
        check(await b.js("settingsPage") == "habit-time", "Seguir editando stays on the page")

        await b.js("habitTimeForm.requestSubmit()")
        status = await b.wait_for("habitTimeStatus.textContent")
        check(status == "Guardado. Hoy llevas 40 de 60 min.", f"saving says how today goes ({status!r})")
        saved = rules()[0]
        check(saved["project_ids"] == [group["id"]] and saved["tag_ids"] == [tag["id"]] and saved["minutes"] == 60,
              f"the group is saved, not its projects ({saved})")
        check(await fits(), "the page fits on a phone")
        await b.js("habitTimeStatus.scrollIntoView({block: 'end'})")
        await b.shot("habit_time_rule_phone", full=False)
        await b.js("document.querySelector('#habitsSetupModal .setup-scroll').scrollTop = 0")
        await b.shot("habit_time_rule_phone_top", full=False)

        # ‹ goes back to Hábitos, where the rule is written under the habit
        await b.js("settingsBack.click()")
        await b.wait_for("settingsPage === 'habits'")
        await asyncio.sleep(0.4)
        summary = await b.js(f"{option}.querySelector('.habit-time-summary').textContent")
        check(summary == "Se marca solo con 60 min al día de Maestría, lectura", f"the habit shows its rule ({summary!r})")
        check(await b.js("isHabitsSetupDirty()") is False, "a rule is not an unsaved change of Hábitos")
        await b.shot("habit_time_list_rule_phone", full=False)
        await b.js("document.getElementById('settingsClose').click()")
        await b.wait_for("document.getElementById('habitsSetupModal').classList.contains('hidden')")

        # The progress, under the habit; nothing under one without a rule
        text = await popover_text()
        check(text == "40 de 60 min", f"the popover says the progress ({text!r})")
        check(await b.js("""document.querySelector('#habitsList .habit-row:has(.habit-btn[data-habit=gym]) .habit-time-text').hidden"""),
              "a habit without a rule shows none")
        await b.shot("habit_time_progress_phone", full=False)
        if TODAY.day < 28:
            await b.js("hideHabitPopover()")
            await b.js(f"document.querySelector('.day-cell[data-date=\"{TODAY + timedelta(days=1)}\"]').click()")
            await asyncio.sleep(0.2)
            check(await b.js(f"!{row} || {row}.querySelector('.habit-time-text').hidden"), "a day to come shows none")
        await b.js("hideHabitPopover()")

        # On the edges of a phone it stays inside the screen
        for column in (0, 6):
            inside = await b.js(f"""(() => {{
                const cells = [...document.querySelectorAll('.day-cell[data-date]')].filter(c => new Date(c.dataset.date + 'T12:00').getDay() === {column});
                showHabitPopover('{TODAY}', cells[0]);
                const box = habitPopover.getBoundingClientRect();
                hideHabitPopover();
                return box.left >= 0 && box.right <= innerWidth && box.width > 0; }})()""")
            check(inside, f"the popover of column {column} fits on a phone")

        # The time that completes it: the day is marked and a message says so
        log_time(thesis["id"], 20 * 60)
        await b.js("loadProjects()")
        toast = await b.wait_for(f"{visible('#habitToast')} && habitToast.textContent")
        check(toast == "Tesis se marcó solo: 60 de 60 min.", f"reaching the minimum says it ({toast!r})")
        await b.shot("habit_time_marked_phone", full=False)
        text = await popover_text()
        check(text == "60 de 60 min · se marcó solo" and await b.js(f"{row}.querySelector('.habit-btn').classList.contains('completed')"),
              f"the popover says it marked itself ({text!r})")
        await b.shot("habit_time_done_phone", full=False)
        await b.js("hideHabitPopover()")

        # Correcting today's time from the day's log: the mark goes, and it says so over the modal
        await b.js("pomoTodayEl.click()")
        await b.wait_for("dayLogListEl.querySelector('[data-action=delete]')")
        await b.js("habitToast.classList.add('hidden')")
        await b.js("dayLogListEl.querySelector('[data-action=delete]').click()")
        await b.wait_for(visible("#confirmModal"))
        await b.js("document.getElementById('confirmModalConfirmBtn').click()")
        toast = await b.wait_for(f"{visible('#habitToast')} && habitToast.textContent")
        check(toast and toast.startswith("Se quitó la marca de Tesis: hoy llevas"), f"losing it says it too ({toast!r})")
        await b.js("document.querySelectorAll('.modal').forEach(m => m.classList.add('hidden')); goToView('calendar')")

        # By hand: marking it makes it manual, unmarking it is respected and not announced
        await popover_text()
        await b.js(f"{row}.querySelector('.habit-btn').click()")
        await asyncio.sleep(0.8)
        text = await popover_text()
        check(text.endswith("min · marcado a mano"), f"a mark made by hand says so ({text!r})")
        await b.js(f"{row}.querySelector('.habit-btn').click()")
        await asyncio.sleep(0.8)
        await b.js("habitToast.classList.add('hidden')")
        log_time(thesis["id"], 60 * 60)
        await b.js("loadProjects()")
        await b.wait_idle()
        text = await popover_text()
        check(text == "80 de 60 min · desmarcado a mano" and not await b.js(visible("#habitToast")),
              f"unmarked by hand, more time does not mark it again ({text!r})")
        await b.js("hideHabitPopover()")

        # Deleting its project warns about the rule
        await b.js(f"openProjectDeleteModal({group['id']})")
        warning = await b.js("projectDeleteMessage.textContent")
        check(warning.endswith("El hábito Tesis deja de contar su tiempo."), f"deleting the group warns ({warning!r})")
        await b.js("document.getElementById('projectDeleteModal').classList.add('hidden')")

        # Desktop: the same page, and removing the rule
        await b.viewport(1280, 900)
        await popover_text()
        await b.shot("habit_time_progress_desktop", full=False)
        await b.js("hideHabitPopover()")
        await b.js("openSettings('habits')")
        await b.wait_for(f"{option} && {option}.querySelector('.habit-time-btn.active')")
        await b.shot("habit_time_list_desktop", full=False)
        await b.js(f"{option}.querySelector('.habit-time-btn').click()")
        await b.wait_for("settingsPage === 'habit-time' && habitTimeMinutes.value === '60'")
        await asyncio.sleep(0.4)
        check(not await b.js("isHabitTimeDirty()"), "opening a rule is not a change")
        await b.shot("habit_time_rule_desktop", full=False)
        await b.js("habitTimeRemove.click()")
        await b.wait_for(visible("#confirmModal"))
        await b.js("document.getElementById('confirmModalConfirmBtn').click()")
        await b.wait_for("settingsPage === 'habits'")
        check(rules() == [] and await b.js(f"{option}.querySelector('.habit-time-summary').hidden"),
              "Quitar la regla removes it and goes back")
    finally:
        await b.close()

    print("\n".join(results))
    errors = [c for c in b.console if c.startswith(("[error]", "[exception]"))]
    print("console errors:", errors or "none")
    if any(r.startswith("FAIL") for r in results) or errors:
        raise AssertionError("\n".join(r for r in results if not r.startswith("OK")) + f"\nconsole errors: {errors}")


def test_habit_time():
    asyncio.run(main())
