"""Topes de tamaño: nada de lo que se guarda puede crecer sin límite.

Cada tope se prueba en los dos lados: el máximo entra, uno más no (422). Los topes
siguen a los maxlength de los formularios, así que usando la app nunca se alcanzan.
"""
from datetime import date, timedelta

import conftest
from conftest import log_time, utc_now


def test_register_email_and_password(api):
    url = "/api/auth/register"
    assert api.call("POST", url, {"email": "sin-arroba", "password": "secret123"})[0] == 422
    assert api.call("POST", url, {"email": "con espacio@test.com", "password": "secret123"})[0] == 422
    assert api.call("POST", url, {"email": "@test.com", "password": "secret123"})[0] == 422
    assert api.call("POST", url, {"email": "x" * 250 + "@t.co", "password": "secret123"})[0] == 422
    assert api.call("POST", url, {"email": "corta@test.com", "password": "12345"})[0] == 422
    assert api.call("POST", url, {"email": "larga@test.com", "password": "x" * 129})[0] == 422
    api.call("POST", url, {"email": "ok@test.com", "password": "x" * 128}, expect=200)
    # El login no pasa por estos topes: una cuenta vieja sigue entrando
    assert api.call("POST", "/api/auth/login", form={"username": "ok@test.com", "password": "x" * 128})[0] == 200


def test_task_title_and_notes(api):
    api.login("tasks@test.com")
    assert api.call("POST", "/api/tasks", {"title": "x" * 201})[0] == 422
    assert api.call("POST", "/api/tasks", {"title": ""})[0] == 422
    assert api.call("POST", "/api/tasks", {"title": "t", "notes": "x" * 5001})[0] == 422
    _, t = api.call("POST", "/api/tasks", {"title": "x" * 200, "notes": "x" * 5000}, expect=201)
    url = f"/api/tasks/{t['id']}"
    assert api.call("PATCH", url, {"title": "x" * 201})[0] == 422
    assert api.call("PATCH", url, {"notes": "x" * 5001})[0] == 422
    api.call("PATCH", url, {"notes": None}, expect=200)
    # Estimado: de 1 minuto a 100 h
    for bad in (0, -5, 6001, "mucho"):
        assert api.call("PATCH", url, {"estimate_minutes": bad})[0] == 422, bad
    assert api.call("PATCH", url, {"estimate_minutes": 6000}, expect=200)[1]["estimate_minutes"] == 6000


def test_project_fields(api):
    api.login("projects@test.com")
    url = "/api/projects"
    assert api.call("POST", url, {"name": "x" * 81})[0] == 422
    assert api.call("POST", url, {"name": "p", "description": "x" * 201})[0] == 422
    assert api.call("POST", url, {"name": "p", "icon": "x" * 17})[0] == 422
    assert api.call("POST", url, {"name": "p", "color": "x" * 5000})[0] == 422
    _, p = api.call("POST", url, {"name": "x" * 80, "description": "x" * 200, "icon": "👨‍👩‍👧‍👦",
                                  "color": "#3498db"}, expect=201)
    assert api.call("PATCH", f"{url}/{p['id']}", {"name": "x" * 81})[0] == 422
    assert api.call("PATCH", f"{url}/{p['id']}", {"color": "red"})[0] == 422
    api.call("PATCH", f"{url}/{p['id']}", {"color": None}, expect=200)
    # El grupo es el id de un proyecto de la cuenta: otra cosa es 422, uno que no existe 404
    assert api.call("POST", url, {"name": "q", "parent_id": "grupo"})[0] == 422
    assert api.call("PATCH", f"{url}/{p['id']}", {"parent_id": 999999})[0] == 404


def test_session_note_and_mode(seeded):
    api = seeded["api"]
    pid = seeded["project"]["id"]
    s = log_time(api, pid, None, 60, note="x" * 200)
    assert api.call("PATCH", f"/api/pomodoro/{s['id']}", {"note": "x" * 201})[0] == 422
    start = utc_now() - timedelta(minutes=5)
    body = {"project_id": pid, "session_date": date.today().isoformat(), "started_at": start.isoformat(),
            "ended_at": (start + timedelta(minutes=5)).isoformat(), "duration_seconds": 300,
            "planned_seconds": 300, "source": "timer"}
    assert api.call("POST", "/api/pomodoro", {**body, "note": "x" * 201})[0] == 422
    assert api.call("POST", "/api/pomodoro", {**body, "mode": "x" * 5000})[0] == 422
    for mode in ("focus", "short_break", "long_break"):
        api.call("POST", "/api/pomodoro", {**body, "mode": mode}, expect=201)
    # El sessionId de pomodoro.js mide ~22; el tope deja margen
    assert api.call("POST", "/api/pomodoro", {**body, "idempotency_key": "x" * 65})[0] == 422
    api.call("POST", "/api/pomodoro", {**body, "idempotency_key": "x" * 64}, expect=201)


def test_habit_day(api):
    api.login("days@test.com")
    day = date.today().isoformat()
    assert api.call("POST", "/api/habits", {"date": day, "habits": {f"h{i}": True for i in range(101)}})[0] == 422
    assert api.call("POST", "/api/habits", {"date": day, "habits": {"x" * 41: True}})[0] == 422
    assert api.call("POST", "/api/habits", {"date": day, "habits": {"gym": "x" * 5000}})[0] == 422
    assert api.call("POST", "/api/habits", {"date": day, "habits": {"gym": {"a": 1}}})[0] == 422
    api.call("POST", "/api/habits", {"date": day, "habits": {f"h{i}": i % 2 == 0 for i in range(100)}}, expect=200)
    # Marcar un solo hábito: la clave con el mismo tope, y el día no pasa de 100
    assert api.call("PATCH", f"/api/habits/day/{day}", {"habit_key": "x" * 41, "done": True})[0] == 422
    assert api.call("PATCH", f"/api/habits/day/{day}", {"habit_key": "gym", "done": "x" * 5000})[0] == 422
    api.call("POST", "/api/habits/definitions", {"key": "nuevo", "label": "Nuevo"}, expect=201)
    assert api.call("PATCH", f"/api/habits/day/{day}", {"habit_key": "nuevo", "done": True})[0] == 422


def test_habit_time_rule(api):
    api.login("regla-tope@test.com")
    _, habit = api.call("POST", "/api/habits/definitions", {"key": "tesis", "label": "Tesis"}, expect=201)
    _, project = api.call("POST", "/api/projects", {"name": "Tesis"}, expect=201)
    url = f"/api/habits/definitions/{habit['id']}/time-rule"
    for minutes in (0, -5, 1441):
        assert api.call("PUT", url, {"minutes": minutes, "project_ids": [project["id"]]})[0] == 422
    assert api.call("PUT", url, {"minutes": 60})[0] == 422                       # no source
    assert api.call("PUT", url, {"minutes": 60, "project_ids": list(range(51))})[0] == 422
    assert api.call("PUT", url, {"minutes": 60, "tag_ids": list(range(51))})[0] == 422
    api.call("PUT", url, {"minutes": 1440, "project_ids": [project["id"]] * 2}, expect=200)
    today = date.today()
    far = today - timedelta(days=400)
    assert api.call("GET", f"/api/habits/time-progress?date_from={far}&date_to={today}")[0] == 422
    assert api.call("GET", f"/api/habits/time-progress?date_from={today}&date_to={far}")[0] == 422


def test_pause_length(api):
    api.login("pausas-tope@test.com")
    today = date.today()
    far = lambda n: str(today + timedelta(days=n))
    url = f"/api/habits/pauses?today={today}"
    assert api.call("POST", url, {"start_date": far(0), "end_date": far(365)})[0] == 422
    assert api.call("POST", url, {"start_date": "x" * 5000, "end_date": far(1)})[0] == 422
    api.call("POST", url, {"start_date": far(0), "end_date": far(29)}, expect=201)


def test_module_toggle(api):
    api.login("modulos-tope@test.com")
    # Solo los módulos de backend/modules.py, y solo un sí o un no
    assert api.call("PUT", "/api/auth/me/modules/" + "x" * 300, {"enabled": True})[0] == 404
    assert api.call("PUT", "/api/auth/me/modules/habits", {"enabled": "x" * 5000})[0] == 422
    api.call("PUT", "/api/auth/me/modules/habits", {"enabled": False}, expect=200)


def test_project_finance(api):
    from test_finance import maker_on
    api.login("topes@test.com")
    maker_on(api, "topes@test.com")
    _, p = api.call("POST", "/api/projects", {"name": "P"}, expect=201)
    url = f"/api/projects/{p['id']}/finance"
    for currency in ("MXN", "USD", "EUR", "CAD", "GBP", "COP", "ARS", "CLP", "PEN"):
        api.call("PUT", url, {"currency": currency}, expect=200)
    assert api.call("PUT", url, {"currency": "BTC"})[0] == 422
    assert api.call("PUT", url, {"currency": "usd"})[0] == 422
    assert api.call("PUT", url, {"hourly_rate_cents": -1})[0] == 422
    assert api.call("PUT", url, {"hourly_rate_cents": 1.5})[0] == 422, "cents are whole numbers"
    assert api.call("PUT", url, {"budget_cents": 100_000_000_001})[0] == 422
    api.call("PUT", url, {"budget_cents": 100_000_000_000}, expect=200)
    assert api.call("PUT", url, {"budget_minutes": 1_000_001})[0] == 422
    assert api.call("PUT", url, {"client_name": "x" * 121})[0] == 422
    api.call("PUT", url, {"client_name": "x" * 120}, expect=200)
    assert api.call("GET", "/api/projects/999999/finance")[0] == 404


def test_costs_and_categories(api):
    from test_finance import maker_on
    api.login("gastos-tope@test.com")
    maker_on(api, "gastos-tope@test.com")
    _, p = api.call("POST", "/api/projects", {"name": "P"}, expect=201)
    _, cats = api.call("GET", "/api/costs/categories", expect=200)
    cat = cats["categories"][0]["id"]
    ok = {"project_id": p["id"], "category_id": cat, "cost_date": date.today().isoformat(), "concept": "x"}
    assert api.call("POST", "/api/costs/categories", {"name": "x" * 41})[0] == 422
    api.call("POST", "/api/costs/categories", {"name": "x" * 40}, expect=201)
    assert api.call("POST", "/api/costs/categories", {"name": "y", "color": "rojo"})[0] == 422
    assert api.call("PATCH", f"/api/costs/categories/{cat}", {"order": -1})[0] == 422
    assert api.call("POST", "/api/costs", {**ok, "concept": "x" * 201})[0] == 422
    assert api.call("POST", "/api/costs", {**ok, "concept": ""})[0] == 422
    assert api.call("POST", "/api/costs", {**ok, "note": "x" * 501})[0] == 422
    assert api.call("POST", "/api/costs", {**ok, "quantity": 0})[0] == 422
    assert api.call("POST", "/api/costs", {**ok, "quantity": 1_000_001})[0] == 422
    assert api.call("POST", "/api/costs", {**ok, "unit_cost_cents": -1})[0] == 422
    assert api.call("POST", "/api/costs", {**ok, "unit_cost_cents": 100_000_000_001})[0] == 422
    assert api.call("POST", "/api/costs", {**ok, "cost_date": "ayer"})[0] == 422
    api.call("POST", "/api/costs", {**ok, "concept": "x" * 200, "note": "x" * 500, "quantity": 1_000_000,
                                    "unit_cost_cents": 100_000_000_000}, expect=201)


def test_work_calendar(api):
    api.login("calendario-tope@test.com")
    assert api.call("PUT", "/api/days/settings", {"timezone": "x" * 65})[0] == 422
    assert api.call("PUT", "/api/days/settings", {"timezone": "No/Existe"})[0] == 422
    assert api.call("PUT", "/api/days/settings", {"country": "MEX"})[0] == 422
    assert api.call("PUT", "/api/days/settings", {"country": "1X"})[0] == 422
    day = date.today().isoformat()
    assert api.call("POST", "/api/days", {"date": day, "name": "x" * 81})[0] == 422
    assert api.call("POST", "/api/days", {"date": day, "kind": "otro"})[0] == 422
    assert api.call("POST", "/api/days", {"date": "ayer"})[0] == 422
    api.call("POST", "/api/days", {"date": day, "name": "x" * 80}, expect=201)
    assert api.call("GET", "/api/days?year=1999")[0] == 422


def test_saved_report(api):
    api.login("reporte-tope@test.com")
    monday = date.today() - timedelta(days=date.today().weekday())
    assert api.call("POST", "/api/reports", {"kind": "anual", "period_start": monday.isoformat()})[0] == 422
    assert api.call("POST", "/api/reports", {"kind": "week", "period_start": "lunes"})[0] == 422
    assert api.call("POST", "/api/reports", {"kind": "week", "period_start": (monday + timedelta(days=2)).isoformat()})[0] == 422


def test_account_password_and_delete(api):
    api.login("tope-cuenta@test.com")
    assert api.call("POST", "/api/auth/me/password", {"current_password": conftest.PASSWORD, "new_password": "corta"})[0] == 422
    assert api.call("POST", "/api/auth/me/password", {"current_password": conftest.PASSWORD, "new_password": "x" * 129})[0] == 422
    assert api.call("POST", "/api/auth/me/delete", {"password": conftest.PASSWORD, "mode": "luego"})[0] == 422
    assert api.call("POST", "/api/auth/me/delete", {"password": conftest.PASSWORD, "mode": "now", "confirm": "x" * 21})[0] == 422


def test_project_kind_and_price(api):
    api.login("tipo-precio@test.com")
    api.call("PUT", "/api/auth/me/modules/maker", {"enabled": True})
    from backend.database import engine
    from backend.models import User, UserModule
    from sqlmodel import Session, select
    with Session(engine) as session:
        user = session.exec(select(User).where(User.email == "tipo-precio@test.com")).one()
        session.add(UserModule(user_id=user.id, module="maker", allowed=True, enabled=True))
        session.commit()
    _, p = api.call("POST", "/api/projects", {"name": "Con tipo"}, expect=201)
    assert api.call("PUT", f"/api/projects/{p['id']}/finance", {"kind": "otro"})[0] == 422
    assert api.call("PUT", f"/api/projects/{p['id']}/finance", {"price_cents": -1})[0] == 422
    assert api.call("PUT", f"/api/projects/{p['id']}/finance", {"price_cents": 10 ** 13})[0] == 422
    api.call("PUT", f"/api/projects/{p['id']}/finance", {"kind": "personal", "price_cents": 0}, expect=200)


def test_split_and_recurring_costs(api):
    from test_finance import maker_on
    api.login("topes-gastos@test.com")
    maker_on(api, "topes-gastos@test.com")
    _, p = api.call("POST", "/api/projects", {"name": "P"}, expect=201)
    _, cats = api.call("GET", "/api/costs/categories", expect=200)
    cat = cats["categories"][0]["id"]
    _, cost = api.call("POST", "/api/costs", {"project_id": p["id"], "category_id": cat, "cost_date": "2026-10-01",
                                              "concept": "x", "unit_cost_cents": 100}, expect=201)
    split = f"/api/costs/{cost['id']}/split"
    # Reparto: de 1 a 10 proyectos, cada parte de 1 a 10000 puntos base
    assert api.call("PUT", split, {"allocations": []})[0] == 422
    assert api.call("PUT", split, {"allocations": [{"project_id": i, "bp": 909} for i in range(11)]})[0] == 422
    assert api.call("PUT", split, {"allocations": [{"project_id": p["id"], "bp": 10001}]})[0] == 422
    assert api.call("PUT", split, {"allocations": [{"project_id": p["id"], "bp": 0}]})[0] == 422
    body = {"category_id": cat, "concept": "Hosting", "unit_cost_cents": 100, "frequency": "monthly",
            "start_date": "2026-10-01", "allocations": [{"project_id": p["id"], "bp": 10000}]}
    assert api.call("POST", "/api/costs/recurring", {**body, "concept": "x" * 201})[0] == 422
    assert api.call("POST", "/api/costs/recurring", {**body, "note": "x" * 501})[0] == 422
    assert api.call("POST", "/api/costs/recurring", {**body, "quantity": 0})[0] == 422
    assert api.call("POST", "/api/costs/recurring", {**body, "unit_cost_cents": 10 ** 12})[0] == 422
    assert api.call("POST", "/api/costs/recurring", {**body, "frequency": "daily"})[0] == 422
    assert api.call("POST", "/api/costs/recurring", {**body, "concept": "x" * 200}, expect=201)[0] == 201


def test_feedback_text(api):
    api.login("feedback-limits@test.com")
    url = "/api/feedback"
    assert api.call("POST", url, {"text": "x" * 2001})[0] == 422
    assert api.call("POST", url, {"text": "  " + "x" * 9 + "  "})[0] == 422   # 9 sin los espacios
    api.call("POST", url, {"text": "x" * 10}, expect=201)
    api.call("POST", url, {"text": "x" * 2000}, expect=201)


def test_personal_finance(api):
    from test_personal_finance import finance_on, tx
    finance_on(api, "finanzas-tope@test.com")
    cash = api.call("GET", "/api/finance/accounts", expect=200)[1]["accounts"][0]
    cat = api.call("GET", "/api/finance/categories", expect=200)[1]["categories"][0]
    acc = "/api/finance/accounts"
    assert api.call("POST", acc, {"name": "x" * 41})[0] == 422
    api.call("POST", acc, {"name": "x" * 40}, expect=201)
    for bad in ({"kind": "savings"}, {"currency": "BTC"}, {"last4": "12345"}, {"last4": "12a4"},
                {"last4": "4111111111111111"}, {"icon": "<svg>"}, {"color": "verde"},
                {"opening_balance_cents": 100_000_000_001}, {"credit_limit_cents": -1},
                {"statement_day": 0}, {"due_day": 32}, {"kind": "loan", "debt_type": "x"},
                {"kind": "loan", "loan_months": 601}, {"kind": "loan", "loan_payment_cents": 0}):
        assert api.call("POST", acc, {"name": "y", **bad})[0] == 422, bad
    assert api.call("PATCH", f"{acc}/{cash['id']}", {"order": -1})[0] == 422
    assert api.call("PATCH", f"{acc}/{cash['id']}", {"name": None})[0] == 422

    cats = "/api/finance/categories"
    assert api.call("POST", cats, {"name": "x" * 41})[0] == 422
    assert api.call("POST", cats, {"name": "y", "color": "rojo"})[0] == 422
    assert api.call("POST", cats, {"name": "y", "kind": "transfer"})[0] == 422
    assert api.call("POST", cats, {"name": "y", "icon": "skull"})[0] == 422
    assert api.call("PUT", f"{cats}/order", {"kind": "expense", "ids": []})[0] == 422
    assert api.call("PUT", f"{cats}/order", {"kind": "expense", "ids": list(range(1, 202))})[0] == 422
    assert api.call("PUT", f"{cats}/order", {"kind": "transfer", "ids": [cat["id"]]})[0] == 422
    assert api.call("PATCH", f"{acc}/{cash['id']}", {"opening_date": "ayer"})[0] == 422
    for bad in ({"cut_date": "2026-01-05", "pay_no_interest_cents": -1},
                {"cut_date": "2026-01-05", "pay_no_interest_cents": 100_000_000_001}, {"pay_no_interest_cents": 5}):
        assert api.call("PUT", f"{acc}/{cash['id']}/statement", bad)[0] == 422, bad

    txs = "/api/finance/transactions"
    ok = tx(cash, 100, "ok", cat)
    api.call("POST", txs, ok, expect=201)
    for bad in ({"concept": "x" * 201}, {"concept": ""}, {"note": "x" * 501}, {"amount_cents": -1},
                {"amount_cents": 1.5}, {"amount_cents": 100_000_000_001}, {"kind": "refund"}):
        assert api.call("POST", txs, {**ok, **bad})[0] == 422, bad
    api.call("POST", txs, {**ok, "amount_cents": 100_000_000_000, "note": "x" * 500}, expect=201)
    assert api.call("POST", txs, {**ok, "interest_cents": -1})[0] == 422
    assert api.call("POST", txs, {**ok, "interest_cents": 100_000_000_001})[0] == 422
    assert api.call("POST", txs, {**ok, "charges_cents": -1})[0] == 422
    _, loan = api.call("POST", acc, {"name": "Préstamo tope", "kind": "loan"}, expect=201)
    row = {"number": 1, "due_date": "2030-01-01", "payment_cents": 2, "principal_cents": 1, "interest_cents": 1}
    assert api.call("PUT", f"{acc}/{loan['id']}/loan-schedule", {"rows": [row] * 601})[0] == 422
    for bad in ({"number": 0}, {"payment_cents": -1}, {"balance_cents": 100_000_000_001}, {"due_date": "x"},
                {"charges_cents": -1}):
        assert api.call("PUT", f"{acc}/{loan['id']}/loan-schedule", {"rows": [{**row, **bad}]})[0] == 422, bad
    assert api.call("POST", f"{txs}/import", {"rows": []})[0] == 422
    assert api.call("POST", f"{txs}/import", {"rows": [ok] * 5001})[0] == 422

    rec = {"account_id": cash["id"], "category_id": cat["id"], "concept": "Renta", "amount_cents": 100,
           "start_date": "2030-01-01"}
    for bad in ({"frequency": "weekly"}, {"kind": "transfer"}, {"concept": "x" * 201}, {"amount_cents": 0},
                {"frequency": "semimonthly", "first_day": 32, "second_day": 15},
                {"frequency": "semimonthly", "first_day": 0, "second_day": 15}):
        assert api.call("POST", "/api/finance/recurring", {**rec, **bad})[0] == 422, bad
    assert api.call("PUT", "/api/finance/settings", {"period": "x" * 5000})[0] == 422
    part = {"category_id": cat["id"], "amount_cents": 1}
    assert api.call("POST", txs, {**ok, "category_id": None, "amount_cents": 21, "splits": [part] * 21})[0] == 422
    assert api.call("POST", txs, {**ok, "category_id": None, "splits": [{**part, "amount_cents": 0}] * 2})[0] == 422
    for bad in ({"name": "x" * 61}, {"name": ""}, {"percent_bp": -1}, {"percent_bp": 10_001}):
        assert api.call("POST", "/api/finance/budget/groups", {"name": "Grupo", **bad})[0] == 422, bad
    assert api.call("POST", "/api/finance/budget/template", {"template": "x" * 5000})[0] == 422
    _, group = api.call("POST", "/api/finance/budget/groups", {"name": "Grupo"}, expect=201)
    line = {"group_id": group["id"], "name": "Renta"}
    for bad in ({"name": "x" * 81}, {"amount_cents": -1}, {"amount_cents": 10 ** 13}, {"note": "x" * 201},
                {"kind": "transfer"}):
        assert api.call("POST", "/api/finance/budget/items", {**line, **bad})[0] == 422, bad
    # El plan de pagos: un monto con tope y un mes de verdad
    _, row = api.call("POST", "/api/finance/budget/items", line, expect=201)
    plan_url = f"/api/finance/budget/plan/items/{row['id']}"
    month = api.call("GET", "/api/finance/budget/plan", expect=200)[1]["month"]
    for bad in ({"amount_cents": -1}, {"amount_cents": 10 ** 13}, {"month": "x" * 5000}, {"included": "x" * 5000}):
        assert api.call("PUT", plan_url, {"month": month, "included": True, **bad})[0] == 422, bad
    for bad in ({"months": 0}, {"months": 49}, {"months": 3, "concept": "x" * 201}, {"months": 3, "total_cents": 0},
                {"months": 3, "bank_cut": "2030-01-01", "bank_part": 0},
                {"months": 3, "bank_cut": "2030-01-01", "bank_part": 49},
                {"months": 3, "bank_cut": "2030-01-01", "bank_part": 1, "bank_monthly_cents": -1},
                {"months": 3, "bank_cut": "2030-01-01", "bank_part": 1, "bank_pending_cents": 10 ** 13}):
        assert api.call("POST", "/api/finance/installments", {"account_id": cash["id"], "purchase_date": "2030-01-01",
                                                               "concept": "x", "total_cents": 100, **bad})[0] == 422, bad
    # El rendimiento: tasa de 0 a 100 %, tope positivo, base 365 o 360
    rate = {"from_date": "2020-01-01", "rate_bp": 1500}
    api.call("PUT", f"{acc}/{cash['id']}/yield-rates", rate, expect=200)
    for bad in ({"rate_bp": -1}, {"rate_bp": 10_001}, {"cap_cents": 0}, {"cap_cents": 10 ** 13}, {"day_basis": 366}):
        assert api.call("PUT", f"{acc}/{cash['id']}/yield-rates", {**rate, **bad})[0] == 422, bad
    for bad in ({"amount_cents": 0}, {"amount_cents": 10 ** 13}):
        assert api.call("POST", f"{acc}/{cash['id']}/yield", bad)[0] == 422, bad
    assert api.call("POST", acc, {"name": "Suelto", "parent_id": "uno"})[0] == 422
    term = {"account_id": cash["id"], "principal_cents": 100, "start_date": "2030-01-01", "days": 28, "rate_bp": 1100}
    api.call("POST", "/api/finance/terms", term, expect=201)
    for bad in ({"concept": "x" * 81}, {"concept": ""}, {"principal_cents": 0}, {"principal_cents": 10 ** 13},
                {"days": 0}, {"days": 3651}, {"rate_bp": -1}, {"rate_bp": 10_001}, {"day_basis": 100},
                {"on_maturity": "x" * 5000}):
        assert api.call("POST", "/api/finance/terms", {**term, **bad})[0] == 422, bad
    api.call("POST", "/api/finance/notes", {"title": "x" * 80, "body": "y" * 10_000}, expect=201)
    for bad in ({"title": "x" * 81}, {"title": ""}, {"body": "y" * 10_001}):
        assert api.call("POST", "/api/finance/notes", {"title": "Nota", **bad})[0] == 422, bad
