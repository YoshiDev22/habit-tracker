"""The keys of the AI assistants, in Configuración › Asistentes (BACKLOG 55), on a phone and on a computer."""
import asyncio
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import api
from api import call, login
from cdp import Browser

BASE = api.BASE
ROOT = Path(__file__).resolve().parents[2]
CLOSE_WELCOME = "document.getElementById('habitsSetupModal').classList.add('hidden')"
VISIBLE = "(id => { const e = document.getElementById(id); return !!e && e.offsetWidth > 0; })"
VIEW = "['assistantsListView', 'assistantForm', 'assistantCreated'].filter(id => document.getElementById(id).offsetWidth > 0)"
ROWS = "[...document.querySelectorAll('.assistant-row')].map(r => r.textContent)"
# Nothing sticks out of the modal, sideways
FITS = """(() => { const box = document.querySelector('#habitsSetupModal .modal-content').getBoundingClientRect();
    const page = document.querySelector('.settings-page[data-section="assistants"]');
    return box.right <= innerWidth + 1 && [...page.querySelectorAll('*')].filter(e => e.offsetWidth)
        .every(e => e.getBoundingClientRect().right <= box.right + 1); })()"""


def grant(email):
    """scripts/grant_module.py against this test's database (conftest: <name>.db)."""
    db = Path(os.environ["HABIT_UI_TMP"]) / "test_assistants.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db.as_posix()}", "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "grant_module.py"), "--email", email,
                             "--module", "assistants"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def mcp(key, method, params=None):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode()
    request = urllib.request.Request(BASE + "/mcp", data=body, method="POST", headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, None


async def main():
    login("yoshi@test.com")
    token = api.TOKEN
    b = Browser()
    await b.start()
    results = []

    def check(cond, label):
        results.append(("OK  " if cond else "FAIL") + " " + label)

    async def click(selector):
        await b.js(f"document.querySelector({json.dumps(selector)}).click()")

    async def open_app():
        await b.goto(BASE + "/", wait=2.5)
        await b.js(CLOSE_WELCOME)

    async def create(name, permissions, days="90"):
        await click("#assistantNew")
        await b.js(f"document.getElementById('assistantName').value = {json.dumps(name)};"
                   f"document.getElementById('assistantDays').value = '{days}';"
                   f"document.querySelectorAll('[name=permission]').forEach(i => {{ i.checked = {json.dumps(permissions)}.includes(i.value); }})")

    try:
        await b.viewport(390, 844, mobile=True)
        await b.goto(BASE + "/api/health")
        await b.js(f"localStorage.setItem('access_token', {json.dumps(token)}); localStorage.removeItem('last_view');")
        await open_app()

        # Without access there is no trace of it
        await b.js("openSettings()")
        await b.wait_for("!document.getElementById('habitsSetupModal').classList.contains('hidden')")
        check(not await b.js("document.querySelector('[data-open=assistants]').offsetWidth > 0"), "no row without access")
        await click("[data-open=modules]")
        check(not await b.js(f"{VISIBLE}('moduleAssistants')"), "nor its checkbox in Módulos")

        # With access, it is off until turned on
        grant("yoshi@test.com")
        await open_app()
        await b.js("openSettings('modules')")
        await b.wait_for(f"{VISIBLE}('moduleAssistants')")
        check(await b.js("document.getElementById('moduleAssistants').checked") is False, "with access it starts off")
        await click("#moduleAssistants")
        await b.wait_for(f"{VISIBLE}('moduleStatus')")
        await click("#settingsBack")
        await b.wait_for("document.querySelector('[data-open=assistants]').offsetWidth > 0")
        await b.shot("assistants_menu_phone", full=False)
        await click("[data-open=assistants]")
        await b.wait_for(f"{VISIBLE}('assistantsEmpty')")
        check(await b.js(VIEW) == ["assistantsListView"], "the page opens on the list, empty")
        await b.wait_idle()
        await b.shot("assistants_empty_phone", full=False)

        # The form asks for a name and something to read
        await create("", ["tasks"])
        await click("#assistantSubmit")
        check("nombre" in await b.js("document.getElementById('assistantFormError').textContent"), "it asks for the name")
        await click("#assistantCancel")
        await create("Claude Code", [])
        await click("#assistantSubmit")
        check("al menos una" in await b.js("document.getElementById('assistantFormError').textContent"),
              "and for at least one permission")
        await click("#assistantCancel")
        await create("Claude Code", ["tasks", "time"])
        await b.wait_idle()
        check(await b.js(FITS), "the form fits on a phone")
        await b.shot("assistants_form_phone", full=False)
        await click("#assistantSubmit")
        await b.wait_for(f"{VISIBLE}('assistantKey')")
        await b.wait_idle()
        key = await b.js("document.getElementById('assistantKey').textContent")
        command = await b.js("document.getElementById('assistantCommand').textContent")
        check(key.startswith("ht_") and command.endswith(f'{BASE}/mcp --header "Authorization: Bearer {key}"'),
              "it shows the key and the command")
        check(await b.js(FITS), "the new key fits on a phone")
        await b.shot("assistants_key_phone", full=False)
        status, answer = mcp(key, "tools/list")
        check(status == 200 and [t["name"] for t in answer["result"]["tools"]] ==
              ["list_projects", "list_tasks", "get_task", "get_time_summary", "list_time"], "the key works, for what was chosen")

        # Once: leaving the page forgets it
        await click("#assistantDone")
        await b.wait_for(f"{ROWS}.length === 1")
        rows = await b.js(ROWS)
        check("Claude Code" in rows[0] and "Tareas, Tiempo" in rows[0] and "Último uso" in rows[0],
              f"the list has it ({rows})")
        check(key not in await b.js("document.documentElement.outerHTML"), "the key is nowhere in the page")
        await create("Otro asistente con un nombre bastante largo para una fila", ["habits", "metrics"], "30")
        await click("#assistantSubmit")
        await b.wait_for(f"{VISIBLE}('assistantKey')")
        second = await b.js("document.getElementById('assistantKey').textContent")
        await click("#settingsClose")
        await asyncio.sleep(0.3)
        check(second not in await b.js("document.documentElement.outerHTML"), "closing Configuración forgets it too")

        # Revoking asks first, and stops it at once
        await b.js("openSettings('assistants')")
        await b.wait_for(f"{ROWS}.length === 2")
        await b.wait_idle()   # the page slides in
        check(await b.js(FITS), "the list fits on a phone")
        await b.js("[...document.querySelectorAll('.assistant-row')].find(r => r.textContent.includes('Claude Code'))"
                   ".querySelector('button').click()")
        await b.wait_for("!document.getElementById('confirmModal').classList.contains('hidden')")
        check(mcp(key, "ping")[0] == 200, "until confirmed, it still works")
        await click("#confirmModalConfirmBtn")
        await b.wait_for(f"{ROWS}.some(t => t.includes('Revocada el'))")
        rows = await b.js(ROWS)
        check(len(rows) == 2 and "Revocada" in rows[1], "revoked, it goes last")
        check(mcp(key, "ping")[0] == 401 and mcp(second, "ping")[0] == 200, "only that one stops")
        await b.wait_idle()
        await b.shot("assistants_list_phone", full=False)

        # Five at most
        await click("#settingsClose")
        for i in range(4):
            call("POST", "/api/assistants/keys", {"name": f"Clave {i}", "permissions": ["tasks"]}, expect=201)
        await b.js("openSettings('assistants')")
        await b.wait_for(f"{VISIBLE}('assistantsFull')")
        check(await b.js("document.getElementById('assistantNew').disabled"), "with five there is no Nueva clave")
        for row in call("GET", "/api/assistants/keys", expect=200)[1]["keys"]:
            if row["name"].startswith("Clave"):
                call("DELETE", f"/api/assistants/keys/{row['id']}", expect=200)

        # On a computer, dark, with large text
        await b.viewport(1280, 900)
        await b.js("localStorage.setItem('theme', 'dark'); localStorage.setItem('text_size', 'large')")
        await open_app()
        await b.js("openSettings('assistants')")
        await b.wait_for(f"{ROWS}.length === 6")
        await b.wait_idle()
        await b.shot("assistants_list_desktop", full=False)
        await create("Claude Code", ["tasks", "time", "metrics"])
        check(await b.js(FITS), "the form fits on a computer")
        await b.shot("assistants_form_desktop", full=False)
        await click("#assistantSubmit")
        await b.wait_for(f"{VISIBLE}('assistantKey')")
        await b.wait_idle()
        check(await b.js(FITS), "the new key fits on a computer")
        await b.shot("assistants_key_desktop", full=False)

        # Without the Hábitos module the form does not offer habits
        call("PUT", "/api/auth/me/modules/habits", {"enabled": False}, expect=200)
        await open_app()
        await b.js("openSettings('assistants')")
        await b.wait_for(f"{ROWS}.length === 7")
        await click("#assistantNew")
        check(not await b.js(f"{VISIBLE}('assistantHabits')"), "no habits to read with Hábitos off")

        # Turned off, the row goes and the key stops
        await click("#assistantCancel")
        await b.js("openSettings('modules')")
        await b.wait_for(f"{VISIBLE}('moduleAssistants')")
        await click("#moduleAssistants")
        await b.wait_for(f"{VISIBLE}('moduleStatus')")
        await click("#settingsBack")
        check(not await b.js("document.querySelector('[data-open=assistants]').offsetWidth > 0"), "off, its row is gone")
        check(mcp(second, "ping")[0] == 403, "and no key answers")
    finally:
        await b.close()

    print("\n".join(results))
    errors = [c for c in b.console if c.startswith(("[error]", "[exception]"))]
    print("console errors:", errors or "none")
    if any(r.startswith("FAIL") for r in results) or errors:
        raise AssertionError("\n".join(r for r in results if not r.startswith("OK")) + f"\nconsole errors: {errors}")


def test_assistants():
    asyncio.run(main())
