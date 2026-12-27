"""The places of an account (BACKLOG 33): Escuela, Oficina, Casa… and their own."""
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, update
from sqlmodel import Session, select

from backend.auth import get_current_user
from backend.database import get_session
from backend.models import Board, Place, PomodoroSession, Task, User
from backend.places import ensure_places, own_place
from backend.schemas import PlaceCreate, PlaceListResponse, PlaceResponse, PlaceUpdate

router = APIRouter(tags=["places"])


def _clean_name(session: Session, user_id: int, value: str, exclude_id: Optional[int] = None) -> str:
    name = value.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="El nombre no puede estar vacío")
    query = select(Place.id).where(Place.user_id == user_id, Place.name == name)
    if exclude_id is not None:
        query = query.where(Place.id != exclude_id)
    if session.exec(query).first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Ya tienes un lugar llamado '{name}'")
    return name


def _record_counts(session: Session, user_id: int) -> Dict[int, int]:
    return dict(session.exec(
        select(PomodoroSession.place_id, func.count())
        .where(PomodoroSession.user_id == user_id, PomodoroSession.place_id.is_not(None))
        .group_by(PomodoroSession.place_id)
    ).all())


def _response(place: Place, counts: Dict[int, int]) -> PlaceResponse:
    return PlaceResponse(id=place.id, name=place.name, color=place.color, order=place.order,
                         session_count=counts.get(place.id, 0))


@router.get("", response_model=PlaceListResponse)
def get_places(session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    """The user's places, in their order. The first time, the starting five."""
    ensure_places(session, user.id)
    places = session.exec(select(Place).where(Place.user_id == user.id).order_by(Place.order, Place.id)).all()
    counts = _record_counts(session, user.id)
    return PlaceListResponse(places=[_response(p, counts) for p in places])


@router.post("", response_model=PlaceResponse, status_code=status.HTTP_201_CREATED)
def create_place(body: PlaceCreate, session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    """A new place, at the end."""
    ensure_places(session, user.id)
    last = session.exec(select(func.max(Place.order)).where(Place.user_id == user.id)).one()
    place = Place(user_id=user.id, name=_clean_name(session, user.id, body.name), color=body.color,
                  order=(last or 0) + 1)
    session.add(place)
    session.commit()
    session.refresh(place)
    return _response(place, {})


@router.patch("/{place_id}", response_model=PlaceResponse)
def update_place(place_id: int, body: PlaceUpdate, session: Session = Depends(get_session),
                 user: User = Depends(get_current_user)):
    """Rename, recolor or arrange. Its records follow it: they go by id."""
    place = own_place(session, user.id, place_id)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("name") is not None:
        place.name = _clean_name(session, user.id, changes["name"], exclude_id=place.id)
    if "color" in changes:
        place.color = changes["color"]
    if changes.get("order") is not None:
        place.order = changes["order"]
    session.add(place)
    session.commit()
    session.refresh(place)
    return _response(place, _record_counts(session, user.id))


@router.delete("/{place_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_place(place_id: int, session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    """
    Deletes a place without records; with them, 409: the history would lose it.
    The boards and tasks that had it are left without a place. Nor the last one:
    with none, the starting five would come back.
    """
    place = own_place(session, user.id, place_id)
    count = _record_counts(session, user.id).get(place.id, 0)
    if count:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"'{place.name}' tiene {count} {'registro' if count == 1 else 'registros'} de tiempo: "
                    "puedes cambiarle el nombre, pero no borrarlo")
        )
    if session.exec(select(func.count()).select_from(Place).where(Place.user_id == user.id)).one() <= 1:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Necesitas al menos un lugar")
    for model in (Board, Task):
        session.exec(update(model).where(model.user_id == user.id, model.place_id == place.id).values(place_id=None))
    session.delete(place)
    session.commit()
