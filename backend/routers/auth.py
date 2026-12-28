import os
from typing import Union

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.database import get_session
from backend.models import User, UserModule
from backend.modules import MODULES, resolve as resolve_module
from backend.schemas import (UserCreate, UserUpdate, UserResponse, ModuleState, ModuleUpdate, Token, POMODORO_FIELDS,
                             PasswordChange, AccountDelete, DeletionScheduled, DELETE_CONFIRMATION)
from backend.schemas import AuthOptions, EmailConfirm, PasswordForgot, PasswordReset, RegisterPending
from backend import account_email, mailer
from backend.auth import (
    verify_password, 
    get_password_hash, 
    get_current_user,
    token_for,
)
from backend.accounts import purge_user, schedule_deletion
from backend.data_export import export_user
from backend import ratelimit, security_log

router = APIRouter(tags=["auth"])


def clean_optional(value):
    """Un campo opcional en blanco se guarda como NULL, no como cadena vacía"""
    if value is None:
        return None
    return value.strip() or None


def registration_open() -> bool:
    """ALLOW_REGISTRATION=false en backend/.env cierra el registro de cuentas
    nuevas; las que ya existen siguen entrando. Se lee en cada request, así que
    basta con reiniciar el servicio tras cambiarlo. Sin la variable, abierto."""
    return os.getenv("ALLOW_REGISTRATION", "true").strip().lower() not in ("false", "0", "no")


def user_modules(session: Session, user_id: int) -> dict:
    """Todos los módulos de backend/modules.py para esta cuenta, con su fila
    de user_modules si la tiene y su valor por defecto si no."""
    rows = {
        row.module: row
        for row in session.exec(select(UserModule).where(UserModule.user_id == user_id)).all()
    }
    return {
        name: resolve_module(name, getattr(rows.get(name), "enabled", None), getattr(rows.get(name), "allowed", None))
        for name in MODULES
    }


def require_module(session: Session, user: User, module: str) -> None:
    """403 si el módulo no está encendido para esta cuenta. Es el bloqueo de
    verdad: ocultar la UI no protege nada. Lo llaman los endpoints propios de
    un módulo (los de costeo del plan maker)."""
    state = user_modules(session, user.id)[module]
    if not state["enabled"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=("Enciende este módulo en Configuración › Módulos para usarlo." if state["allowed"]
                    else "Tu cuenta todavía no tiene acceso a este módulo.")
        )


def user_response(session: Session, user: User) -> UserResponse:
    """El usuario como lo ve el frontend, con sus módulos. Toda respuesta con
    el usuario pasa por aquí: el frontend reemplaza currentUser con ella."""
    # Desde los atributos, no con model_dump(): tras un commit el objeto está
    # expirado y model_dump() lo daría vacío; getattr lo recarga.
    response = UserResponse.model_validate(user)
    response.modules = {name: ModuleState(**state) for name, state in user_modules(session, user.id).items()}
    return response


@router.get("/options", response_model=AuthOptions)
def auth_options():
    """Público: qué puede ofrecer la pantalla de entrar en esta instancia."""
    return AuthOptions(email=mailer.is_configured())


def _ensure_registration_open() -> None:
    if not registration_open():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El registro de cuentas nuevas está cerrado."
        )


@router.post("/register", response_model=Union[UserResponse, RegisterPending],
             responses={202: {"model": RegisterPending, "description": "Falta confirmar el correo"}})
def register(user: UserCreate, request: Request, response: Response, background: BackgroundTasks,
             session: Session = Depends(get_session)):
    """
    Registra un nuevo usuario. Con el correo configurado (backend/mailer.py) la cuenta
    todavía no existe: 202, y nace en /confirm con el enlace que llega por correo. Esa
    respuesta es la misma si el correo ya tenía cuenta: lo sabe solo su dueño.
    """
    _ensure_registration_open()

    ip = ratelimit.client_ip(request)
    _ensure_allowed(ratelimit.registrations, ip, "Se crearon demasiadas cuentas desde esta conexión.",
                    "register_blocked")

    if mailer.is_configured():
        if not mailer.valid_address(user.email):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="El email no es válido")
        # Aquí cuenta cada intento: si solo contaran los correos nuevos, el límite los delataría
        ratelimit.registrations.hit(ip)
        profile = {field: clean_optional(getattr(user, field)) for field in ("display_name", "first_name", "last_name")}
        background.add_task(account_email.request_registration, user.email, get_password_hash(user.password), profile, ip)
        response.status_code = status.HTTP_202_ACCEPTED
        return RegisterPending(email=user.email)

    # Verificar si el email ya existe
    db_user = session.exec(select(User).where(User.email == user.email)).first()
    
    if db_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El email ya está registrado"
        )
    
    # Crear nuevo usuario
    hashed_password = get_password_hash(user.password)
    new_user = User(
        email=user.email,
        hashed_password=hashed_password,
        display_name=clean_optional(user.display_name),
        first_name=clean_optional(user.first_name),
        last_name=clean_optional(user.last_name)
    )
    
    session.add(new_user)
    session.commit()
    session.refresh(new_user)
    # Solo cuentan las cuentas creadas: un email repetido no gasta intentos
    ratelimit.registrations.hit(ip)
    security_log.record("register", ip, new_user.id)
    
    return user_response(session, new_user)


LINK_SPENT = "Este enlace ya no sirve: caducó o ya se usó."


@router.post("/confirm", response_model=Token)
def confirm_email(body: EmailConfirm, request: Request, session: Session = Depends(get_session)):
    """
    El enlace del correo de registro: con la contraseña que se eligió, crea la cuenta y
    entra. Sin ella, quien reciba un correo que no pidió crearía la cuenta de otra persona.
    """
    _ensure_registration_open()
    ip = ratelimit.client_ip(request)
    _ensure_allowed(ratelimit.failed_logins, ip, "Demasiados intentos fallidos.", "login_blocked")
    pending = account_email.pending_by_token(session, body.token)
    if pending is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"{LINK_SPENT} Si ya confirmaste tu correo, inicia sesión; si no, crea tu cuenta otra vez.")
    if not verify_password(body.password, pending.hashed_password):
        ratelimit.failed_logins.hit(ip)
        security_log.record("login_failed", ip)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="No es la contraseña que elegiste al crear la cuenta")
    try:
        user = account_email.confirm(session, pending)
    except IntegrityError:
        # Otro enlace del mismo correo se confirmó a la vez
        session.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{LINK_SPENT} Inicia sesión.")
    security_log.record("register", ip, user.id)
    return {"access_token": token_for(user), "token_type": "bearer"}


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(body: PasswordForgot, request: Request, background: BackgroundTasks):
    """
    Pide el enlace para elegir otra contraseña. Responde siempre lo mismo, exista o no la
    cuenta: se busca después de responder.
    """
    if not mailer.is_configured():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Esta instalación no puede enviar correos.")
    ip = ratelimit.client_ip(request)
    _ensure_allowed(ratelimit.recoveries, ip, "Pediste demasiados correos.", "reset_blocked")
    ratelimit.recoveries.hit(ip)
    background.add_task(account_email.request_reset, body.email.strip(), ip)
    return {"sent": True}


@router.post("/reset-password", status_code=status.HTTP_204_NO_CONTENT)
def reset_password(body: PasswordReset, request: Request, session: Session = Depends(get_session)):
    """
    Cambia la contraseña con el enlace del correo y cierra todas las sesiones abiertas. No
    inicia sesión: se entra con la nueva.
    """
    user = account_email.user_for_reset(session, body.token)
    if user is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{LINK_SPENT} Pide otro.")
    user.hashed_password = get_password_hash(body.new_password)
    user.token_version = (user.token_version or 0) + 1
    session.add(user)
    session.commit()
    security_log.record("password_reset", ratelimit.client_ip(request), user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


INACTIVE_MESSAGE = "Tu cuenta está desactivada; escríbenos si crees que es un error."


def _ensure_allowed(window, ip: str, message: str, blocked_kind: str) -> None:
    """El límite de intentos, y si bloquea, el evento de seguridad (backend/security_log.py)."""
    try:
        ratelimit.ensure_allowed(window, ip, message)
    except HTTPException:
        security_log.record(blocked_kind, ip)
        raise


@router.post("/login", response_model=Token)
def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(), 
    session: Session = Depends(get_session)
):
    """
    Inicia sesión y retorna token JWT
    """
    # Antes de tocar la base y bcrypt: una IP bloqueada no gasta ni CPU
    ip = ratelimit.client_ip(request)
    _ensure_allowed(ratelimit.failed_logins, ip, "Demasiados intentos fallidos.", "login_blocked")

    # Buscar usuario por email
    user = session.exec(select(User).where(User.email == form_data.username)).first()
    
    if user is None and account_email.waiting_to_confirm(session, form_data.username, form_data.password):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Falta confirmar tu correo: abre el enlace que te enviamos. Si no te llegó, crea tu cuenta otra vez "
                   "y te mandamos otro."
        )

    if not user or not verify_password(form_data.password, user.hashed_password):
        ratelimit.failed_logins.hit(ip)
        # Con la cuenta si existe: ver que alguien prueba contraseñas contra una en concreto
        security_log.record("login_failed", ip, user.id if user else None)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email o contraseña incorrectos",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    # Solo con la contraseña correcta: si no, no se sabe si la cuenta existe
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=INACTIVE_MESSAGE
        )
    
    # Con el borrado programado sí entra: la app le ofrece conservar la cuenta
    return {"access_token": token_for(user), "token_type": "bearer"}


@router.get("/me", response_model=UserResponse)
def read_current_user(
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Retorna el usuario dueño del token. El frontend lo usa al recargar la
    página, donde solo conserva el token y no sabe a quién pertenece.
    """
    return user_response(session, current_user)


@router.get("/me/export")
def export_my_data(request: Request, response: Response, session: Session = Depends(get_session),
                   current_user: User = Depends(get_current_user)):
    """Descargar mis datos (Mi perfil): todo lo que la instancia guarda de la
    cuenta, en JSON (backend/data_export.py). 5 al día por cuenta: 429 con
    Retry-After y su evento de seguridad al pasarse."""
    key = str(current_user.id)
    wait = ratelimit.exports.retry_after(key)
    if wait is not None:
        security_log.record("export_limit", ratelimit.client_ip(request), current_user.id)
        hours = max(1, (wait + 3599) // 3600)
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail=f"Ya descargaste tus datos {ratelimit.exports.limit} veces hoy. "
                                   f"Podrás volver a hacerlo en {hours} h.",
                            headers={"Retry-After": str(wait)})
    ratelimit.exports.hit(key)
    response.headers["Cache-Control"] = "no-store"
    return export_user(session, current_user)


@router.patch("/me", response_model=UserResponse)
def update_current_user(
    user_in: UserUpdate,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Actualiza el perfil del usuario del token: alias, nombre y apellido.
    Es la vía para que una cuenta ya creada rellene unos campos que no
    existían cuando se registró. Email y contraseña no se tocan aquí.
    """
    # Aplicar solo los campos enviados (PATCH parcial)
    update_data = user_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        if field == "rest_days" or field in POMODORO_FIELDS:
            setattr(current_user, field, value)
        else:
            setattr(current_user, field, clean_optional(value))

    session.add(current_user)
    session.commit()
    session.refresh(current_user)

    return user_response(session, current_user)


def _check_password(request: Request, user: User, password: str) -> None:
    """La contraseña actual, con el mismo límite de intentos que el login: sin
    él, una sesión robada probaría contraseñas aquí sin freno."""
    ip = ratelimit.client_ip(request)
    _ensure_allowed(ratelimit.failed_logins, ip, "Demasiados intentos fallidos.", "login_blocked")
    if not verify_password(password, user.hashed_password):
        ratelimit.failed_logins.hit(ip)
        security_log.record("password_failed", ip, user.id)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La contraseña no es correcta")


@router.post("/me/password", response_model=Token)
def change_password(body: PasswordChange, request: Request, session: Session = Depends(get_session),
                    current_user: User = Depends(get_current_user)):
    """
    Cambia la contraseña con la actual. Con `logout_others`, las sesiones de los
    otros dispositivos dejan de valer (token_version); esta sigue con el token
    nuevo que se devuelve.
    """
    _check_password(request, current_user, body.current_password)
    if body.new_password == body.current_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="La contraseña nueva es igual a la actual")
    current_user.hashed_password = get_password_hash(body.new_password)
    if body.logout_others:
        current_user.token_version = (current_user.token_version or 0) + 1
    session.add(current_user)
    session.commit()
    session.refresh(current_user)
    return {"access_token": token_for(current_user), "token_type": "bearer"}


@router.post("/me/delete", response_model=DeletionScheduled,
             responses={204: {"description": "Cuenta borrada (mode=now)"}})
def delete_account(body: AccountDelete, request: Request, session: Session = Depends(get_session),
                   current_user: User = Depends(get_current_user)):
    """
    Irse. `later` programa el borrado para dentro de 30 días (entrar antes deja
    conservar la cuenta); `now` borra la cuenta y todo lo suyo al momento, y pide
    escribir "BORRAR". Las dos piden la contraseña.
    """
    _check_password(request, current_user, body.password)
    if body.mode == "now":
        if (body.confirm or "").strip().upper() != DELETE_CONFIRMATION:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail=f"Para borrar la cuenta ya, escribe {DELETE_CONFIRMATION}")
        purge_user(session, current_user)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    schedule_deletion(current_user)
    if body.logout_others:
        current_user.token_version = (current_user.token_version or 0) + 1
    session.add(current_user)
    session.commit()
    session.refresh(current_user)
    return DeletionScheduled(delete_after=current_user.delete_after,
                             access_token=token_for(current_user) if body.logout_others else None)


@router.post("/me/keep", response_model=UserResponse)
def keep_account(session: Session = Depends(get_session), current_user: User = Depends(get_current_user)):
    """Cancela el borrado programado: la cuenta sigue como estaba."""
    current_user.delete_after = None
    session.add(current_user)
    session.commit()
    session.refresh(current_user)
    return user_response(session, current_user)


@router.put("/me/modules/{module}", response_model=UserResponse)
def set_module_enabled(
    module: str,
    body: ModuleUpdate,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Enciende o apaga un módulo para esta cuenta (Mi perfil). Apagarlo solo
    oculta su parte de la app: sus datos siguen ahí. Un módulo sin acceso
    (allowed) no se enciende: el acceso lo da scripts/grant_module.py.
    """
    if module not in MODULES:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ese módulo no existe")
    if body.enabled and not user_modules(session, current_user.id)[module]["allowed"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tu cuenta todavía no tiene acceso a este módulo."
        )

    query = select(UserModule).where(UserModule.user_id == current_user.id, UserModule.module == module)
    row = session.exec(query).first()
    if row is None:
        row = UserModule(user_id=current_user.id, module=module)
    row.enabled = body.enabled
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        # Otra petición creó la fila a la vez (uq_user_modules_user_module):
        # se actualiza la suya
        session.rollback()
        row = session.exec(query).one()
        row.enabled = body.enabled
        session.add(row)
        session.commit()

    return user_response(session, current_user)
