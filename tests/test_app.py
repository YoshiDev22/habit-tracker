"""La app en sí: rutas públicas, archivos servidos y lo que NO debe servir."""


def test_public_routes(api):
    s, body = api.call("GET", "/api/health")
    assert s == 200 and body == {"status": "healthy"}
    s, body = api.call("GET", "/api/version")
    assert s == 200 and body["version"]
    assert api.call("GET", "/health")[0] == 404


def test_frontend_files_are_served(client):
    for path in ["/", "/index.html", "/styles.css", "/script.js", "/habits.js", "/projects.js",
                 "/board.js", "/pomodoro.js", "/reports.js", "/project-overview.js", "/costs.js", "/notifications.js", "/workdays.js", "/settings.js", "/saved-reports.js", "/account.js", "/drilldown.js", "/core.js", "/manifest.webmanifest",
                 "/finance", "/finance.css", "/finance-icons.js", "/finance-app.js", "/finance-entry.js",
                 "/board-arrange.js", "/finance-settings.js", "/finance-accounts.js", "/finance-import.js", "/finance-data.js", "/finance-budget.js", "/finance-news.js", "/finance-search.js", "/finance-debts.js", "/finance-loans.js", "/finance-plan.js",
                 "/icons/icon-192.png", "/icons/icon-512.png", "/icons/apple-touch-icon.png",
                 "/favicon.ico"]:
        assert client.get(path).status_code == 200, path
    assert client.get("/manifest.webmanifest").headers["content-type"].startswith("application/manifest+json")
    assert client.get("/icons/icon-192.png").content[:8] == b"\x89PNG\r\n\x1a\n"


def test_frontend_is_revalidated_after_a_deploy(client):
    # Sin cabecera, el navegador (o Cloudflare) mezclaba board.js viejo con settings.js
    # nuevo y la app no arrancaba. "no-cache" obliga a preguntar antes de usar la copia.
    for path in ["/", "/index.html", "/styles.css", "/board.js", "/settings.js", "/manifest.webmanifest"]:
        response = client.get(path)
        assert response.headers.get("cache-control") == "no-cache", path
        etag = response.headers.get("etag")
        assert etag and client.get(path, headers={"If-None-Match": etag}).status_code == 304, path


def test_nothing_else_from_the_repo_is_served(client):
    # La app solo sirve lo que tiene ruta: ni el .env, ni la base, ni el código
    for path in ["/backend/.env", "/habits.db", "/.git/config", "/CLAUDE.md", "/backend/main.py",
                 "/requirements.txt", "/VERSION", "/icons/nope.png", "/icons/..%2Fbackend%2F.env",
                 "/icons/%2e%2e%2fVERSION", "/finance/../backend/.env", "/finance.html.bak"]:
        response = client.get(path)
        assert response.status_code == 404, path
        assert b"SECRET" not in response.content
    # Los archivos de Finanzas se registran en un bucle: ningún parámetro elige el archivo
    for path in ["/finance.css?_file=backend/.env", "/finance-app.js?filename=VERSION&_name=CLAUDE.md"]:
        assert client.get(path).content == client.get(path.split("?")[0]).content, path


def test_no_cors_for_other_sites(client):
    response = client.get("/api/version", headers={"Origin": "https://evil.example"})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_api_requires_a_token(api):
    for path in ["/api/tasks", "/api/boards", "/api/habits", "/api/pomodoro", "/api/auth/me"]:
        assert api.call("GET", path)[0] == 401, path


def test_novedades_come_from_their_own_file(api):
    from backend import novedades
    from backend.main import APP_VERSION
    status, body = api.call("GET", "/api/novedades")          # sin token, como /api/version
    assert status == 200 and body["current"] == APP_VERSION
    for v in body["versions"]:
        assert v["sections"] and all(s["title"] in ("Nuevas funciones", "Cambios") for s in v["sections"])
        text = " ".join(i for s in v["sections"] for i in s["items"]).lower()
        # Nunca lleva despliegue
        assert "migrate" not in text and "systemctl" not in text and ".env" not in text
    # Finanzas: su número y sus Novedades, aparte
    from backend.main import FINANCE_VERSION
    status, body = api.call("GET", "/api/novedades/finance")
    assert status == 200 and body["current"] == FINANCE_VERSION and body["versions"]
    assert body["versions"][0]["version"] == FINANCE_VERSION
    assert api.call("GET", "/api/version")[1]["finance_version"] == FINANCE_VERSION
    parsed = novedades.parse(
        "# x\n\n## 1.2.0 — 2026-01-02\n### Nuevas funciones\n- **Uno**: algo\n  que sigue\n### Cambios\n\n"
        "## 1.1.0\n### Correcciones internas\n")
    assert parsed == [{"version": "1.2.0", "date": "2026-01-02",
                       "sections": [{"title": "Nuevas funciones", "items": ["**Uno**: algo que sigue"]}]}]
