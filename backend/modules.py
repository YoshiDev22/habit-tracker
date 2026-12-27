"""
Módulos que cada cuenta puede usar (épica 24, docs/specs/modulos-y-costeo.md).

El Núcleo (tableros, tiempo, Reportes) no está aquí: es de todos, siempre.
Apagar un módulo oculta su parte de la app y no borra nada.

Sin dependencias, ni siquiera sqlmodel: scripts/grant_module.py lo importa con
un python3 pelado en el VPS, igual que migrate.py.
"""

# Lo que vale cuando la cuenta no tiene fila en user_modules:
# - enabled: si está encendido mientras el usuario no elija otra cosa.
# - allowed: si cualquier cuenta puede usarlo, sin que se le dé acceso.
MODULES = {
    # Calendario, racha, escudos y pausas; más adelante, metas (épica 17)
    "habits": {"enabled": True, "allowed": True},
    # Plan maker: costeo de proyectos para freelance y makers. Gratis, pero por
    # ahora solo para las cuentas con acceso (scripts/grant_module.py).
    "maker": {"enabled": False, "allowed": False},
    # IA para el texto de los reportes (épica 30, Fase 5): solo para las cuentas
    # con acceso, y apagada hasta que el usuario la enciende. El proveedor es
    # uno por instancia, en backend/.env (backend/ai.py).
    "ai": {"enabled": False, "allowed": False},
    # Finanzas personales (épica 37, docs/specs/finanzas.md): gastos, ingresos y
    # fijos del día a día. Con acceso, como maker, y apagado hasta encenderlo.
    "finance": {"enabled": False, "allowed": False},
    # Assistants (BACKLOG 55): keys for AI assistants to read the account through /mcp. With
    # access, like maker, and off until turned on: off, no key answers.
    "assistants": {"enabled": False, "allowed": False},
}

# "Ya tienes acceso …": con su contracción (al, a la). El panel manda ese aviso al dar
# el acceso, y la campana lo reconoce por su título (access_module)
MODULE_ACCESS = {"maker": "al plan Maker", "ai": "a la IA de los reportes", "finance": "a Finanzas",
                 "assistants": "a los asistentes"}


def access_title(module):
    return f"Ya tienes acceso {MODULE_ACCESS.get(module, module)}"


def access_module(title):
    """El módulo de un aviso "Ya tienes acceso …", o None."""
    return next((name for name in MODULE_ACCESS if access_title(name) == title), None)


def resolve(module, enabled=None, allowed=None):
    """Estado de un módulo para una cuenta, a partir de su fila (NULL = el
    valor por defecto). Sin acceso, el módulo está apagado aunque el usuario
    lo hubiera encendido: quitar el acceso no necesita tocar su preferencia."""
    default = MODULES[module]
    is_allowed = default["allowed"] if allowed is None else bool(allowed)
    is_enabled = default["enabled"] if enabled is None else bool(enabled)
    return {"enabled": is_allowed and is_enabled, "allowed": is_allowed}
