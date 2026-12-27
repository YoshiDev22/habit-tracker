"""Arranging the tabs in Configuración › Pestañas, on a phone and on a computer (BACKLOG 27)."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import api
from api import login
from cdp import Browser
from ui_reports import swipe

BASE = api.BASE
ROOT = Path(__file__).resolve().parents[2]
CLOSE_WELCOME = "document.getElementById('habitsSetupModal').classList.add('hidden')"
TABS = "[...document.querySelectorAll('.tab-btn')].filter(t => t.offsetWidth > 0).map(t => t.textContent.trim())"
ROWS = "[...document.querySelectorAll('.tab-order-row .tab-order-name')].map(e => e.textContent)"
# The section on screen, the view the app thinks it is on, and the line under the active tab
STATE = """(() => {
    const port = document.getElementById('viewsViewport').getBoundingClientRect();
    const shown = [...document.querySelectorAll('.view:not([hidden])')]
        .find(v => Math.abs(v.getBoundingClientRect().left - port.left) < 2);
    const line = document.querySelector('.tab-indicator').getBoundingClientRect();
    const active = document.querySelector('.tab-btn.active');
    return {section: shown && shown.id, view: currentViewId,
            line: Math.abs(line.left - active.getBoundingClientRect().left) < 2, tab: active.textContent.trim()};
})()"""


def grant(email, module):
    db = Path(os.environ["HABIT_UI_TMP"]) / "test_tab_order.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db.as_posix()}", "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "grant_module.py"), "--email", email,
                             "--module", module], cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


async def main():
    login("yoshi@test.com")
    token = api.TOKEN
    for module in ("maker", "finance"):
        grant("yoshi@test.com", module)
        api.call("PUT", f"/api/auth/me/modules/{module}", {"enabled": True}, expect=200)
    b = Browser()
    await b.start()
    results = []

    def check(cond, label):
        results.append(("OK  " if cond else "FAIL") + " " + label)

    async def open_tabs_page():
        await b.js("openSettings('tabs')")
        await b.wait_for("!document.getElementById('habitsSetupModal').classList.contains('hidden')"
                         " && document.querySelectorAll('.tab-order-row').length > 0")

    async def move(name, delta):
        await b.js(f"[...document.querySelectorAll('.tab-order-row')].find(r => r.querySelector('.tab-order-name').textContent === '{name}')"
                   f".querySelector('[data-delta=\"{delta}\"]').click()")

    async def saved(expected):
        me = await api.wait_api("/api/auth/me", lambda body: body["tab_order"] == expected)
        return me["tab_order"] == expected

    try:
        await b.viewport(390, 844, mobile=True)
        await b.goto(BASE + "/api/health")   # same origin, without starting the app
        await b.js(f"localStorage.clear(); localStorage.setItem('access_token', {json.dumps(token)});")
        await b.goto(BASE + "/", wait=2.5)
        await b.js(CLOSE_WELCOME)
        default = ["Calendario", "Tableros", "Costos", "Finanzas", "Reportes"]
        check(await b.js(TABS) == default, "the default order, with every module on")

        # From the menu to its page, as a person does
        await b.js("openSettings()")
        await b.wait_for("!document.getElementById('habitsSetupModal').classList.contains('hidden')")
        await b.js("document.querySelector('[data-open=tabs]').click()")
        await asyncio.sleep(0.4)
        st = await b.js(f"""({{rows: {ROWS}, title: document.getElementById('setupTitle').textContent,
            reset: document.getElementById('tabOrderReset').hidden,
            first: document.querySelector('.tab-order-row [data-delta="-1"]').disabled,
            last: [...document.querySelectorAll('.tab-order-row [data-delta="1"]')].pop().disabled}})""")
        check(st == {"rows": default, "title": "Pestañas", "reset": True, "first": True, "last": True},
              f"the page lists them all, with nothing to restore yet ({st})")
        sizes = await b.js("[...document.querySelectorAll('.tab-order-row .config-move')].map(e => e.getBoundingClientRect())"
                           ".map(r => Math.min(r.width, r.height))")
        check(min(sizes) >= 44, f"the arrows are easy to tap ({min(sizes)}px)")

        # Two quick taps on the same arrow: both count, and they arrive in order
        await b.js("(() => { const up = () => [...document.querySelectorAll('.tab-order-row')].find(r => r.dataset.tab === 'finance')"
                   ".querySelector('[data-delta=\"-1\"]').click(); up(); up(); })()")
        order = ["calendar", "finance", "projects", "costs", "reports"]
        expected = ["Calendario", "Finanzas", "Tableros", "Costos", "Reportes"]
        check(await saved(order), "two quick taps are saved in the account")
        st = await b.js(f"({{rows: {ROWS}, tabs: {TABS}, focus: document.activeElement.getAttribute('aria-label'),"
                        " status: document.getElementById('tabOrderStatus').textContent, reset: document.getElementById('tabOrderReset').hidden})")
        check(st == {"rows": expected, "tabs": expected, "focus": "Subir Finanzas", "status": "Finanzas: lugar 2 de 5", "reset": False},
              f"list, tabs, focus and what a screen reader hears ({st})")
        await b.shot("tab_order_phone", full=False)

        # Reportes to the front: the view being looked at doesn't change
        for _ in range(4):
            await move("Reportes", -1)
        order = ["reports", "calendar", "finance", "projects", "costs"]
        expected = ["Reportes", "Calendario", "Finanzas", "Tableros", "Costos"]
        check(await saved(order), "Reportes first")
        await b.js("document.getElementById('settingsClose').click()")
        await asyncio.sleep(0.5)
        st = await b.js(STATE)
        check(st == {"section": "viewCalendar", "view": "calendar", "line": True, "tab": "Calendario"},
              f"still on Calendario, now second ({st})")
        await b.shot("tab_order_phone_tabs", full=False)

        # The swipe and the keyboard follow the new order, and skip Finanzas (a link)
        await swipe(b, 60, 330)
        await asyncio.sleep(0.5)
        st = await b.js(STATE)
        check(st["section"] == "viewReports" and st["line"], f"swipe right goes to Reportes ({st})")
        await swipe(b, 330, 60)
        await swipe(b, 330, 60)
        await b.wait_for(f"{STATE}.section === 'viewProjects' && {STATE}.line")
        st = await b.js(STATE)
        check(st["section"] == "viewProjects" and st["line"], f"two swipes left reach Tableros ({st})")
        # Tableros has no board yet: skipping the first one leads to the first tab
        if await b.js("!document.getElementById('boardOnboardingModal').classList.contains('hidden')"):
            await b.js("hideModal(document.getElementById('boardOnboardingModal'))")
        key = "document.querySelector('.tab-btn.active').dispatchEvent(new KeyboardEvent('keydown', {key: '%s', bubbles: true}))"
        await b.js(key % "End")
        end = await b.js("currentViewId")
        await b.js(key % "ArrowRight")
        check((end, await b.js("currentViewId")) == ("costs", "reports"), f"End is Costos and ArrowRight wraps to Reportes ({end})")
        await asyncio.sleep(0.4)

        # A reload paints the order from the first instant and stays on the tab
        await b.goto(BASE + "/", wait=0.1)
        await b.wait_for("typeof VIEWS !== 'undefined'")
        first = await b.js("[...document.querySelectorAll('.tab-btn')].map(t => t.id)[0]")
        await b.wait_for(f"{TABS}.length === 5")
        st = await b.js(STATE)
        check(first == "tabReports" and await b.js(TABS) == expected and st["section"] == "viewReports",
              f"reload keeps order and tab ({first}, {st})")

        # With the largest text the bar scrolls and the page doesn't; the active tab is in sight
        await b.js("localStorage.setItem('text_size', 'xlarge')")
        await b.goto(BASE + "/", wait=2.0)
        await b.js(CLOSE_WELCOME)
        await b.js("document.getElementById('tabCosts').click()")
        await asyncio.sleep(0.5)
        st = await b.js("""(() => {
            const bar = document.querySelector('.tabs').getBoundingClientRect();
            const tab = document.getElementById('tabCosts').getBoundingClientRect();
            return {page: document.documentElement.scrollWidth, inSight: tab.left >= bar.left - 1 && tab.right <= bar.right + 1};
        })()""")
        check(st["page"] <= 390 and st["inSight"] and (await b.js(STATE))["line"], f"five tabs with the largest text ({st})")
        await b.shot("tab_order_phone_xlarge", full=False)
        await b.js("localStorage.removeItem('text_size'); document.getElementById('tabReports').click()")

        # A module that is off is not listed, and keeps its place
        api.call("PUT", "/api/auth/me/modules/finance", {"enabled": False}, expect=200)
        await b.goto(BASE + "/", wait=2.0)
        await open_tabs_page()
        check(await b.js(ROWS) == ["Reportes", "Calendario", "Tableros", "Costos"], "Finanzas off is not in the list")
        await move("Tableros", -1)
        order = ["reports", "projects", "finance", "calendar", "costs"]
        check(await saved(order), "moving around it leaves Finanzas third")
        api.call("PUT", "/api/auth/me/modules/finance", {"enabled": True}, expect=200)

        # On a computer: drag by the handle
        await b.viewport(1280, 900)
        await b.goto(BASE + "/", wait=2.0)
        await open_tabs_page()
        await b.js("""(() => {
            const row = document.querySelector('.tab-order-row[data-tab=costs]');
            const target = document.querySelector('.tab-order-row[data-tab=projects]').getBoundingClientRect();
            row.querySelector('.config-drag').dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}));
            const dt = new DataTransfer();
            const at = {bubbles: true, cancelable: true, dataTransfer: dt, clientY: target.top + 2};
            row.dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: dt}));
            document.getElementById('tabOrderList').dispatchEvent(new DragEvent('dragover', at));
            document.getElementById('tabOrderList').dispatchEvent(new DragEvent('drop', at));
        })()""")
        order = ["reports", "costs", "projects", "finance", "calendar"]
        check(await saved(order), "dropping Costos above Tableros")
        await asyncio.sleep(0.3)
        await b.shot("tab_order_desktop", full=False)

        # If it can't be saved, the tabs go back to what the account has
        before = await b.js(TABS)
        await b.js("window.__fetch = window.fetch; window.fetch = (url, opts) => String(url).includes('/me/tabs')"
                   " ? Promise.resolve(new Response(JSON.stringify({detail: 'Sin conexión'}), {status: 503,"
                   " headers: {'Content-Type': 'application/json'}})) : window.__fetch(url, opts)")
        await move("Calendario", -1)
        await b.wait_for("!document.getElementById('tabOrderError').classList.contains('hidden')")
        st = await b.js(f"({{tabs: {TABS}, rows: {ROWS}, error: document.getElementById('tabOrderError').textContent}})")
        check(st == {"tabs": before, "rows": before, "error": "Sin conexión"}, f"a failed save goes back ({st})")
        await b.js("window.fetch = window.__fetch")

        # Logging out leaves nothing of it; logging in starts on the first tab
        await b.js("handleLogout()")
        await asyncio.sleep(0.8)
        st = await b.js("({first: document.querySelector('.tab-btn').id, stored: localStorage.getItem('tab_order')})")
        check(st == {"first": "tabCalendar", "stored": None}, f"logout goes back to the default ({st})")
        await b.js("document.getElementById('loginEmail').value = 'yoshi@test.com';"
                   f"document.getElementById('loginPassword').value = {json.dumps(api.PASSWORD)};"
                   "document.getElementById('loginForm').requestSubmit()")
        await b.wait_for("document.querySelector('.tab-btn').id === 'tabReports'")
        await asyncio.sleep(1.0)
        st = await b.js(STATE)
        check(st["section"] == "viewReports" and st["line"], f"logging in opens the first tab ({st})")
        await b.js(CLOSE_WELCOME)

        # Restore
        await open_tabs_page()
        await b.js("document.getElementById('tabOrderReset').click()")
        check(await saved(["calendar", "projects", "costs", "finance", "reports"]) and await b.js(TABS) == default
              and await b.js("document.getElementById('tabOrderReset').hidden"), "restoring the default order")
    finally:
        await b.close()

    print("\n".join(results))
    errors = [c for c in b.console if c.startswith(("[error]", "[exception]")) and "503" not in c]
    print("console errors:", errors or "none")
    if any(r.startswith("FAIL") for r in results) or errors:
        raise AssertionError("\n".join(r for r in results if not r.startswith("OK")) + f"\nconsole errors: {errors}")


def test_tab_order():
    asyncio.run(main())
