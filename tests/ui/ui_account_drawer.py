"""The drawer of the initial (BACKLOG 43): one place for everything of the account, on a phone and on a computer."""
import asyncio
import json

import api
from api import login
from cdp import Browser

BASE = api.BASE
CLOSE_WELCOME = "document.getElementById('habitsSetupModal').classList.add('hidden')"
OPEN = "!document.getElementById('userMenu').hidden"
ROWS = "[...document.querySelectorAll('#userMenu .account-drawer-item')].map(r => r.firstChild.textContent.trim())"
PROFILE_OPEN = "!document.getElementById('profileModal').classList.contains('hidden')"
TITLE = "document.getElementById('profileTitle').textContent"
ESCAPE = "document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true}))"
# Every row is on top (nothing covers it), whole, and big enough for a finger
REACHABLE = """[...document.querySelectorAll('#userMenu .account-drawer-item')].every(row => {
    const r = row.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return row.contains(hit) && r.height >= 44 && r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight; })"""


async def main():
    login("yoshi@test.com")
    token = api.TOKEN
    # Without habits, Configuración opens as the welcome
    api.call("POST", "/api/habits/definitions", {"key": "leer", "label": "Leer"}, expect=201)
    b = Browser()
    await b.start()
    results = []

    def check(cond, label):
        results.append(("OK  " if cond else "FAIL") + " " + label)

    async def click(selector):
        await b.js(f"document.querySelector({json.dumps(selector)}).click()")

    async def open_drawer():
        await click("#userMenuBtn")
        await b.wait_idle()

    try:
        await b.viewport(390, 844, mobile=True)
        await b.goto(BASE + "/api/health")
        await b.js(f"localStorage.setItem('access_token', {json.dumps(token)}); localStorage.removeItem('theme')")
        await b.goto(BASE + "/", wait=2.5)
        await b.js(CLOSE_WELCOME)

        check(not await b.js(OPEN) and await b.js("document.getElementById('bellBtn').offsetWidth > 0"),
              "folded, with the bell always at hand")
        await open_drawer()
        check(await b.js(ROWS) == ["Mi perfil", "Configuración", "Datos", "Novedades", "Reportar un problema",
                                   "Aviso de privacidad", "Tema", "Cerrar sesión"], f"its rows ({await b.js(ROWS)})")
        st = await b.js("({name: document.getElementById('userName').textContent, mail: document.getElementById('userAddress').textContent,"
                        " version: document.getElementById('mainVersion').textContent, expanded: document.getElementById('userMenuBtn').getAttribute('aria-expanded')})")
        check(st["name"] and st["mail"] == "yoshi@test.com" and st["version"] and st["expanded"] == "true",
              f"who you are and the version ({st})")
        check(await b.js(REACHABLE), "every row can be tapped on a phone")
        width = await b.js("document.getElementById('userMenuPanel').getBoundingClientRect().width / innerWidth")
        check(0.8 < width < 0.9, f"it covers most of the phone and leaves where to tap to close ({width:.2f})")
        await b.shot("drawer_phone", full=False)

        # The theme cycles without closing it
        await click("#themeToggle")
        st = await b.js("({open: %s, value: document.getElementById('themeValue').textContent, theme: document.documentElement.dataset.theme})" % OPEN)
        check(st["open"] and "Claro" in st["value"] and st["theme"] == "light", f"the theme changes in place ({st})")
        await click("#themeToggle")
        check("Oscuro" in await b.js("document.getElementById('themeValue').textContent"), "and again")

        # Three ways to close it
        await b.js(ESCAPE)
        check(not await b.js(OPEN) and await b.js("document.activeElement.id") == "userMenuBtn", "Escape closes it, back on the initial")
        await open_drawer()
        await click("#userMenuOverlay")
        check(not await b.js(OPEN), "tapping outside closes it")
        await open_drawer()
        await click("#userMenuClose")
        check(not await b.js(OPEN), "so does the ×")

        # The pages of its own: ‹ and Escape come back to the drawer
        for page, title in (("export", "Datos"), ("news", "Novedades"), ("feedback", "Reportar un problema")):
            await open_drawer()
            await click(f"[data-account-page={page}]")
            await b.wait_for(f"{TITLE} === {json.dumps(title)}")
            shown = await b.js(PROFILE_OPEN) and not await b.js(OPEN)
            await b.wait_idle()
            if page == "export":
                await b.shot("drawer_data_phone", full=False)
                await b.js(ESCAPE)
            else:
                await click("#profileBack")
            check(shown and await b.js(OPEN) and not await b.js(PROFILE_OPEN), f"{title} opens and comes back to the drawer")
            await b.js(ESCAPE)
        check(not await b.js(OPEN), "a second Escape closes the drawer")

        # Mi perfil keeps its menu, now only with the account
        await open_drawer()
        await click("#profileBtn")
        await b.wait_for(PROFILE_OPEN)
        await b.wait_idle()
        rows = await b.js("[...document.querySelectorAll('#profileMenu [data-open]')].map(r => r.dataset.open)")
        check(rows == ["profile", "password", "delete"] and await b.js(TITLE) == "Mi perfil" and not await b.js(OPEN),
              f"Mi perfil, with its menu ({rows})")
        await click("#profileMenu [data-open=password]")
        await click("#profileBack")
        check(await b.js(PROFILE_OPEN) and await b.js(TITLE) == "Mi perfil", "inside it, ‹ goes to its own menu")
        await click("#profileModal [data-close-modal]")

        await open_drawer()
        await click("#settingsBtn")
        await b.wait_for("!document.getElementById('habitsSetupModal').classList.contains('hidden')")
        check(await b.js("document.getElementById('setupTitle').textContent") == "Configuración" and not await b.js(OPEN),
              "Configuración, as always")
        await click("#settingsClose")

        # A small phone with the largest text: it scrolls, nothing is lost
        await b.viewport(360, 560, mobile=True)
        await b.js("document.documentElement.setAttribute('data-text-size', 'xlarge')")
        await open_drawer()
        st = await b.js("""(() => { const p = document.getElementById('userMenuPanel'), out = document.getElementById('logoutBtn');
            p.scrollTop = p.scrollHeight; const r = out.getBoundingClientRect();
            return {wide: p.scrollWidth <= p.clientWidth, reach: r.bottom <= innerHeight && r.top >= 0}; })()""")
        check(st == {"wide": True, "reach": True}, f"it scrolls down to Cerrar sesión ({st})")
        await b.js("document.documentElement.removeAttribute('data-text-size')")

        await b.viewport(1280, 900)
        await b.wait_idle()
        st = await b.js("(() => { const r = document.getElementById('userMenuPanel').getBoundingClientRect(); return {right: r.right, width: r.width, height: r.height}; })()")
        check(st["right"] == 1280 and st["width"] == 340 and st["height"] == 900, f"on a computer, along the right side ({st})")
        check(await b.js(REACHABLE), "every row can be clicked on a computer")
        await b.shot("drawer_desktop", full=False)

        await click("#logoutBtn")
        await b.wait_for("!document.getElementById('authScreen').classList.contains('hidden')")
        check(not await b.js(OPEN) and not await b.js("localStorage.getItem('access_token')"), "Cerrar sesión closes both")
    finally:
        await b.close()

    print("\n".join(results))
    errors = [c for c in b.console if c.startswith(("[error]", "[exception]"))]
    print("console errors:", errors or "none")
    if any(r.startswith("FAIL") for r in results) or errors:
        raise AssertionError("\n".join(r for r in results if not r.startswith("OK")) + f"\nconsole errors: {errors}")


def test_account_drawer():
    asyncio.run(main())
