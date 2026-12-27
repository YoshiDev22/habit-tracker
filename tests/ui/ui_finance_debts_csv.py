"""Finanzas › Datos › Exportar › Deudas: one CSV with every card and loan, what is left of
each one and its payments (principal, interest and charges), in phone and desktop size."""
import asyncio
import csv
import io
import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import api
from api import login
from cdp import Browser

BASE = api.BASE
ROOT = Path(__file__).resolve().parents[2]
TODAY = date.today()


def grant(email):
    """scripts/grant_module.py against this test's database (conftest: <test name>.db)."""
    db = Path(os.environ["HABIT_UI_TMP"]) / "test_finance_debts_csv.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db.as_posix()}", "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "grant_module.py"), "--email", email,
                             "--module", "finance"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def day(days_ago):
    return (TODAY - timedelta(days=days_ago)).isoformat()


async def main():
    login("yoshi@test.com")
    token = api.TOKEN
    grant("yoshi@test.com")
    api.call("PUT", "/api/auth/me/modules/finance", {"enabled": True}, expect=200)
    api.call("POST", "/api/finance/consent", expect=200)

    b = Browser()
    await b.start()
    results = []

    def check(cond, label):
        encoding = sys.stdout.encoding or "utf-8"
        label = label.encode(encoding, "replace").decode(encoding)
        results.append(("OK  " if cond else "FAIL") + " " + label)

    async def open_data():
        await b.goto(BASE + "/finance", wait=2.0)
        await b.wait_for("typeof finState !== 'undefined' && finState.accounts && finState.accounts.length > 0")
        await b.js("openFinDrawer('data')")
        await b.wait_for("document.querySelector('#finDrawer [data-section=\"data\"]').classList.contains('active')")
        await b.js("document.getAnimations().forEach(a => a.finish())")
        # Keep the file instead of downloading it
        await b.js("window.exported = null; finDownloadCsv = (name, lines) => { window.exported = { name, lines }; }")

    async def export():
        await b.js("window.exported = null; document.getElementById('finExportDebts').click()")
        out = await b.wait_for("window.exported", lambda v: v)
        return out["name"], list(csv.DictReader(io.StringIO("\r\n".join(out["lines"]))))

    try:
        await b.viewport(390, 844, mobile=True)
        await b.goto(BASE + "/api/health")
        await b.js(f"localStorage.setItem('access_token', {json.dumps(token)})")

        accounts = {a["name"]: a for a in api.call("GET", "/api/finance/accounts", expect=200)[1]["accounts"]}
        cash = accounts["Efectivo"]["id"]
        for account in accounts.values():
            if account["kind"] == "credit":
                api.call("DELETE", f"/api/finance/accounts/{account['id']}", expect=204)
        # With no debts, it says so
        await open_data()
        await b.js("document.getElementById('finExportDebts').click()")
        error = await b.wait_for("document.getElementById('finDataError').textContent", lambda v: v)
        check("No tienes tarjetas de crédito ni préstamos" in error, f"with no debts it says so ({error})")

        categories = {c["name"]: c["id"]
                      for c in api.call("GET", "/api/finance/categories", expect=200)[1]["categories"] if c["kind"] == "expense"}
        category = next(iter(categories.values()))

        def account(body):
            return api.call("POST", "/api/finance/accounts", body, expect=201)[1]["id"]

        def move(**body):
            return api.call("POST", "/api/finance/transactions", body, expect=201)[1]

        card = account({"name": "=Tarjeta", "kind": "credit", "statement_day": 5, "due_day": 25})
        loan = account({"name": "Auto, usado", "kind": "loan", "opening_balance_cents": -1_000_000, "opening_date": day(60),
                        "debt_type": "bank", "interest_rate_bp": 2400, "loan_payment_cents": 100_000})
        old = account({"name": "Ya pagado", "kind": "loan", "opening_balance_cents": -50_000, "opening_date": day(60)})
        # The card: a purchase (not in this file), another one over months and two payments
        move(kind="expense", account_id=card, amount_cents=80_000, tx_date=day(40), category_id=category, concept="Despensa")
        buy = move(kind="expense", account_id=card, amount_cents=120_000, tx_date=day(35), category_id=category, concept="Monitor")
        api.call("POST", "/api/finance/installments", {"transaction_id": buy["id"], "months": 12}, expect=201)
        move(kind="transfer", account_id=cash, to_account_id=card, amount_cents=30_000, tx_date=day(10), concept="Pago de tarjeta")
        move(kind="transfer", account_id=cash, to_account_id=card, amount_cents=20_000, tx_date=day(20), concept="Pago de tarjeta")
        # The loan: a payment, one to principal and a charge that raises it
        move(kind="transfer", account_id=cash, to_account_id=loan, amount_cents=100_000, interest_cents=20_000,
             charges_cents=5_000, tx_date=day(30), concept="Pago de préstamo")
        move(kind="transfer", account_id=cash, to_account_id=loan, amount_cents=50_000, principal_only=True,
             tx_date=day(5), concept="Abono a capital")
        move(kind="expense", account_id=loan, amount_cents=12_000, tx_date=day(15), category_id=category, concept="Seguro")
        # One already paid and archived
        move(kind="transfer", account_id=cash, to_account_id=old, amount_cents=50_000, tx_date=day(3), concept="Liquidación")
        api.call("PATCH", f"/api/finance/accounts/{old}", {"is_active": False}, expect=200)

        await open_data()
        wide = await b.js("document.documentElement.scrollWidth")
        check(wide <= 390, f"no horizontal overflow on a phone ({wide}px)")
        await b.shot("finance_debts_csv_phone", full=False)
        name, rows = await export()
        check(name == "deudas.csv", f"the file name ({name})")
        got = [(r["Deuda"], r["Renglón"], r["Fecha"], r["Monto"], r["Capital"], r["Intereses"], r["Seguros y comisiones"], r["Queda"])
               for r in rows]
        left = {a["name"]: a["balance_cents"] for a in api.call("GET", "/api/finance/accounts", expect=200)[1]["accounts"]}
        t = TODAY.isoformat()
        expected = [
            ("'=Tarjeta", "Saldo", t, "", "", "", "", "1500.00"),
            ("'=Tarjeta", "Pago", day(20), "200.00", "", "", "", ""),
            ("'=Tarjeta", "Pago", day(10), "300.00", "", "", "", ""),
            ("Auto, usado", "Saldo", t, "", "", "", "", "8870.00"),
            ("Auto, usado", "Pago", day(30), "1000.00", "750.00", "200.00", "50.00", ""),
            ("Auto, usado", "Cargo", day(15), "120.00", "", "", "", ""),
            ("Auto, usado", "Abono a capital", day(5), "500.00", "500.00", "0.00", "0.00", ""),
            ("Ya pagado", "Saldo", t, "", "", "", "", "0.00"),
            ("Ya pagado", "Pago", day(3), "500.00", "500.00", "0.00", "0.00", ""),
        ]
        check(got == expected, f"each debt with what is left, then its payments, oldest first ({got})")
        check(left["Auto, usado"] == -887_000 and left["=Tarjeta"] == -150_000,
              f"what is left is the balance the app shows ({left})")
        check(rows[0]["Tipo"] == "Tarjeta de crédito" and rows[3]["Tipo"] == "Crédito bancario", "each kind of debt by its name")
        msi = float(rows[0]["A meses"] or 0)
        check(0 < msi <= 1200 and not rows[3]["A meses"], f"what the card still owes over months is apart ({msi})")
        check(rows[1]["Desde cuenta"] == "Efectivo" and rows[7]["Concepto"] == "Archivada",
              f"the account that paid, and the archived mark ({rows[1]}, {rows[7]})")
        check(not any("Despensa" in r["Concepto"] for r in rows), "a card's purchases stay out")

        await b.viewport(1280, 800)
        await open_data()
        await b.shot("finance_debts_csv_desktop", full=False)
        _, again = await export()
        check(again == rows, "the same file on a computer")
    finally:
        await b.close()

    print("\n".join(results))
    errors = [c for c in b.console if c.startswith(("[error]", "[exception]"))]
    print("console errors:", errors or "none")
    if any(r.startswith("FAIL") for r in results) or errors:
        raise AssertionError("\n".join(r for r in results if not r.startswith("OK")) + f"\nconsole errors: {errors}")


def test_finance_debts_csv():
    asyncio.run(main())
