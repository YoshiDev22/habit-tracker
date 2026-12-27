"""AI assistants (BACKLOG 55, phase 1): their keys, /mcp and what each permission can read."""
import json
from datetime import timedelta

from sqlmodel import Session, select

from backend import api_keys, ratelimit
from backend.assistant_tools import DATA_NOTICE
from backend.database import engine
from backend.models import ApiKey, SecurityEvent, User, UserModule, utc_now_naive
from conftest import PASSWORD, client_today, log_time

KEYS = "/api/assistants/keys"
ALL = ["tasks", "time", "habits", "metrics"]
MODERN = "2026-07-28"
META = "io.modelcontextprotocol/"


def user_id(email):
    with Session(engine) as session:
        return session.exec(select(User).where(User.email == email)).one().id


def assistants_on(api, email="yoshi@test.com"):
    with Session(engine) as session:
        session.add(UserModule(user_id=user_id(email), module="assistants", allowed=True, enabled=True))
        session.commit()
    return api


def new_key(api, permissions=ALL, **extra):
    _, row = api.call("POST", KEYS, {"name": "Claude Code", "permissions": list(permissions), **extra}, expect=201)
    return row


def rpc(client, key, method, params=None, headers=None, rpc_id=1):
    """A request the way the older clients make it: no version anywhere."""
    body = {"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params or {}}
    return client.post("/mcp", json=body, headers={"Authorization": f"Bearer {key}", **(headers or {})})


def modern(client, key, method, params=None, headers=None, version=MODERN):
    params = {**(params or {}), "_meta": {META + "protocolVersion": version, META + "clientCapabilities": {}}}
    sent = {"MCP-Protocol-Version": version, "Mcp-Method": method}
    if "name" in params:
        sent["Mcp-Name"] = params["name"]
    return rpc(client, key, method, params, {**sent, **(headers or {})})


def ask(client, key, tool, **arguments):
    """The data of a tool's answer."""
    response = rpc(client, key, "tools/call", {"name": tool, "arguments": arguments})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["isError"] is False, result
    answer = json.loads(result["content"][0]["text"])
    assert answer["notice"] == DATA_NOTICE and answer["today"]
    return answer["data"]


def refused(client, key, tool, **arguments):
    result = rpc(client, key, "tools/call", {"name": tool, "arguments": arguments}).json()["result"]
    assert result["isError"] is True
    return result["content"][0]["text"]


def tools_of(client, key):
    return [t["name"] for t in rpc(client, key, "tools/list").json()["result"]["tools"]]


def events(kind):
    with Session(engine) as session:
        return session.exec(select(SecurityEvent).where(SecurityEvent.kind == kind)).all()


# ---------- The keys ----------

def test_a_key_is_shown_once_and_only_its_hash_is_stored(seeded):
    api = assistants_on(seeded["api"])
    created = new_key(api, ["time", "tasks"])
    key = created["key"]
    assert key.startswith("ht_") and len(key) > 40 and created["key_start"] == key[:9]
    assert created["permissions"] == ["tasks", "time"] and created["state"] == "active"

    _, listed = api.call("GET", KEYS, expect=200)
    assert [k["id"] for k in listed["keys"]] == [created["id"]] and listed["max_active"] == 5
    assert "key" not in listed["keys"][0] and key not in json.dumps(listed)

    # Not in the database, nor in the download, which does not carry the hash either
    engine.dispose()
    from conftest import DB_PATH
    assert key.encode() not in DB_PATH.read_bytes()
    _, export = api.call("GET", "/api/auth/me/export", expect=200)
    row = export["tables"]["api_keys"][0]
    assert row["name"] == "Claude Code" and "key_hash" not in row
    assert api_keys.hash_key(key) not in json.dumps(export) and key not in json.dumps(export)


def test_a_key_lasts_90_days_unless_asked(seeded):
    api = assistants_on(seeded["api"])
    with Session(engine) as session:
        for days, extra in ((90, {}), (30, {"days": 30}), (365, {"days": 365})):
            row = session.get(ApiKey, new_key(api, **extra)["id"])
            assert row.expires_at - row.created_at == timedelta(days=days)


def test_five_working_keys_at_most(seeded):
    api = assistants_on(seeded["api"])
    first = [new_key(api) for _ in range(5)][0]
    status, body = api.call("POST", KEYS, {"name": "Otra", "permissions": ["tasks"]})
    assert status == 409 and "Revoca una" in body["detail"]
    # A revoked one no longer counts, and stays in the list, last
    assert api.call("DELETE", f"{KEYS}/{first['id']}", expect=200)[1]["state"] == "revoked"
    new_key(api)
    keys = api.call("GET", KEYS, expect=200)[1]["keys"]
    assert len(keys) == 6 and keys[-1]["id"] == first["id"] and keys[-1]["revoked_at"]


def test_what_stopped_working_leaves_the_list_after_30_days(seeded):
    api = assistants_on(seeded["api"])
    revoked, expired, alive = new_key(api), new_key(api), new_key(api)
    with Session(engine) as session:
        long_ago = utc_now_naive() - timedelta(days=31)
        session.get(ApiKey, revoked["id"]).revoked_at = long_ago
        session.get(ApiKey, expired["id"]).expires_at = long_ago
        session.commit()
    assert [k["id"] for k in api.call("GET", KEYS, expect=200)[1]["keys"]] == [alive["id"]]


def test_the_module_needs_access_and_to_be_on(seeded, client):
    api = seeded["api"]
    assert api.call("GET", KEYS)[0] == 403
    assert api.call("POST", KEYS, {"name": "x", "permissions": ["tasks"]})[0] == 403
    assert api.call("PUT", "/api/auth/me/modules/assistants", {"enabled": True})[0] == 403
    assistants_on(api)
    created = new_key(api)
    assert rpc(client, created["key"], "ping").status_code == 200
    # Off, no key answers; the key is still there when it comes back
    api.call("PUT", "/api/auth/me/modules/assistants", {"enabled": False}, expect=200)
    response = rpc(client, created["key"], "tools/list")
    assert response.status_code == 403 and "Módulos" in response.json()["detail"]
    api.call("PUT", "/api/auth/me/modules/assistants", {"enabled": True}, expect=200)
    assert rpc(client, created["key"], "ping").status_code == 200
    # And revoking never depends on it
    api.call("PUT", "/api/auth/me/modules/assistants", {"enabled": False}, expect=200)
    api.call("DELETE", f"{KEYS}/{created['id']}", expect=200)


# ---------- The door ----------

def test_only_a_working_key_opens_mcp(seeded, client):
    api = assistants_on(seeded["api"])
    created = new_key(api)
    key = created["key"]
    assert rpc(client, key, "ping").status_code == 200
    body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    assert client.post("/mcp", json=body).status_code == 401
    # Never in the address, and the session's token is not a key
    assert client.post(f"/mcp?key={key}&access_token={key}", json=body).status_code == 401
    assert rpc(client, api.token, "ping").status_code == 401
    assert rpc(client, "ht_" + "x" * 43, "ping").status_code == 401
    assert client.post("/mcp", json=body, headers={"Authorization": f"Basic {key}"}).status_code == 401
    # Nor is the key a session
    for path in ("/api/tasks", "/api/auth/me", KEYS, "/api/finance/accounts"):
        assert client.get(path, headers={"Authorization": f"Bearer {key}"}).status_code == 401, path

    api.call("DELETE", f"{KEYS}/{created['id']}", expect=200)
    response = rpc(client, key, "ping")
    assert response.status_code == 401 and response.headers["www-authenticate"] == "Bearer"
    assert [e.user_id for e in events("key_revoked")] == [user_id("yoshi@test.com")]
    assert sum(e.count for e in events("key_invalid")) == 5


def test_an_expired_key_stops(seeded, client):
    created = new_key(assistants_on(seeded["api"]))
    with Session(engine) as session:
        session.get(ApiKey, created["id"]).expires_at = utc_now_naive() - timedelta(seconds=1)
        session.commit()
    assert rpc(client, created["key"], "ping").status_code == 401
    assert seeded["api"].call("GET", KEYS, expect=200)[1]["keys"][0]["state"] == "expired"


def test_closing_the_other_sessions_closes_the_assistants(seeded, client):
    api = assistants_on(seeded["api"])
    created = new_key(api)
    body = {"current_password": PASSWORD, "new_password": "otra-secreta", "logout_others": False}
    _, token = api.call("POST", "/api/auth/me/password", body, expect=200)
    api.token = token["access_token"]
    assert rpc(client, created["key"], "ping").status_code == 200
    body = {"current_password": "otra-secreta", "new_password": PASSWORD, "logout_others": True}
    api.token = api.call("POST", "/api/auth/me/password", body, expect=200)[1]["access_token"]
    assert rpc(client, created["key"], "ping").status_code == 401
    assert api.call("GET", KEYS, expect=200)[1]["keys"][0]["state"] == "revoked"


def test_an_account_out_of_service_does_not_answer(seeded, client):
    api = assistants_on(seeded["api"])
    key = new_key(api)["key"]
    uid = user_id("yoshi@test.com")
    for field, value, back in (("is_active", False, True), ("delete_after", utc_now_naive() + timedelta(days=30), None)):
        with Session(engine) as session:
            setattr(session.get(User, uid), field, value)
            session.commit()
        assert rpc(client, key, "ping").status_code == 401, field
        with Session(engine) as session:
            setattr(session.get(User, uid), field, back)
            session.commit()
        assert rpc(client, key, "ping").status_code == 200, field
    # Deleting the account deletes its keys
    api.call("POST", "/api/auth/me/delete", {"password": PASSWORD, "mode": "now", "confirm": "BORRAR"}, expect=204)
    assert rpc(client, key, "ping").status_code == 401
    with Session(engine) as session:
        assert session.exec(select(ApiKey)).all() == []


def test_a_web_page_cannot_use_it(seeded, client):
    key = new_key(assistants_on(seeded["api"]))["key"]
    for origin in ("https://evil.example", "http://testserver", "null"):
        assert rpc(client, key, "ping", headers={"Origin": origin}).status_code == 403, origin
    auth = {"Authorization": f"Bearer {key}"}
    assert client.get("/mcp", headers=auth).status_code == 405
    assert client.delete("/mcp", headers=auth).status_code == 405


def test_limits_per_key_and_for_rejected_keys(seeded, client, monkeypatch):
    api = assistants_on(seeded["api"])
    monkeypatch.setattr(ratelimit.key_requests, "limit", 3)
    monkeypatch.setattr(ratelimit.failed_keys, "limit", 2)
    one, two = new_key(api)["key"], new_key(api)["key"]
    assert [rpc(client, one, "ping").status_code for _ in range(4)] == [200, 200, 200, 429]
    assert int(rpc(client, one, "ping").headers["retry-after"]) >= 1
    assert events("key_limit")[0].count == 2
    assert [rpc(client, "ht_mala", "ping").status_code for _ in range(3)] == [401, 401, 429]
    # The other key, from the same address, goes on
    assert rpc(client, two, "ping").status_code == 200


def test_last_use_is_noted_once_a_minute(seeded, client):
    api = assistants_on(seeded["api"])
    created = new_key(api)
    assert created["last_used_at"] is None
    rpc(client, created["key"], "ping")
    first = api.call("GET", KEYS, expect=200)[1]["keys"][0]["last_used_at"]
    rpc(client, created["key"], "ping")
    assert first and api.call("GET", KEYS, expect=200)[1]["keys"][0]["last_used_at"] == first


# ---------- The protocol ----------

def test_the_older_handshake(seeded, client):
    key = new_key(assistants_on(seeded["api"]), ["tasks"])["key"]
    for asked, given in (("2025-06-18", "2025-06-18"), ("2025-11-25", "2025-11-25"), ("2024-11-05", "2025-11-25")):
        result = rpc(client, key, "initialize", {"protocolVersion": asked, "capabilities": {},
                                                 "clientInfo": {"name": "x", "version": "1"}}).json()["result"]
        assert result["protocolVersion"] == given and result["capabilities"] == {"tools": {}}
        assert result["serverInfo"]["name"] == "habit-tracker" and "datos" in result["instructions"]
    response = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                           headers={"Authorization": f"Bearer {key}"})
    assert response.status_code == 202 and response.content == b""
    result = rpc(client, key, "tools/list", headers={"MCP-Protocol-Version": "2025-11-25"}).json()["result"]
    assert [t["name"] for t in result["tools"]] == ["list_projects", "list_tasks", "get_task"]
    assert "resultType" not in result
    for tool in result["tools"]:
        assert tool["annotations"]["readOnlyHint"] is True and tool["inputSchema"]["type"] == "object"
        assert tool["inputSchema"]["additionalProperties"] is False
    response = rpc(client, key, "resources/list")
    assert response.status_code == 200 and response.json()["error"]["code"] == -32601


def test_the_current_revision(seeded, client):
    key = new_key(assistants_on(seeded["api"]), ["tasks"])["key"]
    result = modern(client, key, "server/discover").json()["result"]
    assert MODERN in result["supportedVersions"] and result["resultType"] == "complete"
    assert result["_meta"][META + "serverInfo"]["name"] == "habit-tracker"
    result = modern(client, key, "tools/list").json()["result"]
    assert len(result["tools"]) == 3 and result["cacheScope"] == "private" and result["ttlMs"] > 0
    call = {"name": "list_tasks", "arguments": {}}
    response = modern(client, key, "tools/call", call)
    assert response.json()["result"]["resultType"] == "complete"
    assert response.headers["cache-control"] == "no-store"
    # The name may come wrapped in base64
    wrapped = {"Mcp-Name": "=?base64?bGlzdF90YXNrcw==?="}
    assert modern(client, key, "tools/call", call, wrapped).status_code == 200

    def error(response, status):
        assert response.status_code == status, response.text
        return response.json()["error"]["code"]
    for bad in ({"Mcp-Method": "tools/list"}, {"Mcp-Name": "get_task"}, {"Mcp-Name": "=?base64?%%?="},
                {"MCP-Protocol-Version": "2025-11-25"}):
        assert error(modern(client, key, "tools/call", call, bad), 400) == -32020, bad
    assert error(rpc(client, key, "tools/list", headers={"MCP-Protocol-Version": MODERN}), 400) == -32020
    response = modern(client, key, "tools/list", version="2030-01-01")
    assert error(response, 400) == -32022
    assert response.json()["error"]["data"] == {"supported": [MODERN, "2025-11-25", "2025-06-18"],
                                                 "requested": "2030-01-01"}
    assert error(modern(client, key, "ping"), 404) == -32601


def test_broken_messages(seeded, client):
    key = new_key(assistants_on(seeded["api"]))["key"]
    auth = {"Authorization": f"Bearer {key}"}

    def code(content):
        response = client.post("/mcp", content=content, headers=auth)
        assert response.status_code == 400, content[:60]
        return response.json()["error"]["code"]
    assert code(b"{") == -32700 and code(b"\xff\xfe") == -32700 and code(b"[" * 60000) == -32700
    for body in (b"[]", b"3", b'{"id": 1, "method": "ping"}', b'{"jsonrpc": "2.0", "id": 1}',
                 b'{"jsonrpc": "2.0", "id": null, "method": "ping"}', b'{"jsonrpc": "2.0", "id": {}, "method": "ping"}'):
        assert code(body) == -32600, body
    assert code(b'{"jsonrpc": "2.0", "id": 1, "method": "ping", "params": [1]}') == -32602
    assert rpc(client, key, "tools/call", {"name": "list_tasks", "arguments": [1]}).json()["error"]["code"] == -32602
    assert rpc(client, key, "tools/call", {"name": "borrar_todo"}).json()["error"]["code"] == -32602
    assert rpc(client, key, "tools/call", {}).json()["error"]["code"] == -32602
    assert client.post("/mcp", content=b" " * (64 * 1024 + 1), headers=auth).status_code == 413


# ---------- What can be read ----------

def test_each_permission_reads_its_own(seeded, client):
    api = assistants_on(seeded["api"])
    expected = {
        "tasks": ["list_projects", "list_tasks", "get_task"],
        "time": ["list_projects", "get_time_summary", "list_time"],
        "habits": ["get_habits"],
        "metrics": ["get_metrics"],
    }
    day = client_today().isoformat()
    for permission, tools in expected.items():
        created = new_key(api, [permission])
        assert tools_of(client, created["key"]) == tools
        for other in {t for names in expected.values() for t in names} - set(tools):
            response = rpc(client, created["key"], "tools/call",
                           {"name": other, "arguments": {"date_from": day, "date_to": day}})
            assert response.json()["error"]["code"] == -32602, (permission, other)
        api.call("DELETE", f"{KEYS}/{created['id']}", expect=200)
    # With the Hábitos module off, nobody reads them
    key = new_key(api)["key"]
    assert "get_habits" in tools_of(client, key)
    api.call("PUT", "/api/auth/me/modules/habits", {"enabled": False}, expect=200)
    assert "get_habits" not in tools_of(client, key)


def test_tasks(seeded, client):
    api = assistants_on(seeded["api"])
    key = new_key(api, ["tasks"])["key"]
    pending = seeded["tasks"]["Revisión de idea para cambiar a kanban"]
    _, tag = api.call("POST", "/api/tags", {"name": "ideas"}, expect=201)
    api.call("PATCH", f"/api/tasks/{pending['id']}",
             {"notes": "Ver ejemplos", "tag_ids": [tag["id"]], "estimate_minutes": 90}, expect=200)
    api.call("POST", f"/api/tasks/{pending['id']}/checklist", {"text": "Buscar"}, expect=201)

    data = ask(client, key, "list_tasks")
    assert [t["title"] for t in data["tasks"]] == [pending["title"]] and data["more"] is False
    task = data["tasks"][0]
    assert task["project"] == "Habit Tracker" and task["tags"] == ["ideas"] and task["estimate_minutes"] == 90
    assert task["has_notes"] is True and "notes" not in task and task["status"] == "todo" and task["board"]
    one = ask(client, key, "get_task", task_id=pending["id"])
    assert one["notes"] == "Ver ejemplos" and one["checklist"] == [{"text": "Buscar", "done": False}]

    assert len(ask(client, key, "list_tasks", include_done=True)["tasks"]) == 5
    page = ask(client, key, "list_tasks", include_done=True, limit=2)
    assert len(page["tasks"]) == 2 and page["more"] is True
    today = client_today().isoformat()
    assert len(ask(client, key, "list_tasks", completed_from=today, completed_to=today)["tasks"]) == 4
    found = ask(client, key, "list_tasks", include_done=True, search="POMODOROS")["tasks"]
    assert len(found) == 2 and ask(client, key, "list_tasks", search="%")["tasks"] == []

    # A group includes its projects
    _, group = api.call("POST", "/api/projects", {"name": "Grupo"}, expect=201)
    api.call("PATCH", f"/api/projects/{seeded['project']['id']}", {"parent_id": group["id"]}, expect=200)
    assert len(ask(client, key, "list_tasks", project_id=group["id"])["tasks"]) == 1
    projects = {p["name"]: p for p in ask(client, key, "list_projects")["projects"]}
    assert projects["Grupo"]["is_group"] and projects["Habit Tracker"]["group"] == "Grupo"
    assert "Archivado" not in projects
    assert "Archivado" in {p["name"] for p in ask(client, key, "list_projects", include_archived=True)["projects"]}


def test_time(seeded, client):
    api = assistants_on(seeded["api"])
    key = new_key(api, ["time"])["key"]
    from datetime import date
    today = date.today()
    period = {"date_from": (today - timedelta(days=2)).isoformat(), "date_to": today.isoformat()}
    _, loose = api.call("POST", "/api/projects", {"name": "Otro"}, expect=201)
    log_time(api, loose["id"], None, 1800, note="Leer")
    log_time(api, loose["id"], None, 600, mode="short_break")

    summary = ask(client, key, "get_time_summary", **period)
    assert summary["total_minutes"] == 417 + 30
    assert summary["by_project"] == [{"project": "Habit Tracker", "minutes": 417}, {"project": "Otro", "minutes": 30}]
    assert summary["by_day"] == [{"date": today.isoformat(), "minutes": 447}] and summary["unconfirmed_minutes"] == 0
    assert ask(client, key, "get_time_summary", project_id=loose["id"], **period)["total_minutes"] == 30
    rows = ask(client, key, "list_time", project_id=loose["id"], **period)
    assert len(rows["sessions"]) == 1 and rows["more"] is False
    row = rows["sessions"][0]
    assert row["minutes"] == 30 and row["note"] == "Leer" and row["project"] == "Otro" and row["task"] is None
    assert len(row["start"]) == 5 and "unconfirmed" not in row
    assert ask(client, key, "list_time", limit=1, **period)["more"] is True
    assert "92 días" in refused(client, key, "list_time", date_from="2026-01-01", date_to="2026-12-01")


def test_habits_and_metrics(seeded, client):
    api = assistants_on(seeded["api"])
    key = new_key(api, ["habits", "metrics"])["key"]
    today = client_today()
    api.call("POST", "/api/habits/definitions", {"key": "leer", "label": "Leer"}, expect=201)
    yesterday = (today - timedelta(days=1)).isoformat()
    api.call("PATCH", f"/api/habits/day/{yesterday}", {"habit_key": "leer", "done": True}, expect=200)
    api.call("PUT", f"/api/habits/notes/{yesterday}/leer", {"text": "Un capítulo privado"}, expect=200)
    period = {"date_from": (today - timedelta(days=6)).isoformat(), "date_to": today.isoformat()}

    data = ask(client, key, "get_habits", **period)
    assert [h["name"] for h in data["habits"]] == ["Leer"] and data["streak"] == 1
    assert data["habits"][0]["dates_done"] == [yesterday] and "privado" not in json.dumps(data)

    data = ask(client, key, "get_metrics", **period)
    from datetime import date
    _, same = api.call("GET", f"/api/metrics?date_from={period['date_from']}&date_to={period['date_to']}&today={date.today()}",
                       expect=200)
    assert data["total_seconds"] == same["total_seconds"] == 417 * 60
    assert "color" not in json.dumps(data)


def test_wrong_arguments_come_back_as_an_answer(seeded, client):
    key = new_key(assistants_on(seeded["api"]))["key"]
    assert "date_from" in refused(client, key, "get_metrics")
    assert "posterior" in refused(client, key, "get_habits", date_from="2026-02-02", date_to="2026-02-01")
    assert "limit" in refused(client, key, "list_tasks", limit=101)
    assert "inventado" in refused(client, key, "list_tasks", inventado=1)
    assert "no existe" in refused(client, key, "get_task", task_id=999999)
    assert "no existe" in refused(client, key, "list_tasks", project_id=999999)


def test_nothing_of_money_nor_of_the_account(seeded, client):
    """The whole answer of every tool, with Costos and Finanzas in use."""
    from test_finance import maker_on
    from test_personal_finance import finance_on, tx
    api = assistants_on(seeded["api"])
    maker_on(api, "yoshi@test.com")
    finance_on(api, "yoshi@test.com")
    day = client_today().isoformat()
    project = seeded["project"]["id"]
    api.call("PUT", f"/api/projects/{project}/finance", {"client_name": "Clientazo", "hourly_rate_cents": 98765},
             expect=200)
    category = api.call("GET", "/api/costs/categories", expect=200)[1]["categories"][0]["id"]
    api.call("POST", "/api/costs", {"project_id": project, "category_id": category, "cost_date": day,
                                    "concept": "Filamento", "unit_cost_cents": 98765}, expect=201)
    account = api.call("GET", "/api/finance/accounts", expect=200)[1]["accounts"][0]
    spent = api.call("GET", "/api/finance/categories", expect=200)[1]["categories"][0]
    api.call("POST", "/api/finance/transactions", tx(account, 98765, "Tacos", spent), expect=201)

    key = new_key(api)["key"]
    period = {"date_from": day, "date_to": day}
    asked = {"list_projects": {}, "list_tasks": {"include_done": True}, "get_time_summary": period, "list_time": period,
             "get_task": {"task_id": seeded["tasks"]["Corrección de Pomodoros"]["id"]}, "get_habits": period,
             "get_metrics": period}
    assert set(asked) == set(tools_of(client, key))
    everything = json.dumps([ask(client, key, tool, **args) for tool, args in asked.items()], ensure_ascii=False)
    for secret in ("Clientazo", "98765", "987.65", "Filamento", "Tacos", "cents", "yoshi@test.com", "Yoshi", "Ajeno", "Tarea ajena"):
        assert secret not in everything, secret
