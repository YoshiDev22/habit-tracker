"""
/api/assistants/keys: the keys of Configuración › Asistentes (BACKLOG 55). Only the user's own
session manages them: an assistant's key opens /mcp and none of these.
"""
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlmodel import Session

from backend import api_keys
from backend.auth import get_current_user
from backend.database import get_session
from backend.models import ApiKey, User, utc_now_naive
from backend.routers.auth import require_module
from backend.schemas import ApiKeyCreate, ApiKeyCreated, ApiKeyListResponse, ApiKeyResponse

router = APIRouter(tags=["assistants"])


def _response(row: ApiKey) -> ApiKeyResponse:
    state = "revoked" if row.revoked_at else ("active" if api_keys.is_live(row) else "expired")
    return ApiKeyResponse(id=row.id, name=row.name, key_start=row.key_start, permissions=row.permissions,
                          state=state, created_at=row.created_at, expires_at=row.expires_at,
                          last_used_at=row.last_used_at, revoked_at=row.revoked_at)


@router.get("/keys", response_model=ApiKeyListResponse)
def list_api_keys(session: Session = Depends(get_session), current_user: User = Depends(get_current_user)):
    """The keys of this account: the working ones, and for 30 days the ones that stopped."""
    require_module(session, current_user, "assistants")
    keys = [_response(row) for row in api_keys.list_keys(session, current_user.id)]
    return ApiKeyListResponse(keys=keys, max_active=api_keys.MAX_ACTIVE_KEYS)


@router.post("/keys", response_model=ApiKeyCreated, status_code=status.HTTP_201_CREATED)
def create_api_key(body: ApiKeyCreate, response: Response, session: Session = Depends(get_session),
                   current_user: User = Depends(get_current_user)):
    """Creates a key. `key` comes whole only here: afterwards nobody can read it again."""
    require_module(session, current_user, "assistants")
    active = [row for row in api_keys.list_keys(session, current_user.id) if api_keys.is_live(row)]
    if len(active) >= api_keys.MAX_ACTIVE_KEYS:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"Ya tienes {api_keys.MAX_ACTIVE_KEYS} claves activas. "
                                   "Revoca una para crear otra.")
    row, key = api_keys.create_key(session, current_user.id, body.name, body.permissions, body.days)
    response.headers["Cache-Control"] = "no-store"
    return ApiKeyCreated(**_response(row).model_dump(), key=key)


@router.delete("/keys/{key_id}", response_model=ApiKeyResponse)
def revoke_api_key(key_id: int, session: Session = Depends(get_session),
                   current_user: User = Depends(get_current_user)):
    """Revokes a key: its next request is a 401. It works with the module off too, since
    turning an assistant off must never depend on a setting."""
    row = session.get(ApiKey, key_id)
    if row is None or row.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Esa clave no existe")
    if row.revoked_at is None:
        row.revoked_at = utc_now_naive()
        session.add(row)
        session.commit()
        session.refresh(row)
    return _response(row)
