"""The period of the Costos tab: Mes, Año or Todo. The summary, the table and the chart
follow it; what is left of a budget, the sheet and the estimates do not, and they say so."""
import asyncio
import json
import os
import subprocess
import sys
from datetime import date, timedelta

import api
from api import login
from cdp import Browser
from ui_costs import BASE, CLOSE_WELCOME, ROOT

results = []
TODAY = date.today()
THIS_MONTH = TODAY.replace(day=1)
LAST_MONTH = (THIS_MONTH - timedelta(days=1)).replace(day=1)
MONTHS = ("Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre",
          "Noviembre", "Diciembre")


def grant(email):
    db = os.path.join(os.environ["HABIT_UI_TMP"], "test_costs_period.db")
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db.replace(os.sep, '/')}", "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "grant_module.py"), "--email", email,
                             "--module", "maker"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def check(cond, label):
    results.append(("OK  " if cond else "FAIL") + " " + label)


def name_of(day):
    return f"{MONTHS[day.month - 1]} {day.year}"


async def main():
    login("costos-periodo@test.com")     # a new account: only what is created here
    grant("costos-periodo@test.com")
    api.call("PUT", "/api/auth/me/modules/maker", {"enabled": True}, expect=200)
    _, lamp = api.call("POST", "/api/projects", {"name": "Lámpara", "color": "#e67e22"}, expect=201)
    api.call("PUT", f"/api/projects/{lamp['id']}/finance", {
        "hourly_rate_cents": 10000, "budget_cents": 100000, "kind": "product", "price_cents": 150000}, expect=200)
    _, cats = api.call("GET", "/api/costs/categories", expect=200)
    first, second = cats["categories"][0], cats["categories"][1]

    def cost(category, concept, cents, day):
        api.call("POST", "/api/costs", {"project_id": lamp["id"], "category_id": category["id"], "quantity": 1,
                                         "cost_date": day.isoformat(), "concept": concept, "unit_cost_cents": cents}, expect=201)

    cost(first, "Antes", 20000, LAST_MONTH)
    cost(second, "Ahora", 5000, THIS_MONTH)

    state = """({title: document.querySelector('#costsSummary .report-card-title').textContent,
        total: document.querySelector('#costsSummary .report-stats').textContent,
        cells: [...document.querySelector('.costs-projects tbody tr').cells].map(c => c.textContent),
        note: (document.querySelector('.costs-period-note') || {}).textContent || '',
        columns: [...document.querySelectorAll('.costs-col')].map(c => Number(c.dataset.cents)),
        nav: !costsPeriodNav.classList.contains('hidden'), label: costsPeriodLabel.textContent,
        next: costsPeriodNext.disabled, sheetNote: !costsSheetAll.hidden,
        sheet: document.querySelectorAll('#costsRows tr[data-cost-id]').length})"""

    b = Browser()
    await b.start()

    async def pick(js, title):
        await b.js(js)
        await b.wait_for(f"document.querySelector('#costsSummary .report-card-title').textContent === '{title}'")
        return await b.js(state)

    async def click(period, title):
        return await pick(f"document.querySelector('[data-costs-period={period}]').click()", title)

    try:
        await b.viewport(390, 844, mobile=True)
        await b.goto(BASE + "/api/health")
        await b.js(f"localStorage.clear(); localStorage.setItem('access_token', {json.dumps(api.TOKEN)})")
        await b.goto(BASE + "/", wait=2.5)
        await b.js(CLOSE_WELCOME)
        await b.js("document.getElementById('tabCosts').click()")
        await b.wait_for("document.querySelector('.costs-projects tbody tr')")
        await b.wait_for("document.querySelectorAll('#costsRows tr[data-cost-id]').length === 2")
        await asyncio.sleep(0.6)
        st = await b.js(state)
        check(st["title"] == "Resumen" and not st["nav"] and not st["note"] and not st["sheetNote"]
              and "$250.00" in st["total"], f"it opens in Todo, as before ({st})")

        month = await click("month", f"Resumen · {name_of(TODAY)}")
        check(month["nav"] and month["label"] == name_of(TODAY) and month["next"], f"Mes: this month, with no next one ({month['label']})")
        check("$50.00" in month["total"] and month["columns"] == [5000], f"the total and the chart are of the month ({month['total']}, {month['columns']})")
        check("$750.00" in month["cells"][6] and "$1,250.00" in month["cells"][8],
              f"Disponible and Margen count everything spent ({month['cells']})")
        check("hasta hoy" in month["note"] and month["sheetNote"] and month["sheet"] == 2,
              f"it says so, and the sheet keeps its {month['sheet']} expenses ({month['note']!r})")
        check(await b.js("document.documentElement.scrollWidth <= innerWidth + 1"), "it fits on a phone")
        await b.js("window.scrollTo(0, 0)")
        await asyncio.sleep(0.3)
        await b.shot("costs_period_phone", full=False)

        past = await pick("costsPeriodPrev.click()", f"Resumen · {name_of(LAST_MONTH)}")
        check("$200.00" in past["total"] and past["columns"] == [20000] and not past["next"], f"‹ goes to the month before ({past['total']})")
        check("$800.00" in past["cells"][6] and "hasta el" in past["note"], f"and what was left at its end ({past['cells']}, {past['note']!r})")
        empty_month = (LAST_MONTH - timedelta(days=1)).replace(day=1)
        await pick("costsPeriodPrev.click()", f"Resumen · {name_of(empty_month)}")
        check("Sin costos en este periodo." in await b.js("costsSummaryEl.textContent"), "a month with nothing says it")

        # Coming back to the tab keeps the period; Todo is the same as at the start
        await b.js("document.getElementById('tabReports').click()")
        await b.js("document.getElementById('tabCosts').click()")
        await b.wait_idle()
        check((await b.js(state))["title"] == f"Resumen · {name_of(empty_month)}", "coming back to the tab keeps the period")
        again = await click("all", "Resumen")
        check({**again, "next": None} == {**st, "next": None}, "Todo says the same as at the start")

        # A change in the sheet repaints the period on screen
        year = await click("year", f"Resumen · {TODAY.year}")
        check(year["label"] == str(TODAY.year) and year["next"], f"Año: this one ({year['label']})")
        cost(second, "Más", 1000, THIS_MONTH)
        await b.js("refreshCostsSummary()")
        await b.wait_idle()
        check((await b.js(state))["title"] == f"Resumen · {TODAY.year}", "refreshing keeps the period")

        await b.viewport(1280, 900)
        await click("month", f"Resumen · {name_of(TODAY)}")
        await asyncio.sleep(0.4)
        await b.shot("costs_period_desktop", full=False)
        await b.js("resetCosts()")
        check(await b.js("costsState.period") == "all", "signing out goes back to Todo")
    finally:
        await b.close()

    print("\n".join(results))
    errors = [c for c in b.console if c.startswith(("[error]", "[exception]"))]
    print("console errors:", errors or "none")
    if any(r.startswith("FAIL") for r in results) or errors:
        raise AssertionError("\n".join(r for r in results if not r.startswith("OK")) + f"\nconsole errors: {errors}")


def test_costs_period():
    asyncio.run(main())
