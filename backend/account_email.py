"""
Accounts by mail (BACKLOG 26): confirming the address before the account exists, and
recovering a forgotten password.

- **An unconfirmed address is not an account.** Signing up only leaves a row in
  `pending_registrations`; the user is created when the link is opened **and** the password
  chosen at sign-up is typed. So a mistyped address never takes someone else's, and whoever
  gets a mail they did not ask for cannot confirm it for the person who did.
- **No answer tells whether an address has an account.** request_registration() and
  request_reset() run after the response was sent, so not even its timing does. The owner of
  the mailbox is the only one who finds out.
- The recovery link keeps nothing in the database: it is signed, lasts an hour and carries a
  fingerprint of the current password, so using it (or changing the password) spends it.

Without mail configured (backend/mailer.py) none of this is used.
"""
import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from jose import JWTError, jwt
from sqlalchemy import delete, func
from sqlmodel import Session, select

from backend import mailer, ratelimit, security_log
from backend.auth import ALGORITHM, SECRET_KEY, verify_password
from backend.database import engine
from backend.models import PendingRegistration, User, utc_now_naive

CONFIRM_HOURS = 48
RESET_MINUTES = 60
RESET_PURPOSE = "reset"
log = logging.getLogger(__name__)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _send(to: str, subject: str, text: str, ip: str) -> None:
    """One mail, unless this address already got its share. Never raises: it runs after the
    response. A failure leaves its security event, with no address in the log."""
    key = to.lower()
    if ratelimit.mails.retry_after(key) is not None:
        return
    ratelimit.mails.hit(key)
    try:
        mailer.deliver(to, subject, text)
    except Exception as error:
        log.error("Could not send a mail: %s", type(error).__name__)
        security_log.record("mail_failed", ip)


# ==================== Signing up ====================

def cleanup(session: Session) -> int:
    """Deletes the sign-ups nobody confirmed in time. Commits; returns how many."""
    result = session.exec(delete(PendingRegistration).where(PendingRegistration.expires_at <= utc_now_naive()))
    session.commit()
    return result.rowcount or 0


def request_registration(email: str, hashed_password: str, profile: dict, ip: str) -> None:
    """After the response: the link to confirm, or a note to the owner of an address that
    already has an account."""
    with Session(engine) as session:
        cleanup(session)
        if session.exec(select(User).where(User.email == email)).first():
            _send(email, "Ya tienes una cuenta en Habit Tracker",
                  "Hola:\n\n"
                  "Alguien intentó crear una cuenta en Habit Tracker con este correo, que ya tiene una.\n\n"
                  f"Si fuiste tú, entra con tu contraseña: {mailer.app_link('').rstrip('#')}\n"
                  "Si no la recuerdas, elige «¿Olvidaste tu contraseña?» en Iniciar Sesión.\n\n"
                  "Si no fuiste tú, no tienes que hacer nada: tu cuenta sigue igual.\n", ip)
            return
        if ratelimit.mails.retry_after(email.lower()) is not None:
            return   # no mail would go out, so a row would be of no use
        token = secrets.token_urlsafe(32)
        session.add(PendingRegistration(email=email, hashed_password=hashed_password, token_hash=_hash(token),
                                        expires_at=utc_now_naive() + timedelta(hours=CONFIRM_HOURS), **profile))
        session.commit()
    _send(email, "Confirma tu correo en Habit Tracker",
          "Hola:\n\n"
          "Para terminar de crear tu cuenta en Habit Tracker, abre este enlace y escribe la contraseña que elegiste:\n\n"
          f"{mailer.app_link('confirm=' + token)}\n\n"
          f"Vale {CONFIRM_HOURS} horas.\n\n"
          "Si no pediste una cuenta, ignora este correo: sin tu confirmación no se crea nada.\n", ip)


def pending_for(session: Session, email: str) -> Optional[PendingRegistration]:
    """The newest sign-up of an address that is still waiting."""
    return session.exec(select(PendingRegistration).where(
        PendingRegistration.email == email, PendingRegistration.expires_at > utc_now_naive()
    ).order_by(PendingRegistration.id.desc())).first()


def pending_by_token(session: Session, token: str) -> Optional[PendingRegistration]:
    return session.exec(select(PendingRegistration).where(
        PendingRegistration.token_hash == _hash(token), PendingRegistration.expires_at > utc_now_naive())).first()


def confirm(session: Session, pending: PendingRegistration) -> User:
    """Creates the account and forgets every sign-up of that address. Commits."""
    user = User(email=pending.email, hashed_password=pending.hashed_password, display_name=pending.display_name,
                first_name=pending.first_name, last_name=pending.last_name)
    session.add(user)
    session.exec(delete(PendingRegistration).where(PendingRegistration.email == pending.email))
    session.commit()
    session.refresh(user)
    return user


# ==================== Recovering the account ====================

def _fingerprint(user: User) -> str:
    """Changes with the password: what makes a link work only once."""
    return hmac.new(SECRET_KEY.encode("utf-8"), user.hashed_password.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def reset_token(user: User) -> str:
    # No "sub" on purpose: get_current_user() would take it as a session
    return jwt.encode({"purpose": RESET_PURPOSE, "uid": user.id, "fp": _fingerprint(user),
                       "exp": datetime.now(timezone.utc) + timedelta(minutes=RESET_MINUTES)},
                      SECRET_KEY, algorithm=ALGORITHM)


def user_for_reset(session: Session, token: str) -> Optional[User]:
    """Whose link this is, or None if it expired, was used or is not one of ours."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        return None
    if payload.get("purpose") != RESET_PURPOSE:
        return None
    user = session.get(User, payload.get("uid"))
    if user is None or not user.is_active or not hmac.compare_digest(str(payload.get("fp")), _fingerprint(user)):
        return None
    return user


def _accounts_of(session: Session, email: str) -> List[User]:
    """The account with that address, or the ones that only differ in upper and lower case:
    the mail always goes to the address that is saved, never to the one typed."""
    exact = session.exec(select(User).where(User.email == email)).all()
    return list(exact or session.exec(select(User).where(func.lower(User.email) == email.lower())).all())


def request_reset(email: str, ip: str) -> None:
    """After the response: the link to choose another password, if that address has an account."""
    with Session(engine) as session:
        targets = [(user.email, reset_token(user)) for user in _accounts_of(session, email) if user.is_active]
    for address, token in targets:
        _send(address, "Cambia tu contraseña de Habit Tracker",
              "Hola:\n\n"
              f"Para elegir una contraseña nueva para tu cuenta {address}, abre este enlace:\n\n"
              f"{mailer.app_link('reset=' + token)}\n\n"
              "Vale una hora y sirve una sola vez. Al cambiarla se cierran tus sesiones en todos los dispositivos.\n\n"
              "Si no lo pediste, ignora este correo: tu contraseña sigue igual.\n", ip)


# A hash of no password: comparing against it takes as long as against a real one, so an
# address without an account does not answer faster
NO_ACCOUNT_HASH = "$2b$12$1iiRdV5xgpFTkHM8klkvb..8S7BXbj1Oj9X6kc3ex1UAFZtBV12mq"


def waiting_to_confirm(session: Session, email: str, password: str) -> bool:
    """At login, for an address with no account: whether it is one still to be confirmed, and
    with its password (only then may the answer say so)."""
    pending = pending_for(session, email) if mailer.is_configured() else None
    return verify_password(password, pending.hashed_password if pending else NO_ACCOUNT_HASH) and pending is not None
