from datetime import date as date_type, datetime, timedelta, timezone
from typing import Optional, Dict
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.database import get_session
from backend.models import User, Project, Task, PomodoroSession, utc_now_naive
from backend.schemas import (
    PomodoroSessionCreate,
    PomodoroSessionUpdate,
    PomodoroSessionResponse,
    PomodoroSessionListResponse,
    PomodoroStatsResponse,
)
from backend.auth import get_current_user
from backend.dates import resolve_client_today
from backend.habit_time import rule_today, sync_rules

router = APIRouter(tags=["pomodoro"])

# Un minuto de margen: el reloj del dispositivo y el del servidor no siempre coinciden
FUTURE_MARGIN = timedelta(minutes=1)
FUTURE_HOURS_MESSAGE = "No puedes poner horas futuras: la hora de fin todavía no llega."


def _refuse_future_hours(ended_at: datetime) -> None:
    """400 si la hora de fin es posterior a ahora (más el margen). Las horas llegan en
    UTC; con o sin zona, se comparan en UTC naive, como se guardan."""
    if ended_at.tzinfo is not None:
        ended_at = ended_at.astimezone(timezone.utc).replace(tzinfo=None)
    if ended_at > utc_now_naive() + FUTURE_MARGIN:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=FUTURE_HOURS_MESSAGE)



def _session_by_key(session: Session, user_id: int, key: str) -> Optional[PomodoroSession]:
    return session.exec(
        select(PomodoroSession).where(
            PomodoroSession.user_id == user_id,
            PomodoroSession.idempotency_key == key,
        )
    ).first()


@router.post("", response_model=PomodoroSessionResponse, status_code=status.HTTP_201_CREATED)
def create_pomodoro_session(
    session_in: PomodoroSessionCreate,
    response: Response,
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Registra una sesión de pomodoro ya finalizada (el timer vive en el
    cliente; este endpoint solo persiste el resultado).

    Con `idempotency_key`, reenviar la misma sesión no la duplica: responde
    200 con la que ya estaba guardada (201 solo al crearla).
    """
    key = session_in.idempotency_key
    # Antes que cualquier validación: la sesión guardada ya pasó por ellas, y
    # un reintento no debe fallar porque, por ejemplo, su tarea se borró
    # después de guardarla.
    if key:
        existing = _session_by_key(session, current_user.id, key)
        if existing:
            response.status_code = status.HTTP_200_OK
            saved = PomodoroSessionResponse.model_validate(existing)
            # The first try may have saved the time and failed before marking its habit
            sync_rules(session, current_user, {saved.session_date}, rule_today(session, current_user, today))
            return saved

    if session_in.duration_seconds <= 0 or session_in.duration_seconds > 86400:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="duration_seconds fuera de rango"
        )

    # "stopwatch": la midió el cronómetro, que cuenta hacia arriba y no tiene
    # duración planeada (planned_seconds llega en 0). Se guarda con mode
    # "focus" a propósito: toda la agregación filtra por ese modo, así que un
    # modo propio dejaría su tiempo fuera de los totales.
    source = session_in.source or "timer"
    if source not in ("timer", "manual", "stopwatch"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="source debe ser 'timer', 'manual' o 'stopwatch'"
        )

    # Vale para cualquier origen: una sesión que termina antes de empezar no es
    # algo que el usuario pueda corregir, es un error de quien la manda.
    if session_in.ended_at <= session_in.started_at:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La hora de fin debe ser posterior a la de inicio"
        )

    if source == "manual":
        # Un día de margen: session_date es la fecha LOCAL del usuario y puede
        # ir por delante de la del servidor según su huso horario.
        if session_in.session_date > date_type.today() + timedelta(days=1):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No se puede registrar trabajo en una fecha futura"
            )
        # Y la hora: hoy, pero más tarde que ahora, tampoco. Solo lo que escribe el
        # usuario: el timer manda su propia hora, y si el reloj del dispositivo va
        # adelantado, rechazarla haría que la cola de reenvío no la guardara nunca
        _refuse_future_hours(session_in.ended_at)

    if session_in.project_id is not None:
        project = session.exec(
            select(Project).where(
                Project.id == session_in.project_id,
                Project.user_id == current_user.id
            )
        ).first()
        if not project:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Proyecto no encontrado"
            )

    project_id = session_in.project_id
    if session_in.task_id is not None:
        task = session.exec(
            select(Task).where(
                Task.id == session_in.task_id,
                Task.user_id == current_user.id
            )
        ).first()
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tarea no encontrada"
            )
        # El tiempo es de la tarea: cuenta en el proyecto de la tarea, sea cual
        # sea el que mandó el cliente
        project_id = task.project_id

    new_session = PomodoroSession(
        user_id=current_user.id,
        project_id=project_id,
        task_id=session_in.task_id,
        session_date=session_in.session_date,
        started_at=session_in.started_at,
        ended_at=session_in.ended_at,
        duration_seconds=session_in.duration_seconds,
        # `or 1500` convertía un 0 legítimo en 25 minutos: el cronómetro manda
        # 0 porque no tiene duración planeada.
        planned_seconds=1500 if session_in.planned_seconds is None else session_in.planned_seconds,
        mode=session_in.mode or "focus",
        was_completed=session_in.was_completed if session_in.was_completed is not None else True,
        note=session_in.note,
        source=source,
        idempotency_key=key,
        needs_review=bool(session_in.needs_review),
    )
    session.add(new_session)
    try:
        session.commit()
    except IntegrityError:
        # Dos envíos de la misma sesión a la vez: los dos pasaron la búsqueda
        # de arriba y el índice único frenó al segundo. Gana el primero.
        session.rollback()
        existing = _session_by_key(session, current_user.id, key) if key else None
        if not existing:
            raise
        response.status_code = status.HTTP_200_OK
        return PomodoroSessionResponse.model_validate(existing)
    session.refresh(new_session)
    saved = PomodoroSessionResponse.model_validate(new_session)
    sync_rules(session, current_user, {saved.session_date}, rule_today(session, current_user, today))

    return saved


@router.get("", response_model=PomodoroSessionListResponse)
def get_pomodoro_sessions(
    date_from: Optional[date_type] = None,
    date_to: Optional[date_type] = None,
    project_id: Optional[int] = None,
    task_id: Optional[int] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """Lista las sesiones de pomodoro del usuario, más recientes primero.
    task_id deja solo las de esa tarea (el historial del detalle de tarjeta)."""
    query = select(PomodoroSession).where(PomodoroSession.user_id == current_user.id)

    if date_from:
        query = query.where(PomodoroSession.session_date >= date_from)
    if date_to:
        query = query.where(PomodoroSession.session_date <= date_to)
    if project_id is not None:
        query = query.where(PomodoroSession.project_id == project_id)
    if task_id is not None:
        query = query.where(PomodoroSession.task_id == task_id)

    sessions = session.exec(query.order_by(PomodoroSession.started_at.desc())).all()

    return PomodoroSessionListResponse(
        sessions=[PomodoroSessionResponse.model_validate(s) for s in sessions],
        total=len(sessions)
    )


@router.get("/review", response_model=PomodoroSessionListResponse)
def get_sessions_to_review(
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """Las sesiones por confirmar (needs_review) del usuario, de cualquier fecha:
    lo que cuenta la campanita. Las más recientes primero."""
    sessions = session.exec(
        select(PomodoroSession).where(
            PomodoroSession.user_id == current_user.id,
            PomodoroSession.needs_review == True,  # noqa: E712
        ).order_by(PomodoroSession.started_at.desc())
    ).all()
    return PomodoroSessionListResponse(
        sessions=[PomodoroSessionResponse.model_validate(s) for s in sessions],
        total=len(sessions),
    )


@router.get("/stats", response_model=PomodoroStatsResponse)
def get_pomodoro_stats(
    date_from: Optional[date_type] = None,
    date_to: Optional[date_type] = None,
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Estadísticas agregadas de pomodoros (solo mode='focus').
    Agregación en Python, igual que calculate_stats() en habits.py.
    `today` es la fecha LOCAL del cliente (ver backend/dates.py): con la del
    servidor, today_seconds se reiniciaría a medianoche UTC y no a la del usuario.
    """
    today = resolve_client_today(today)

    query = select(PomodoroSession).where(
        PomodoroSession.user_id == current_user.id,
        PomodoroSession.mode == "focus"
    )
    if date_from:
        query = query.where(PomodoroSession.session_date >= date_from)
    if date_to:
        query = query.where(PomodoroSession.session_date <= date_to)

    sessions = session.exec(query).all()

    total_seconds = 0
    today_seconds = 0
    by_project: Dict[str, int] = {}
    by_date: Dict[str, int] = {}

    for s in sessions:
        total_seconds += s.duration_seconds
        if s.session_date == today:
            today_seconds += s.duration_seconds

        project_key = str(s.project_id) if s.project_id is not None else "sin_proyecto"
        by_project[project_key] = by_project.get(project_key, 0) + s.duration_seconds

        date_key = str(s.session_date)
        by_date[date_key] = by_date.get(date_key, 0) + s.duration_seconds

    return PomodoroStatsResponse(
        total_seconds=total_seconds,
        session_count=len(sessions),
        today_seconds=today_seconds,
        by_project=by_project,
        by_date=by_date,
    )


@router.patch("/{session_id}", response_model=PomodoroSessionResponse)
def update_pomodoro_session(
    session_id: int,
    session_in: PomodoroSessionUpdate,
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Corrige una sesión ya registrada: tarea, fecha, horas, duración o nota.
    El origen no se toca. El proyecto sigue a la tarea: pasar el registro a
    una tarea de otro proyecto lo pasa también a ese proyecto.
    """
    pomodoro_session = session.exec(
        select(PomodoroSession).where(
            PomodoroSession.id == session_id,
            PomodoroSession.user_id == current_user.id
        )
    ).first()

    if not pomodoro_session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Registro no encontrado"
        )

    update_data = session_in.model_dump(exclude_unset=True)
    days = {pomodoro_session.session_date}

    if update_data.get("task_id") is not None:
        task = session.exec(
            select(Task).where(
                Task.id == update_data["task_id"],
                Task.user_id == current_user.id
            )
        ).first()
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tarea no encontrada"
            )
        pomodoro_session.project_id = task.project_id

    for field, value in update_data.items():
        setattr(pomodoro_session, field, value)

    # Corregir horas o duración es contestar cuánto se trabajó: ya no está por
    # confirmar (salvo que el PATCH diga explícitamente lo contrario)
    if "needs_review" not in update_data and {"duration_seconds", "started_at", "ended_at"} & update_data.keys():
        pomodoro_session.needs_review = False

    # Se valida el resultado del merge, no lo que vino en el cuerpo: un PATCH
    # parcial puede dejar la sesión inconsistente combinándose con lo que ya
    # había guardado.
    if pomodoro_session.duration_seconds <= 0 or pomodoro_session.duration_seconds > 86400:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="duration_seconds fuera de rango"
        )
    if pomodoro_session.ended_at <= pomodoro_session.started_at:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La hora de fin debe ser posterior a la de inicio"
        )
    if pomodoro_session.session_date > date_type.today() + timedelta(days=1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se puede registrar trabajo en una fecha futura"
        )
    # Corregir las horas a algo que todavía no pasa, no (cambiar solo la nota o la
    # tarea de un registro no mira la hora)
    if {"duration_seconds", "started_at", "ended_at"} & update_data.keys():
        _refuse_future_hours(pomodoro_session.ended_at)

    session.add(pomodoro_session)
    session.commit()
    session.refresh(pomodoro_session)
    saved = PomodoroSessionResponse.model_validate(pomodoro_session)
    # The day it was on and the one it is on now
    sync_rules(session, current_user, days | {saved.session_date}, rule_today(session, current_user, today),
               can_unmark=True)

    return saved


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_pomodoro_session(
    session_id: int,
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """Elimina una sesión de pomodoro registrada."""
    pomodoro_session = session.exec(
        select(PomodoroSession).where(
            PomodoroSession.id == session_id,
            PomodoroSession.user_id == current_user.id
        )
    ).first()

    if not pomodoro_session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesión no encontrada"
        )

    day = pomodoro_session.session_date
    session.delete(pomodoro_session)
    session.commit()
    sync_rules(session, current_user, {day}, rule_today(session, current_user, today), can_unmark=True)
