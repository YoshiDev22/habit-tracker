"""
Where the work was done (BACKLOG 33). Three levels, the most specific one wins:
the board's place, the task's, and the one of the time record itself. The record
keeps its place when it is saved, so changing a board or a task later never
rewrites the history.
"""
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.models import Board, BoardColumn, Place, Task

DEFAULT_PLACES = (
    ("Escuela", "#3498db"),
    ("Oficina", "#9b59b6"),
    ("Casa", "#27ae60"),
    ("Lugar público", "#e67e22"),
    ("Otro", "#95a5a6"),
)


def ensure_places(session: Session, user_id: int) -> None:
    """The starting five, only once: with none, the account never had them (the
    last one can't be deleted). The unique name stops two requests at a time."""
    if session.exec(select(Place.id).where(Place.user_id == user_id)).first() is not None:
        return
    for order, (name, color) in enumerate(DEFAULT_PLACES):
        session.add(Place(user_id=user_id, name=name, color=color, order=order))
    try:
        session.commit()
    except IntegrityError:
        session.rollback()


def own_place(session: Session, user_id: int, place_id: int) -> Place:
    place = session.exec(select(Place).where(Place.id == place_id, Place.user_id == user_id)).first()
    if not place:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lugar no encontrado")
    return place


def default_place_id(session: Session, task: Optional[Task]) -> Optional[int]:
    """The place a record of this task gets when nobody says otherwise."""
    if task is None:
        return None
    if task.place_id is not None:
        return task.place_id
    return session.exec(
        select(Board.place_id).join(BoardColumn, BoardColumn.board_id == Board.id).where(BoardColumn.id == task.column_id)
    ).first()
