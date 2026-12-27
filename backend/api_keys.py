"""
Keys for AI assistants (BACKLOG 55, phase 1): one per assistant, read only.

A key opens /mcp and nothing else (backend/routers/mcp.py): the API only takes the session's
JWT, and /mcp only takes a key. Of the key itself only its SHA-256 is stored, so nobody can
read it back, not even from a copy of the database; it is shown once, when it is created. A
plain hash is enough here, unlike for a password: 32 random bytes cannot be guessed.

A key stops working when it is revoked or expires, when the account is deactivated or on its
way out, and when the module is off. What stopped working stays in the list KEEP_DAYS more, so
the user can see why an assistant went quiet, and then its row goes away.
"""
import hashlib
import secrets
from datetime import timedelta
from typing import List, Optional

from sqlmodel import Session, select

from backend.models import ApiKey, User, utc_now_naive

PREFIX = "ht_"
SHOWN_CHARS = 9                       # the visible start: "ht_" and 6 of its 43 characters
# What a key can be allowed to read, in the order the form shows them
PERMISSIONS = ("tasks", "time", "habits", "metrics")
DAYS_VALID = (30, 90, 365)
DEFAULT_DAYS_VALID = 90
MAX_ACTIVE_KEYS = 5
KEEP_DAYS = 30
# Like users.last_seen_at: a write per request would be too many
LAST_USED_EVERY = timedelta(minutes=1)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def is_live(row: ApiKey) -> bool:
    return row.revoked_at is None and row.expires_at > utc_now_naive()


def list_keys(session: Session, user_id: int) -> List[ApiKey]:
    """The working ones first, and the newest first inside each group."""
    _forget_old(session, user_id)
    rows = session.exec(select(ApiKey).where(ApiKey.user_id == user_id).order_by(ApiKey.id.desc())).all()
    return sorted(rows, key=lambda row: not is_live(row))


def create_key(session: Session, user_id: int, name: str, permissions: List[str], days: int) -> tuple:
    """The new row and the whole key, which exists only in this answer."""
    key = PREFIX + secrets.token_urlsafe(32)
    now = utc_now_naive()
    row = ApiKey(user_id=user_id, name=name, key_hash=hash_key(key), key_start=key[:SHOWN_CHARS],
                 permissions=[p for p in PERMISSIONS if p in permissions],
                 created_at=now, expires_at=now + timedelta(days=days))
    session.add(row)
    session.commit()
    session.refresh(row)
    return row, key


def find_key(session: Session, key: str) -> Optional[ApiKey]:
    return session.exec(select(ApiKey).where(ApiKey.key_hash == hash_key(key))).first()


def revoke_all(session: Session, user: User) -> None:
    """Closing the account's other sessions closes its assistants too. Does not commit: it
    goes with the change that closes them."""
    now = utc_now_naive()
    for row in session.exec(select(ApiKey).where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None))).all():
        row.revoked_at = now
        session.add(row)


def mark_used(session: Session, row: ApiKey) -> None:
    now = utc_now_naive()
    if row.last_used_at is not None and now - row.last_used_at < LAST_USED_EVERY:
        return
    row.last_used_at = now
    session.add(row)
    session.commit()
    session.refresh(row)


def _forget_old(session: Session, user_id: int) -> None:
    limit = utc_now_naive() - timedelta(days=KEEP_DAYS)
    old = [row for row in session.exec(select(ApiKey).where(ApiKey.user_id == user_id)).all()
           if (row.revoked_at or row.expires_at) < limit]
    for row in old:
        session.delete(row)
    if old:
        session.commit()
