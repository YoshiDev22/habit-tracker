"""
Applies pending schema changes and data fixups to the SQLite database.

This project has no Alembic, and create_db_and_tables() calls
SQLModel.metadata.create_all(), which creates missing TABLES but never alters
an existing one. So every column added to an existing model has to be listed
here, or the app fails at runtime with "no such column".

Safe to run as many times as you like: each entry is checked against
PRAGMA table_info and skipped when the column is already there. Adding a
column in SQLite does not rewrite the table or touch existing rows.

Deliberately depends on nothing but the standard library, so it runs with a
bare `python3` on a server where the virtualenv is not active.

Run it from the repo root, BEFORE restarting the service with the new code:

    python3 scripts/migrate.py
"""
import os
import sqlite3
import sys
import unicodedata

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(BASE_DIR, "backend", ".env")

# Cada entrada es una columna que algún modelo ya declara y que una base
# existente puede no tener todavía. Se aplican en orden, y las que ya existen
# se saltan. `default` es opcional: sin él la columna nace NULL en las filas
# que ya estaban; con él, SQLite las rellena con ese valor.
MIGRATIONS = [
    {"table": "users", "column": "display_name", "type": "VARCHAR"},
    {"table": "users", "column": "first_name", "type": "VARCHAR"},
    {"table": "users", "column": "last_name", "type": "VARCHAR"},
    {"table": "pomodoro_sessions", "column": "source", "type": "VARCHAR", "default": "timer"},
    {"table": "users", "column": "rest_days", "type": "JSON"},
    # Nace NULL a propósito. La tabla a la que apunta (board_columns) todavía
    # no existe cuando esto corre: la crea create_all() al reiniciar. Así que
    # asignar columna a cada tarea lo hace la app, ensure_user_setup() en
    # backend/boards.py, en el primer request de cada usuario.
    {"table": "tasks", "column": "column_id", "type": "INTEGER"},
    {"table": "projects", "column": "is_system", "type": "BOOLEAN", "default": 0},
    # Duraciones del pomodoro por usuario: NULL significa "la de por defecto"
    {"table": "users", "column": "pomodoro_focus_seconds", "type": "INTEGER"},
    {"table": "users", "column": "pomodoro_short_break_seconds", "type": "INTEGER"},
    {"table": "users", "column": "pomodoro_long_break_seconds", "type": "INTEGER"},
    # El sessionId del timer, para que reenviar una sesión no la duplique.
    # Nace NULL: las sesiones de antes no tienen clave y nunca chocan.
    {"table": "pomodoro_sessions", "column": "idempotency_key", "type": "VARCHAR"},
    # Estimado de cada tarea en minutos (épica 24, Fase 4). Nace NULL: sin
    # estimado, nunca uno inventado para las tareas de antes.
    {"table": "tasks", "column": "estimate_minutes", "type": "INTEGER"},
    # Sesión por confirmar (épica 30, Fase 2). Nace en 0; las de antes se marcan
    # con mark_sessions_to_review(), solo la vez que se añade la columna.
    {"table": "pomodoro_sessions", "column": "needs_review", "type": "BOOLEAN", "default": 0},
    # Quién escribió el texto de un reporte guardado (épica 30, Fase 5). La tabla
    # reports nació en la Fase 4 sin ellas: una base que ya la tenía las necesita.
    # new_table: si la tabla aún no existe (producción antes de la 1.20) se salta,
    # porque create_all() la crea ya completa al arrancar.
    {"table": "reports", "column": "text_model", "type": "VARCHAR", "new_table": True},
    {"table": "reports", "column": "text_note", "type": "VARCHAR", "new_table": True},
    # Cuentas (BACKLOG 26): cerrar las otras sesiones y borrado programado.
    # token_version nace en 0: ninguna sesión abierta se cierra al migrar.
    {"table": "users", "column": "token_version", "type": "INTEGER", "default": 0},
    {"table": "users", "column": "delete_after", "type": "DATETIME"},
    # Tipo y precio del proyecto (épica 30, Fase 6). project_finance existe desde
    # la 1.18; una base anterior aún no la tiene y create_all() la crea completa.
    {"table": "project_finance", "column": "kind", "type": "VARCHAR", "new_table": True},
    {"table": "project_finance", "column": "price_cents", "type": "INTEGER", "new_table": True},
    # Gastos repartidos y recurrentes (1.24). project_costs existe desde la 1.18;
    # una base anterior aún no la tiene y create_all() la crea completa.
    {"table": "project_costs", "column": "split_id", "type": "INTEGER", "new_table": True},
    {"table": "project_costs", "column": "split_bp", "type": "INTEGER", "new_table": True},
    {"table": "project_costs", "column": "share_cents", "type": "INTEGER", "new_table": True},
    {"table": "project_costs", "column": "recurring_id", "type": "INTEGER", "new_table": True},
    # Última actividad, para el panel de administración (1.27). NULL hasta la
    # primera petición de cada cuenta después de migrar.
    {"table": "users", "column": "last_seen_at", "type": "DATETIME"},
    # Fecha de registro (1.27): las cuentas que ya existen quedan en NULL.
    {"table": "users", "column": "created_at", "type": "DATETIME"},
    # La nota para quien reportó un problema (1.27, Fase 2). feedback es de la 1.27: en
    # producción create_all() la crea completa; esto es para las bases que ya la tenían
    {"table": "feedback", "column": "user_note", "type": "VARCHAR", "new_table": True},
    # Los dos días de pago de una quincenal (épica 37). fin_recurring nace con la épica:
    # en producción create_all() la crea completa; esto es para las bases que ya la tenían
    {"table": "fin_recurring", "column": "first_day", "type": "INTEGER", "new_table": True},
    {"table": "fin_recurring", "column": "second_day", "type": "INTEGER", "new_table": True},
    # La página de Finanzas (rediseño, fases A y B): iconos, colores, saldo inicial y los
    # datos de una tarjeta de crédito. Igual: solo para las bases que ya tenían las tablas
    {"table": "fin_accounts", "column": "icon", "type": "VARCHAR", "new_table": True},
    {"table": "fin_accounts", "column": "color", "type": "VARCHAR", "new_table": True},
    {"table": "fin_accounts", "column": "opening_balance_cents", "type": "INTEGER", "default": 0, "new_table": True},
    {"table": "fin_accounts", "column": "credit_limit_cents", "type": "INTEGER", "new_table": True},
    {"table": "fin_accounts", "column": "statement_day", "type": "INTEGER", "new_table": True},
    {"table": "fin_accounts", "column": "due_day", "type": "INTEGER", "new_table": True},
    {"table": "fin_categories", "column": "icon", "type": "VARCHAR", "new_table": True},
    # El día del saldo inicial de una cuenta (1.30): los movimientos de antes son historial
    {"table": "fin_accounts", "column": "opening_date", "type": "DATE", "new_table": True},
    # El consentimiento expreso para los datos de Finanzas, con su fecha
    {"table": "fin_settings", "column": "consent_at", "type": "DATETIME", "new_table": True},
    # Los apartados de una cuenta (Finanzas 0.6): la cuenta madre de un apartado
    {"table": "fin_accounts", "column": "parent_id", "type": "INTEGER", "new_table": True},
    # La tasa de interés de una tarjeta de crédito, de referencia (Finanzas 0.6)
    {"table": "fin_accounts", "column": "interest_rate_bp", "type": "INTEGER", "new_table": True},
    # El aviso del pago de una tarjeta (Finanzas 0.8): días de anticipación y si sale en la campana
    {"table": "fin_settings", "column": "due_notice_days", "type": "INTEGER", "new_table": True},
    {"table": "fin_settings", "column": "due_notice_bell", "type": "BOOLEAN", "new_table": True},
    # Una tarjeta dada de baja (Finanzas 0.8): el día que se canceló
    {"table": "fin_accounts", "column": "cancelled_on", "type": "DATE", "new_table": True},
    # Préstamos (Finanzas 0.9): tipo de deuda, mensualidad, plazo y la categoría de lo comprado
    {"table": "fin_accounts", "column": "debt_type", "type": "VARCHAR", "new_table": True},
    {"table": "fin_accounts", "column": "loan_payment_cents", "type": "INTEGER", "new_table": True},
    {"table": "fin_accounts", "column": "loan_months", "type": "INTEGER", "new_table": True},
    {"table": "fin_accounts", "column": "loan_category_id", "type": "INTEGER", "new_table": True},
    # El pago de un préstamo: lo que no baja la deuda (intereses; seguros y comisiones) y si fue abono a capital
    {"table": "fin_transactions", "column": "interest_cents", "type": "INTEGER", "new_table": True},
    {"table": "fin_transactions", "column": "interest_category_id", "type": "INTEGER", "new_table": True},
    {"table": "fin_transactions", "column": "charges_cents", "type": "INTEGER", "new_table": True},
    {"table": "fin_transactions", "column": "charges_category_id", "type": "INTEGER", "new_table": True},
    {"table": "fin_transactions", "column": "principal_only", "type": "BOOLEAN", "default": 0, "new_table": True},
    # "No volver a mostrar" del aviso de un abono a capital
    {"table": "fin_settings", "column": "capital_note_hidden", "type": "BOOLEAN", "new_table": True},
    # Una fila de la tabla de amortización: seguros y comisiones aparte de los intereses
    {"table": "fin_loan_rows", "column": "charges_cents", "type": "INTEGER", "default": 0, "new_table": True},
    # Grupos de proyectos (1.34): el grupo de un proyecto. Nace NULL: nadie queda en un grupo
    {"table": "projects", "column": "parent_id", "type": "INTEGER"},
    # Lugar (BACKLOG 33). Nacen NULL: nada de lo ya registrado recibe un lugar inventado
    {"table": "boards", "column": "place_id", "type": "INTEGER", "new_table": True},
    {"table": "tasks", "column": "place_id", "type": "INTEGER"},
    {"table": "pomodoro_sessions", "column": "place_id", "type": "INTEGER"},
]

# La nota que pomodoro.js (POMO_AUTOCLOSE_NOTE) le ponía a un cronómetro cerrado
# solo a las 8 h. Antes de needs_review era la única marca de "por confirmar".
AUTOCLOSE_NOTE = "Cerrado automáticamente a las 8 h"
STOPWATCH_CAP_SECONDS = 8 * 3600

# Índices que algún modelo declara en __table_args__ sobre una tabla que ya
# existía. create_all() los crea con la tabla, pero no en una tabla que ya
# está. Mismo nombre que en el modelo, para que una base nueva y una migrada
# queden iguales. Van después de las columnas, porque pueden depender de ellas.
INDEXES = [
    {"name": "uq_pomodoro_sessions_user_key", "table": "pomodoro_sessions",
     "columns": ["user_id", "idempotency_key"], "unique": True},
    # Un cobro de un recurrente, una vez por fecha y proyecto (1.24)
    {"name": "uq_project_costs_recurring", "table": "project_costs",
     "columns": ["recurring_id", "cost_date", "project_id"], "unique": True},
    {"name": "ix_project_costs_split_id", "table": "project_costs", "columns": ["split_id"]},
]

# El icono que pone el modelo cuando nadie manda uno. Un `habits.icon` con este
# valor no es una elección del usuario, así que el emoji que traiga el label
# puede quedarse con el sitio.
GENERIC_HABIT_ICON = "✅"

# Categorías Unicode de los emoji y de los símbolos que los modifican. Filtrar
# por "no es ASCII" rompería un nombre con tilde o con ñ; las letras acentuadas
# son Ll/Lu y no entran acá.
SYMBOL_CATEGORIES = {"So", "Sk"}
EMOJI_JOINERS = {"‍", "️", "⃣"}


def read_env_value(path, key):
    """Lee una clave de un archivo .env. Sustituye a python-dotenv, que no
    está disponible fuera del virtualenv."""
    if not os.path.exists(path):
        return None

    with open(path, encoding="utf-8") as env_file:
        for raw_line in env_file:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):].lstrip()

            name, _, value = line.partition("=")
            if name.strip() != key:
                continue

            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value

    return None


def resolve_db_path():
    """Traduce DATABASE_URL a una ruta de archivo."""
    url = os.getenv("DATABASE_URL") or read_env_value(ENV_PATH, "DATABASE_URL") or "sqlite:///./habits.db"

    if not url.startswith("sqlite"):
        sys.exit(f"This script only handles SQLite databases, got: {url}")

    path = url.split("///", 1)[-1]
    if not os.path.isabs(path):
        path = os.path.normpath(os.path.join(BASE_DIR, path))
    return path


def existing_columns(connection, table):
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def existing_indexes(connection, table):
    return {row[1] for row in connection.execute(f"PRAGMA index_list({table})")}


def mark_sessions_to_review(connection):
    """Marca por confirmar las sesiones de antes que se cerraron solas a las 8 h
    y nadie corrigió (siguen en 8 h exactas con la nota). Corre solo la vez que
    se añade la columna: después, confirmar una la deja en 0 y una segunda
    corrida no debe volver a marcarla."""
    cursor = connection.execute(
        "UPDATE pomodoro_sessions SET needs_review = 1 WHERE note = ? AND duration_seconds = ?",
        (AUTOCLOSE_NOTE, STOPWATCH_CAP_SECONDS),
    )
    return cursor.rowcount


def anchor_opening_balances(connection):
    """Las cuentas que ya tenían saldo inicial lo toman como del día en que se
    dieron de alta. Corre solo la vez que se añade la columna."""
    cursor = connection.execute(
        "UPDATE fin_accounts SET opening_date = date(created_at) "
        "WHERE opening_date IS NULL AND opening_balance_cents != 0"
    )
    return cursor.rowcount


def split_leading_emoji(label):
    """Separa el emoji del principio de un nombre: ("📚", "Lectura").

    Devuelve ("", label) cuando el nombre no empieza por uno."""
    cut = 0
    for char in label:
        if unicodedata.category(char) in SYMBOL_CATEGORIES or char in EMOJI_JOINERS:
            cut += 1
        else:
            break

    return label[:cut], label[cut:].lstrip()


def normalize_habit_labels(connection):
    """Saca el emoji de dentro de `habits.label` y lo deja en `habits.icon`.

    Durante meses el guardado del frontend leyó el nombre del hábito del span
    que se veía en pantalla, y ese span era "emoji + nombre". El emoji terminó
    guardado dos veces: dentro del label y en su columna. Al pintar la fila como
    icono + nombre, salía duplicado ("📚 📚 Lectura").

    Idempotente: un label ya limpio no empieza por emoji y se salta."""
    if not existing_columns(connection, "habits"):
        return []

    fixed = []
    rows = connection.execute("SELECT id, label, icon FROM habits").fetchall()
    for habit_id, label, icon in rows:
        if not label:
            continue

        emoji, name = split_leading_emoji(label)
        # Sin emoji no hay nada que mover, y si al quitarlo no queda nombre
        # (un label que era solo el emoji) se deja como está: vale más un
        # nombre raro que una fila sin nombre.
        if not emoji or not name:
            continue

        new_icon = emoji if not icon or icon == GENERIC_HABIT_ICON else icon
        connection.execute(
            "UPDATE habits SET label = ?, icon = ? WHERE id = ?",
            (name, new_icon, habit_id),
        )
        fixed.append(f"{label!r} -> icon={new_icon!r} label={name!r}")

    return fixed


def main():
    # El informe incluye nombres de hábitos, que traen emoji, y no toda consola
    # sabe codificarlos (la de Windows es cp1252 por defecto). Sin esto un print
    # tira el script DESPUÉS de haber migrado, con el commit ya hecho: el deploy
    # parecería haber fallado cuando en realidad fue bien.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    db_path = resolve_db_path()
    print(f"Database: {db_path}")

    if not os.path.exists(db_path):
        sys.exit("Not found. Nothing to migrate: the app creates it on startup.")

    connection = sqlite3.connect(db_path)
    applied = []
    try:
        for entry in MIGRATIONS:
            table, column = entry["table"], entry["column"]

            columns = existing_columns(connection, table)
            if not columns and entry.get("new_table"):
                continue
            if not columns:
                sys.exit(f"No '{table}' table here. Start the app once to create the schema.")
            if column in columns:
                continue

            # Tabla, columna y tipo son constantes de este archivo, no entrada externa
            statement = f"ALTER TABLE {table} ADD COLUMN {column} {entry['type']}"
            if "default" in entry:
                statement += f" DEFAULT '{entry['default']}'"

            connection.execute(statement)
            applied.append(f"{table}.{column}")

        for index in INDEXES:
            # Tabla que aún no existe: create_all() la crea con sus índices
            if not existing_columns(connection, index["table"]):
                continue
            if index["name"] in existing_indexes(connection, index["table"]):
                continue
            # Todo sale de las constantes de arriba, no de entrada externa
            unique = "UNIQUE " if index.get("unique") else ""
            connection.execute(
                f"CREATE {unique}INDEX {index['name']} "
                f"ON {index['table']} ({', '.join(index['columns'])})"
            )
            applied.append(f"index {index['name']}")

        # Después de las columnas: el esquema tiene que estar completo antes de
        # tocar filas.
        relabeled = normalize_habit_labels(connection)
        to_review = (mark_sessions_to_review(connection)
                     if "pomodoro_sessions.needs_review" in applied else 0)
        anchored = (anchor_opening_balances(connection)
                    if "fin_accounts.opening_date" in applied else 0)

        connection.commit()
    finally:
        connection.close()

    print("Added: " + (", ".join(applied) if applied else "nothing, already up to date"))
    if to_review:
        print(f"Sessions to review (closed at 8 h, never corrected): {to_review}")
    if anchored:
        print(f"Finance accounts whose opening balance now dates from their creation: {anchored}")

    if relabeled:
        print(f"Habit labels normalized ({len(relabeled)}):")
        for line in relabeled:
            print(f"  {line}")
    else:
        print("Habit labels: nothing to normalize")


if __name__ == "__main__":
    main()
