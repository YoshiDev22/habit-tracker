"""
El deploy de verdad: una base de la 1.9 (antes de los tableros), scripts/migrate.py
y el arranque de la versión actual. Nada de los datos viejos se pierde ni cambia.
"""
import os
import sqlite3
import subprocess
import sys

# Todo lo de conftest se importa aquí arriba, al recolectar: dentro de una prueba,
# `conftest` ya puede ser el de tests/ui (el nombre es el mismo).
from conftest import DB_PATH, ROOT, TMP, Api, app, create_db_and_tables, engine, load_sql_fixture, run_migrate

H = 3600


def test_the_app_refuses_to_start_without_migrating():
    db = TMP / "unmigrated.db"
    load_sql_fixture(db, "db_v1_9")
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db.as_posix()}", "PYTHONIOENCODING": "utf-8"}
    started = subprocess.run([sys.executable, "-c", "import backend.main"], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8")
    assert started.returncode != 0
    assert "scripts/migrate.py" in started.stderr and "tasks.column_id" in started.stderr

    first = run_migrate(db)
    assert first.returncode == 0, first.stderr
    assert "tasks.column_id" in first.stdout and "users.pomodoro_focus_seconds" in first.stdout
    assert "pomodoro_sessions.idempotency_key" in first.stdout and "tasks.estimate_minutes" in first.stdout
    assert "pomodoro_sessions.needs_review" in first.stdout and "projects.parent_id" in first.stdout
    assert "index uq_pomodoro_sessions_user_key" in first.stdout
    again = run_migrate(db)
    assert again.returncode == 0 and "nothing, already up to date" in again.stdout

    started = subprocess.run([sys.executable, "-c", "import backend.main"], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8")
    assert started.returncode == 0, started.stderr

    # Un índice único que falta también la frena: sin él, una sesión de tiempo
    # reenviada a la vez se guardaría dos veces
    conn = sqlite3.connect(db)
    conn.execute("DROP INDEX uq_pomodoro_sessions_user_key")
    conn.commit()
    conn.close()
    started = subprocess.run([sys.executable, "-c", "import backend.main"], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8")
    assert started.returncode != 0 and "uq_pomodoro_sessions_user_key" in started.stderr
    assert run_migrate(db).returncode == 0


def test_old_auto_closed_sessions_are_marked_for_review_once():
    """Las sesiones de antes que se cerraron solas a las 8 h y nadie corrigió quedan
    por confirmar al añadir needs_review. Solo esa vez: confirmar una y volver a
    migrar no la marca de nuevo."""
    db = TMP / "review.db"
    load_sql_fixture(db, "db_v1_9")
    conn = sqlite3.connect(db)
    note = "Cerrado automáticamente a las 8 h"
    rows = [(901, 28800, note), (902, 7200, note), (903, 28800, None)]   # solo la 901
    for sid, seconds, n in rows:
        conn.execute("INSERT INTO pomodoro_sessions VALUES(?,1,1,1,'2026-09-20','2026-09-20 08:00:00',"
                     "'2026-09-20 16:00:00',?,0,'focus',1,?,'timer','2026-09-20')", (sid, seconds, n))
    conn.commit()
    conn.close()

    first = run_migrate(db)
    assert first.returncode == 0, first.stderr
    assert "pomodoro_sessions.needs_review" in first.stdout and "Sessions to review" in first.stdout
    conn = sqlite3.connect(db)
    marked = {r[0] for r in conn.execute("SELECT id FROM pomodoro_sessions WHERE needs_review = 1")}
    assert marked == {901}
    assert conn.execute("SELECT COUNT(*) FROM pomodoro_sessions WHERE needs_review IS NULL").fetchone()[0] == 0
    conn.execute("UPDATE pomodoro_sessions SET needs_review = 0 WHERE id = 901")   # el usuario la confirma
    conn.commit()
    conn.close()

    assert run_migrate(db).returncode == 0
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT needs_review FROM pomodoro_sessions WHERE id = 901").fetchone()[0] == 0
    conn.close()


def test_old_data_survives_and_is_placed_on_a_board(old_db, api):
    api.login("yoshi@test.com")
    # Lo que ya leía la app antes de los tableros no cambia
    _, summ = api.call("GET", "/api/projects/summary", expect=200)
    ht = next(x for x in summ["summaries"] if x["name"] == "Habit Tracker")
    assert (ht["task_done"], ht["task_total"], ht["total_seconds"]) == (4, 5, 417 * 60)

    # El primer acceso crea "Mi tablero" y coloca cada tarea según esté hecha o no
    _, bl = api.call("GET", "/api/boards", expect=200)
    assert bl["total"] == 1 and bl["boards"][0]["name"] == "Mi tablero"
    board = bl["boards"][0]
    assert [c["name"] for c in board["columns"]] == ["Por hacer", "Haciendo", "Hecho"]
    assert [c["category"] for c in board["columns"]] == ["todo", "doing", "done"]
    col = {c["name"]: c["id"] for c in board["columns"]}
    _, tl = api.call("GET", "/api/tasks", expect=200)
    assert len(tl["tasks"]) == 5
    for t in tl["tasks"]:
        assert t["column_id"] == (col["Hecho"] if t["is_done"] else col["Por hacer"]), t
        assert t["board_id"] == board["id"]
        assert t["estimate_minutes"] is None, "no old task gets an invented estimate"

    # El archivado sigue archivado, y aparece "Sin asignar" vacío
    _, allp = api.call("GET", "/api/projects?include_inactive=true", expect=200)
    assert next(p for p in allp["projects"] if p["name"] == "Archivado")["is_active"] is False
    system = [p for p in allp["projects"] if p["is_system"]]
    assert len(system) == 1 and system[0]["name"] == "Sin asignar"

    # Idempotente: volver a pedir no crea más tableros
    assert api.call("GET", "/api/boards", expect=200)[1]["total"] == 1

    # Las columnas nuevas de users valen NULL = valores por defecto
    _, me = api.call("GET", "/api/auth/me", expect=200)
    assert me["pomodoro_focus_seconds"] is None
    # Y sin filas en user_modules (tabla nueva), cada módulo como viene por defecto
    assert me["modules"] == {"habits": {"enabled": True, "allowed": True},
                             "maker": {"enabled": False, "allowed": False}, "ai": {"enabled": False, "allowed": False},
                             "finance": {"enabled": False, "allowed": False}}


def test_a_preexisting_sin_asignar_project_is_adopted():
    # Con el código viejo alguien pudo crear (y archivar) un proyecto llamado así
    engine.dispose()
    load_sql_fixture(DB_PATH, "db_v1_9")
    conn = sqlite3.connect(DB_PATH)
    uid = conn.execute("select id from users where email='otro@test.com'").fetchone()[0]
    conn.execute("insert into projects(user_id,name,\"order\",is_active,created_at) values(?,?,0,0,'2026-09-01')",
                 (uid, "Sin asignar"))
    conn.commit()
    conn.close()
    assert run_migrate(DB_PATH).returncode == 0
    create_db_and_tables()

    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        other = Api(c).login("otro@test.com")
        _, pl = other.call("GET", "/api/projects?include_inactive=true", expect=200)
        named = [p for p in pl["projects"] if p["name"] == "Sin asignar"]
        assert len(named) == 1 and named[0]["is_system"] and named[0]["is_active"], named


def test_costs_from_before_splits_and_recurring_get_their_columns():
    """Producción tiene project_costs desde la 1.18, sin las columnas de la 1.24:
    migrate.py se las añade (y el índice de los recurrentes), los gastos de antes
    quedan igual (sin repartir, sin recurrente) y la app arranca."""
    db = TMP / "costs_1_23.db"
    load_sql_fixture(db, "db_v1_9")
    assert run_migrate(db).returncode == 0
    conn = sqlite3.connect(db)
    # project_costs tal como la creaba la 1.23
    conn.execute("""CREATE TABLE project_costs (
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, project_id INTEGER NOT NULL,
        category_id INTEGER NOT NULL, cost_date DATE NOT NULL, concept VARCHAR NOT NULL,
        quantity FLOAT NOT NULL, unit_cost_cents INTEGER NOT NULL, note VARCHAR)""")
    conn.execute("INSERT INTO project_costs VALUES (1, 1, 1, 1, '2026-10-01', 'Dominio', 1, 25000, NULL)")
    conn.commit()
    conn.close()
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db.as_posix()}", "PYTHONIOENCODING": "utf-8"}
    started = subprocess.run([sys.executable, "-c", "import backend.main"], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8")
    assert started.returncode != 0 and "project_costs.split_id" in started.stderr

    first = run_migrate(db)
    assert first.returncode == 0, first.stderr
    for added in ("project_costs.split_id", "project_costs.split_bp", "project_costs.share_cents",
                  "project_costs.recurring_id", "index uq_project_costs_recurring", "index ix_project_costs_split_id"):
        assert added in first.stdout
    assert "nothing, already up to date" in run_migrate(db).stdout
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT concept, unit_cost_cents, split_id, share_cents, recurring_id FROM project_costs").fetchall() \
        == [("Dominio", 25000, None, None, None)]
    conn.close()
    started = subprocess.run([sys.executable, "-c", "import backend.main"], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8")
    assert started.returncode == 0, started.stderr


def test_a_dev_base_with_the_first_feedback_table_gets_user_note():
    """La tabla feedback salió en la 1.27 y después ganó user_note: una base que ya la tenía
    (desarrollo) la recibe con migrate.py, y sus reportes quedan igual."""
    db = TMP / "feedback_first.db"
    load_sql_fixture(db, "db_v1_9")
    assert run_migrate(db).returncode == 0
    conn = sqlite3.connect(db)
    # feedback tal como la creaba el primer commit de la 1.27
    conn.execute("""CREATE TABLE feedback (
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, created_at DATETIME NOT NULL, text VARCHAR NOT NULL,
        details JSON, status VARCHAR NOT NULL, admin_note VARCHAR)""")
    conn.execute("INSERT INTO feedback VALUES (1, 1, '2026-10-09 10:00:00', 'Algo falló', NULL, 'open', NULL)")
    conn.commit()
    conn.close()
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db.as_posix()}", "PYTHONIOENCODING": "utf-8"}
    started = subprocess.run([sys.executable, "-c", "import backend.main"], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8")
    assert started.returncode != 0 and "feedback.user_note" in started.stderr

    first = run_migrate(db)
    assert first.returncode == 0 and "feedback.user_note" in first.stdout, first.stdout + first.stderr
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT text, status, user_note FROM feedback").fetchall() == [("Algo falló", "open", None)]
    conn.close()
    started = subprocess.run([sys.executable, "-c", "import backend.main"], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8")
    assert started.returncode == 0, started.stderr


def test_boards_tasks_and_time_get_their_place_column():
    """A base from before places (BACKLOG 33): the three columns arrive empty, and no board,
    task or time record changes or gets a place nobody chose."""
    db = TMP / "before_places.db"
    load_sql_fixture(db, "db_v1_9")
    conn = sqlite3.connect(db)
    # boards as 1.34 created it (this base is from before the boards)
    conn.execute("""CREATE TABLE boards (
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name VARCHAR NOT NULL, "order" INTEGER NOT NULL,
        is_active BOOLEAN NOT NULL, created_at DATE NOT NULL)""")
    conn.execute("INSERT INTO boards VALUES (1, 1, 'Mi tablero', 0, 1, '2026-10-01')")
    conn.commit()
    tables = ("boards", "tasks", "pomodoro_sessions")
    old_columns = {t: ", ".join(f'"{row[1]}"' for row in conn.execute(f"PRAGMA table_info({t})")) for t in tables}
    before = {t: conn.execute(f"SELECT {old_columns[t]} FROM {t}").fetchall() for t in tables}
    conn.close()
    assert all(before.values())

    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db.as_posix()}", "PYTHONIOENCODING": "utf-8"}
    started = subprocess.run([sys.executable, "-c", "import backend.main"], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8")
    assert started.returncode != 0 and all(f"{t}.place_id" in started.stderr for t in tables), started.stderr

    first = run_migrate(db)
    assert first.returncode == 0, first.stderr
    assert all(f"{t}.place_id" in first.stdout for t in tables), first.stdout
    assert "nothing, already up to date" in run_migrate(db).stdout
    conn = sqlite3.connect(db)
    for t in tables:
        assert conn.execute(f"SELECT {old_columns[t]} FROM {t}").fetchall() == before[t]
        assert conn.execute(f"SELECT COUNT(*) FROM {t} WHERE place_id IS NOT NULL").fetchone()[0] == 0
    conn.close()
    started = subprocess.run([sys.executable, "-c", "import backend.main"], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8")
    assert started.returncode == 0, started.stderr
