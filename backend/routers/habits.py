from dataclasses import dataclass, field
from datetime import date as date_type, timedelta
from typing import Optional, Dict, List, Set
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlmodel import Session, select

from backend.database import get_session
from backend.models import User, HabitEntry, Habit, HabitNote, Project, StreakPause, Tag, utc_now_naive
from backend.schemas import (
    MAX_HABITS_PER_DAY,
    HabitEntryCreate,
    HabitEntryResponse,
    HabitMark,
    HabitStats,
    UserHabitsResponse,
    HabitData,
    HabitCreate,
    HabitUpdate,
    HabitResponse,
    HabitListResponse,
    HabitReportItem,
    HabitReportResponse,
    HabitExportRow,
    HabitExportResponse,
    MAX_HABIT_EXPORT_DAYS,
    StreakResponse,
    DeleteImpact,
    PauseCreate,
    PauseResponse,
    PauseListResponse,
    HabitNoteUpdate,
    HabitNoteResponse,
    HabitNoteListResponse,
    MAX_HABIT_NOTES_RANGE_DAYS,
    HabitTimeRuleUpdate,
    HabitTimeRuleResponse,
    HabitTimeRuleListResponse,
    HabitTimeProgressResponse,
)
from backend.auth import get_current_user
from backend.dates import resolve_client_today
from backend.days import holiday_rest_days
from backend.habit_time import (
    forget_marks, progress as time_progress, record_manual, remove_rule, rule_today, rules as time_rules, set_rule,
    sync_rules,
)

router = APIRouter(tags=["habits"])

HABIT_FIELDS = ["study", "capoeira", "reading", "diet", "others"]


@router.get("", response_model=UserHabitsResponse)
def get_habits(
    month: Optional[int] = None,
    year: Optional[int] = None,
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Obtiene todos los hábitos del usuario, opcionalmente filtrados por mes/año.
    `today` es la fecha LOCAL del cliente, para la racha (ver backend/dates.py).
    """
    query = select(HabitEntry).where(HabitEntry.user_id == current_user.id)
    
    if month and year:
        # Filtrar por mes específico
        start_date = date_type(year, month, 1)
        if month == 12:
            end_date = date_type(year + 1, 1, 1)
        else:
            end_date = date_type(year, month + 1, 1)
        
        query = query.where(
            HabitEntry.entry_date >= start_date,
            HabitEntry.entry_date < end_date
        )
    
    entries = session.exec(query.order_by(HabitEntry.entry_date.desc())).all()
    
    # Calcular estadísticas del mes actual
    stats = calculate_stats(current_user.id, month, year, session)
    
    # Racha y protectores
    walk = calculate_streak(current_user.id, session, current_user, resolve_client_today(today))
    
    # Convertir a formato de respuesta
    entries_response = [
        {
            "id": e.id,
            "date": str(e.entry_date),
            "habits_data": e.habits_data or {}
        }
        for e in entries
    ]
    
    return UserHabitsResponse(
        entries=entries_response,
        stats=stats,
        **_streak_payload(walk)
    )


@router.delete("/delete-habit")
def delete_habit(
    request: dict,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Elimina un hábito específico de todos los registros del usuario
    """
    habit_key = request.get('habit_key')
    if not habit_key:
        raise HTTPException(status_code=400, detail="Se requiere el nombre del hábito")
    
    # Buscar todas las entradas del usuario
    entries = session.exec(
        select(HabitEntry).where(HabitEntry.user_id == current_user.id)
    ).all()
    
    # Eliminar el hábito de cada entrada
    for entry in entries:
        if entry.habits_data and habit_key in entry.habits_data:
            entry.habits_data = {k: v for k, v in entry.habits_data.items() if k != habit_key}
            session.add(entry)
    forget_marks(session, current_user.id, habit_key)
    
    session.commit()
    
    return {"message": f"Hábito '{habit_key}' eliminado de todos los registros"}


@router.post("")
def save_habits(
    habit_entry: HabitEntryCreate,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Guarda o actualiza los hábitos de un día específico
    """
    # Ya viene como diccionario del esquema
    habits_dict = habit_entry.habits
    
    # Buscar si ya existe entrada para esta fecha
    existing_entry = session.exec(
        select(HabitEntry).where(
            HabitEntry.user_id == current_user.id,
            HabitEntry.entry_date == habit_entry.date
        )
    ).first()
    
    # A rule leaves alone what the user unmarked here (backend/habit_time.py)
    before = (existing_entry.habits_data or {}) if existing_entry else {}
    for key in {*before, *habits_dict}:
        record_manual(session, current_user.id, key, habit_entry.date,
                      done=bool(habits_dict.get(key)), was_done=bool(before.get(key)))

    if existing_entry:
        # Actualizar existente
        existing_entry.habits_data = habits_dict
        session.commit()
        session.refresh(existing_entry)
    else:
        # Crear nueva entrada
        new_entry = HabitEntry(
            user_id=current_user.id,
            entry_date=habit_entry.date,
            habits_data=habits_dict
        )
        session.add(new_entry)
        session.commit()
        session.refresh(new_entry)
        existing_entry = new_entry
    
    # Devolver como diccionario
    return {
        "id": existing_entry.id,
        "date": str(existing_entry.entry_date),
        "habits_data": existing_entry.habits_data or {}
    }


@router.patch("/day/{entry_date}")
def mark_habit(
    entry_date: date_type,
    mark: HabitMark,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Marca o desmarca UN hábito en un día, sin tocar los demás de ese día.
    Es lo que usa la pantalla: mandar el día completo pisaba lo que ella no
    mostraba (hábitos ocultos, o lo que otro dispositivo guardó entretanto).
    El hábito puede estar oculto, pero tiene que ser del usuario.
    """
    habit = session.exec(
        select(Habit).where(Habit.user_id == current_user.id, Habit.key == mark.habit_key)
    ).first()
    if not habit:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hábito no encontrado")

    entry = session.exec(
        select(HabitEntry).where(
            HabitEntry.user_id == current_user.id,
            HabitEntry.entry_date == entry_date
        )
    ).first()
    data = dict(entry.habits_data or {}) if entry else {}
    was_done = bool(data.get(mark.habit_key))
    if mark.done:
        data[mark.habit_key] = True
    else:
        data.pop(mark.habit_key, None)
    if len(data) > MAX_HABITS_PER_DAY:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Un día admite como máximo {MAX_HABITS_PER_DAY} hábitos"
        )
    # A rule leaves alone what the user unmarked by hand (backend/habit_time.py)
    record_manual(session, current_user.id, mark.habit_key, entry_date, done=mark.done, was_done=was_done)

    if entry:
        # Reasignar el dict completo: mutarlo in-place no lo detecta SQLAlchemy
        entry.habits_data = data
    else:
        entry = HabitEntry(user_id=current_user.id, entry_date=entry_date, habits_data=data)
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return {"id": entry.id, "date": str(entry.entry_date), "habits_data": entry.habits_data or {}}


# ==================== Notas por día (1.25) ====================

@router.get("/notes", response_model=HabitNoteListResponse)
def get_habit_notes(
    date_from: date_type,
    date_to: date_type,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """Las notas de los hábitos en un rango de fechas locales (hasta un año): el
    calendario las pide por mes."""
    if date_from > date_to:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="date_from no puede ser posterior a date_to")
    if (date_to - date_from).days + 1 > MAX_HABIT_NOTES_RANGE_DAYS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"El rango no puede pasar de {MAX_HABIT_NOTES_RANGE_DAYS} días")
    notes = session.exec(select(HabitNote).where(
        HabitNote.user_id == current_user.id, HabitNote.entry_date >= date_from, HabitNote.entry_date <= date_to,
    ).order_by(HabitNote.entry_date, HabitNote.habit_key)).all()
    return HabitNoteListResponse(notes=[HabitNoteResponse(habit_key=n.habit_key, date=n.entry_date, text=n.text)
                                        for n in notes])


@router.put("/notes/{entry_date}/{habit_key}", response_model=Optional[HabitNoteResponse])
def put_habit_note(
    entry_date: date_type,
    habit_key: str,
    body: HabitNoteUpdate,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """Escribe (o cambia) la nota de un hábito en un día; vacía, la borra y
    devuelve null. El hábito tiene que ser del usuario (puede estar oculto).
    No toca el registro del día: la racha y el cumplimiento no cambian."""
    habit = session.exec(
        select(Habit).where(Habit.user_id == current_user.id, Habit.key == habit_key)
    ).first()
    if not habit:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hábito no encontrado")
    note = session.exec(select(HabitNote).where(
        HabitNote.user_id == current_user.id, HabitNote.habit_key == habit_key,
        HabitNote.entry_date == entry_date)).first()
    text = " ".join(body.text.split())
    if not text:
        if note:
            session.delete(note)
            session.commit()
        return None
    if note is None:
        note = HabitNote(user_id=current_user.id, habit_key=habit_key, entry_date=entry_date, text=text)
    else:
        note.text = text
        note.updated_at = utc_now_naive()
    session.add(note)
    session.commit()
    return HabitNoteResponse(habit_key=note.habit_key, date=note.entry_date, text=note.text)


@router.get("/stats", response_model=HabitStats)
def get_stats(
    month: Optional[int] = None,
    year: Optional[int] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Obtiene estadísticas de hábitos
    """
    return calculate_stats(current_user.id, month, year, session)


@router.get("/streak")
def get_streak(
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Obtiene la racha actual de días consecutivos, con sus protectores.
    `today` es la fecha LOCAL del cliente (ver backend/dates.py).
    """
    walk = calculate_streak(current_user.id, session, current_user, resolve_client_today(today))
    return StreakResponse(**_streak_payload(walk))


@router.get("/report", response_model=HabitReportResponse)
def get_habit_report(
    date_from: date_type,
    date_to: date_type,
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Cuántos días se hizo cada hábito activo en el rango (fechas LOCALES,
    incluidas), con su racha actual y su récord. `today` es la fecha local del
    cliente (ver backend/dates.py).
    """
    if date_from > date_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="date_from no puede ser posterior a date_to"
        )
    today = resolve_client_today(today)
    rest_days = set(current_user.rest_days or [])
    # Vacaciones y festivos que descansa: congelan la racha y no "tocaban"
    paused = _frozen_days(session, current_user.id, today)

    # Todo el historial hasta hoy: el récord puede ser de hace meses
    entries = session.exec(
        select(HabitEntry).where(
            HabitEntry.user_id == current_user.id,
            HabitEntry.entry_date <= today
        )
    ).all()
    done_by_key: Dict[str, Set[date_type]] = {}
    any_done: Set[date_type] = set()
    for entry in entries:
        for key, value in (entry.habits_data or {}).items():
            if value:
                done_by_key.setdefault(key, set()).add(entry.entry_date)
        if _is_done_day(entry.habits_data):
            any_done.add(entry.entry_date)

    last_day = min(date_to, today)
    days_elapsed = (last_day - date_from).days + 1 if last_day >= date_from else 0
    rest_elapsed = sum(
        1 for i in range(days_elapsed)
        if (date_from + timedelta(days=i)).weekday() in rest_days
    )
    # Los días en pausa tampoco tocaban (los que ya eran de descanso no se cuentan dos veces)
    paused_elapsed = sum(
        1 for i in range(days_elapsed)
        if (date_from + timedelta(days=i)) in paused
        and (date_from + timedelta(days=i)).weekday() not in rest_days
    )
    in_range = lambda dates: sum(1 for d in dates if date_from <= d <= date_to)

    habits = session.exec(
        select(Habit).where(Habit.user_id == current_user.id, Habit.is_active == True)
        .order_by(Habit.order, Habit.id)
    ).all()
    items = []
    for habit in habits:
        done = done_by_key.get(habit.key, set())
        walk = _walk_streak(done, rest_days, today, paused)
        items.append(HabitReportItem(
            key=habit.key,
            label=habit.label,
            icon=habit.icon,
            color=habit.color,
            days_done=in_range(done),
            current_streak=walk.current,
            best_streak=walk.best,
        ))

    overall = _walk_streak(any_done, rest_days, today, paused)
    return HabitReportResponse(
        days_elapsed=days_elapsed,
        rest_days_elapsed=rest_elapsed,
        paused_days_elapsed=paused_elapsed,
        active_days=in_range(any_done),
        streak=overall.current,
        best_streak=overall.best,
        streak_shields=overall.shields,
        habits=items,
    )


@router.get("/export", response_model=HabitExportResponse)
def export_habits(
    date_from: date_type,
    date_to: date_type,
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Los hábitos de un rango para el CSV de Reportes: una fila por día y hábito,
    con si se hizo y por qué un día sin nada no cuenta como perdido (descanso,
    vacaciones o escudo, con la misma regla que el calendario: _walk_streak).
    Solo hasta `today` (la fecha local del cliente): los días que no han llegado
    no tienen nada que exportar. Hasta un año por export.
    """
    if date_from > date_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="date_from no puede ser posterior a date_to"
        )
    if (date_to - date_from).days + 1 > MAX_HABIT_EXPORT_DAYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"El rango no puede pasar de {MAX_HABIT_EXPORT_DAYS} días"
        )
    today = resolve_client_today(today)
    last_day = min(date_to, today)
    if last_day < date_from:
        return HabitExportResponse(date_from=date_from, date_to=date_to, rows=[])

    rest_days = set(current_user.rest_days or [])
    paused = _paused_days(session, current_user.id)
    holidays = _holiday_days(session, current_user.id, today)
    # Todo el historial hasta hoy: los escudos se ganan desde el principio de la racha
    entries = session.exec(
        select(HabitEntry).where(HabitEntry.user_id == current_user.id, HabitEntry.entry_date <= today)
    ).all()
    by_date = {e.entry_date: (e.habits_data or {}) for e in entries}
    done_dates = {d for d, data in by_date.items() if _is_done_day(data)}
    protected = set(_walk_streak(done_dates, rest_days, today, paused | set(holidays)).protected)
    notes = {(n.entry_date, n.habit_key): n.text for n in session.exec(select(HabitNote).where(
        HabitNote.user_id == current_user.id, HabitNote.entry_date >= date_from,
        HabitNote.entry_date <= last_day)).all()}

    # Los activos, más los ocultos con algún registro en el rango (como el calendario)
    with_records = {
        key for d, data in by_date.items() if date_from <= d <= last_day
        for key, value in data.items() if value
    }
    habits = [
        h for h in session.exec(
            select(Habit).where(Habit.user_id == current_user.id).order_by(Habit.order, Habit.id)
        ).all()
        if h.is_active or h.key in with_records
    ]

    rows: List[HabitExportRow] = []
    day = date_from
    while day <= last_day:
        data = by_date.get(day, {})
        if day == today:
            kind = "hoy"
        elif day.weekday() in rest_days:
            kind = "descanso"
        elif day in paused:
            kind = "vacaciones"
        elif day in holidays:
            kind = "festivo"
        elif day in protected:
            kind = "escudo"
        else:
            kind = ""
        for habit in habits:
            rows.append(HabitExportRow(
                date=day, habit_key=habit.key, label=habit.label, icon=habit.icon,
                done=bool(data.get(habit.key)), day_kind=kind, note=notes.get((day, habit.key), ""),
            ))
        day += timedelta(days=1)
    return HabitExportResponse(date_from=date_from, date_to=date_to, rows=rows)


# ==================== Endpoints: Definición de Hábitos ====================

@router.get("/definitions", response_model=HabitListResponse)
def get_habit_definitions(
    include_inactive: bool = False,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Lista los hábitos definidos por el usuario.
    Por defecto solo devuelve los activos (is_active=True).
    Usa include_inactive=true para ver también los archivados.
    """
    query = select(Habit).where(Habit.user_id == current_user.id)

    if not include_inactive:
        query = query.where(Habit.is_active == True)

    habits = session.exec(query.order_by(Habit.order, Habit.id)).all()

    return HabitListResponse(
        habits=[HabitResponse.model_validate(h) for h in habits],
        total=len(habits)
    )


# ==================== Pausa por vacaciones ====================
# Fundamento en docs/referencias.md: una racha cortada por algo que no es culpa de
# uno hace abandonar; las apps de hábitos dan la pausa gratis.

@router.get("/pauses", response_model=PauseListResponse)
def list_pauses(
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """Las pausas del usuario, de la más antigua a la más reciente."""
    pauses = session.exec(
        select(StreakPause).where(StreakPause.user_id == current_user.id).order_by(StreakPause.start_date)
    ).all()
    return PauseListResponse(pauses=[PauseResponse.model_validate(p) for p in pauses])


@router.post("/pauses", response_model=PauseResponse, status_code=status.HTTP_201_CREATED)
def create_pause(
    pause_in: PauseCreate,
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Programa una pausa: empieza hoy o después (para días pasados están los
    escudos), dura hasta 30 días y no se cruza con otra. `today` es la fecha LOCAL
    del cliente (ver backend/dates.py).
    """
    today = resolve_client_today(today)
    if pause_in.start_date < today:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="La pausa empieza hoy o después: para los días que ya pasaron están los escudos"
        )
    overlap = session.exec(
        select(StreakPause).where(
            StreakPause.user_id == current_user.id,
            StreakPause.start_date <= pause_in.end_date,
            StreakPause.end_date >= pause_in.start_date
        )
    ).first()
    if overlap:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Se cruza con tu pausa del {overlap.start_date:%d/%m} al {overlap.end_date:%d/%m}"
        )
    pause = StreakPause(user_id=current_user.id, start_date=pause_in.start_date, end_date=pause_in.end_date)
    session.add(pause)
    session.commit()
    session.refresh(pause)
    return PauseResponse.model_validate(pause)


@router.delete("/pauses/{pause_id}", status_code=status.HTTP_204_NO_CONTENT)
def cancel_pause(
    pause_id: int,
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Cancela una pausa que aún no empieza, o termina antes una en curso (queda
    hasta ayer). Una pausa ya terminada no se toca: es parte del historial y
    borrarla convertiría esos días en fallados.
    """
    pause = session.exec(
        select(StreakPause).where(StreakPause.id == pause_id, StreakPause.user_id == current_user.id)
    ).first()
    if not pause:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pausa no encontrada")
    today = resolve_client_today(today)
    if pause.end_date < today:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Esa pausa ya terminó y queda en tu historial"
        )
    if pause.start_date >= today:
        session.delete(pause)
    else:
        pause.end_date = today - timedelta(days=1)
        session.add(pause)
    session.commit()


@router.get("/month-habits", response_model=HabitListResponse)
def get_month_habits(
    year: int = Query(ge=2000, le=2100),
    month: int = Query(ge=1, le=12),
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Los hábitos que se muestran en un mes: los activos más los ocultos con algún
    registro en ese mes, en orden (order, id). Es la fuente de los puntos, la
    leyenda, "Este mes" y el popover: ocultar un hábito no cambia cómo se ve un mes
    en el que lo hiciste.
    """
    start = date_type(year, month, 1)
    end = date_type(year + 1, 1, 1) if month == 12 else date_type(year, month + 1, 1)
    entries = session.exec(
        select(HabitEntry).where(
            HabitEntry.user_id == current_user.id,
            HabitEntry.entry_date >= start,
            HabitEntry.entry_date < end
        )
    ).all()
    with_records = {k for e in entries for k, v in (e.habits_data or {}).items() if v}
    habits = session.exec(
        select(Habit).where(Habit.user_id == current_user.id).order_by(Habit.order, Habit.id)
    ).all()
    shown = [HabitResponse.model_validate(h) for h in habits if h.is_active or h.key in with_records]
    return HabitListResponse(habits=shown, total=len(shown))


@router.post("/definitions", response_model=HabitResponse, status_code=status.HTTP_201_CREATED)
def create_habit_definition(
    habit_in: HabitCreate,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Crea un nuevo hábito para el usuario.
    La clave (key) debe ser única por usuario.
    Si ya existe un hábito con esa key (activo o inactivo), devuelve 409.
    """
    # Verificar que la key no esté duplicada para este usuario
    existing = session.exec(
        select(Habit).where(
            Habit.user_id == current_user.id,
            Habit.key == habit_in.key
        )
    ).first()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe un hábito con la clave '{habit_in.key}' para este usuario"
        )

    new_habit = Habit(
        user_id=current_user.id,
        key=habit_in.key,
        label=habit_in.label,
        icon=habit_in.icon,
        color=habit_in.color,
        order=habit_in.order if habit_in.order is not None else _next_habit_order(session, current_user.id),
        is_active=True,
    )
    session.add(new_habit)
    session.commit()
    session.refresh(new_habit)

    return HabitResponse.model_validate(new_habit)


def _next_habit_order(session: Session, user_id: int) -> int:
    """Un hábito nuevo va detrás de todos, ocultos incluidos: así no mueve el lugar
    de ninguno. Los de antes tienen order 0 y se desempatan por id, que es su orden
    de creación."""
    orders = session.exec(select(Habit.order).where(Habit.user_id == user_id)).all()
    return max(orders, default=-1) + 1


@router.get("/definitions/{habit_id}/delete-impact", response_model=DeleteImpact)
def get_delete_impact(
    habit_id: int,
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Cómo cambiarían la racha y el récord si se borrara este hábito: borrar quita
    su clave de todos los días, y un día en que fue lo único hecho pasa a fallado.
    `today` es la fecha LOCAL del cliente (ver backend/dates.py).
    """
    habit = session.exec(
        select(Habit).where(Habit.id == habit_id, Habit.user_id == current_user.id)
    ).first()
    if not habit:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hábito no encontrado")

    today = resolve_client_today(today)
    rest_days = set(current_user.rest_days or [])
    entries = session.exec(
        select(HabitEntry).where(HabitEntry.user_id == current_user.id, HabitEntry.entry_date <= today)
    ).all()
    records = sum(1 for e in entries if (e.habits_data or {}).get(habit.key))
    before = {e.entry_date for e in entries if _is_done_day(e.habits_data)}
    after = {
        e.entry_date for e in entries
        if _is_done_day({k: v for k, v in (e.habits_data or {}).items() if k != habit.key})
    }
    paused = _frozen_days(session, current_user.id, today)
    walk_before = _walk_streak(before, rest_days, today, paused)
    walk_after = _walk_streak(after, rest_days, today, paused)
    return DeleteImpact(
        records=records,
        streak_before=walk_before.current,
        streak_after=walk_after.current,
        best_before=walk_before.best,
        best_after=walk_after.best,
    )


@router.patch("/definitions/{habit_id}", response_model=HabitResponse)
def update_habit_definition(
    habit_id: int,
    habit_in: HabitUpdate,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Actualiza parcialmente un hábito (label, icon, color, order, is_active).
    Para archivar un hábito sin borrar su historial, envía is_active=false.
    Solo el dueño del hábito puede modificarlo.
    """
    habit = session.exec(
        select(Habit).where(
            Habit.id == habit_id,
            Habit.user_id == current_user.id
        )
    ).first()

    if not habit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Hábito no encontrado"
        )

    # Aplicar solo los campos enviados (PATCH parcial)
    update_data = habit_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(habit, field, value)

    session.add(habit)
    session.commit()
    session.refresh(habit)

    return HabitResponse.model_validate(habit)


@router.delete("/definitions/{habit_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_habit_definition(
    habit_id: int,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Elimina permanentemente la definición de un hábito.
    ADVERTENCIA: Los datos históricos en habit_entries (JSON) se conservan,
    pero el hábito ya no aparecerá en la lista de definiciones.
    Para conservar el historial visible, usa PATCH con is_active=false en su lugar.
    """
    habit = session.exec(
        select(Habit).where(
            Habit.id == habit_id,
            Habit.user_id == current_user.id
        )
    ).first()

    if not habit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Hábito no encontrado"
        )

    remove_rule(session, current_user.id, habit.id)
    session.delete(habit)
    session.commit()


# ==================== Habits marked by time (1.35) ====================

def _own_habit(session: Session, user_id: int, habit_id: int) -> Habit:
    habit = session.exec(select(Habit).where(Habit.id == habit_id, Habit.user_id == user_id)).first()
    if not habit:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hábito no encontrado")
    return habit


@router.get("/time-rules", response_model=HabitTimeRuleListResponse)
def get_time_rules(
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """The habits that mark themselves by time, with the minimum of today."""
    return HabitTimeRuleListResponse(
        rules=time_rules(session, current_user.id, rule_today(session, current_user, today)))


@router.get("/time-progress", response_model=HabitTimeProgressResponse)
def get_time_progress(
    date_from: date_type,
    date_to: date_type,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """How much time each habit with a rule has per day, and which days the rule
    marked. The calendar asks for it by month."""
    if date_from > date_to:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="date_from no puede ser posterior a date_to")
    if (date_to - date_from).days + 1 > MAX_HABIT_NOTES_RANGE_DAYS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"El rango no puede pasar de {MAX_HABIT_NOTES_RANGE_DAYS} días")
    return HabitTimeProgressResponse(days=time_progress(session, current_user.id, date_from, date_to))


@router.put("/definitions/{habit_id}/time-rule", response_model=HabitTimeRuleResponse)
def put_time_rule(
    habit_id: int,
    body: HabitTimeRuleUpdate,
    today: Optional[date_type] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """
    Creates or changes the rule of a habit. It counts from today: past days keep their
    marks and the minimum they had. If today already reached the minimum, it is marked.
    """
    habit = _own_habit(session, current_user.id, habit_id)
    for model, ids, missing in ((Project, set(body.project_ids), "Proyecto no encontrado"),
                                (Tag, set(body.tag_ids), "Etiqueta no encontrada")):
        found = session.exec(select(model.id).where(model.user_id == current_user.id, model.id.in_(ids))).all()
        if len(found) != len(ids):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=missing)
    day = rule_today(session, current_user, today)
    set_rule(session, current_user.id, habit.id, body.minutes, set(body.project_ids), set(body.tag_ids), day)
    session.commit()
    sync_rules(session, current_user, {day}, day)
    return next(r for r in time_rules(session, current_user.id, day) if r["habit_id"] == habit_id)


@router.delete("/definitions/{habit_id}/time-rule", status_code=status.HTTP_204_NO_CONTENT)
def delete_time_rule(
    habit_id: int,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user)
):
    """Removes the rule. The days it marked stay marked."""
    habit = _own_habit(session, current_user.id, habit_id)
    remove_rule(session, current_user.id, habit.id)
    session.commit()


# ==================== Funciones Auxiliares ====================

def calculate_stats(user_id: int, month: Optional[int], year: Optional[int], session: Session) -> Dict:
    """Calcula las estadísticas de hábitos"""
    query = select(HabitEntry).where(HabitEntry.user_id == user_id)
    
    if month and year:
        start_date = date_type(year, month, 1)
        if month == 12:
            end_date = date_type(year + 1, 1, 1)
        else:
            end_date = date_type(year, month + 1, 1)
        query = query.where(
            HabitEntry.entry_date >= start_date,
            HabitEntry.entry_date < end_date
        )
    
    entries = session.exec(query).all()
    
    stats = {}
    for entry in entries:
        habits_data = entry.habits_data or {}
        for habit_key, habit_value in habits_data.items():
            if habit_value:
                stats[habit_key] = stats.get(habit_key, 0) + 1
    
    return stats


def calculate_streak(
    user_id: int,
    session: Session,
    user: Optional[User] = None,
    today: Optional[date_type] = None,
) -> "StreakWalk":
    """
    La racha general: días con al menos un hábito completado, con la regla de
    _walk_streak (hoy no corta, los días de descanso congelan y los protectores
    cubren los días perdidos).

    `today` debe ser la fecha LOCAL del usuario (ver backend/dates.py): el servidor
    corre en UTC y, de noche, su "hoy" ya es mañana para el usuario. Sin ella se
    usa la fecha del servidor.
    """
    if user is None:
        user = session.get(User, user_id)
    rest_days = set(user.rest_days) if user and user.rest_days else set()

    if today is None:
        today = date_type.today()

    # Todo el historial: los protectores se ganan desde el principio de la racha
    entries = session.exec(
        select(HabitEntry).where(
            HabitEntry.user_id == user_id,
            HabitEntry.entry_date <= today
        )
    ).all()

    done_dates = {entry.entry_date for entry in entries if _is_done_day(entry.habits_data)}
    paused = _paused_days(session, user_id)
    frozen = paused | set(_holiday_days(session, user_id, today))
    walk = _walk_streak(done_dates, rest_days, today, frozen)
    walk.paused = sorted(paused)   # el calendario raya solo las vacaciones; los festivos llevan 🎉

    # La racha de cada hábito por separado, con la misma regla (cada uno gana sus
    # propios escudos, como en el reporte). Solo las que siguen vivas.
    done_by_key: Dict[str, Set[date_type]] = {}
    for entry in entries:
        for key, value in (entry.habits_data or {}).items():
            if value:
                done_by_key.setdefault(key, set()).add(entry.entry_date)
    for key, dates in done_by_key.items():
        current = _walk_streak(dates, rest_days, today, frozen).current
        if current > 0:
            walk.habit_streaks[key] = current
    return walk


def _holiday_days(session: Session, user_id: int, today: date_type) -> Dict[date_type, str]:
    """Los festivos que el usuario descansa, desde su primer registro hasta hoy
    (backend/days.py). Congelan la racha como un día de descanso: un festivo
    cambia el contexto que dispara los hábitos (Wood, Tam y Witt 2005), y que
    eso corte la racha desanima sin ser culpa de nadie (Silverman y Barasch
    2023). Decisión del 2026-10-03, en docs/referencias.md."""
    first = session.exec(select(func.min(HabitEntry.entry_date)).where(HabitEntry.user_id == user_id)).one()
    if first is None or first > today:
        return {}
    return holiday_rest_days(session, user_id, first, today)


def _frozen_days(session: Session, user_id: int, today: date_type) -> Set[date_type]:
    """Los días que congelan la racha además de los de descanso semanal:
    vacaciones (pausas) y festivos que descansa."""
    return _paused_days(session, user_id) | set(_holiday_days(session, user_id, today))


def _paused_days(session: Session, user_id: int) -> Set[date_type]:
    """Todos los días en pausa del usuario (cada pausa dura como mucho 30 días)."""
    days: Set[date_type] = set()
    for pause in session.exec(select(StreakPause).where(StreakPause.user_id == user_id)).all():
        day = pause.start_date
        while day <= pause.end_date:
            days.add(day)
            day += timedelta(days=1)
    return days


# Un día cuenta como cumplido con al menos este número de hábitos marcados
# (activos u ocultos). Es la base de la racha, el récord y los protectores.
MIN_HABITS_FOR_DONE_DAY = 1


def _is_done_day(habits_data: Optional[dict]) -> bool:
    return sum(1 for value in (habits_data or {}).values() if value) >= MIN_HABITS_FOR_DONE_DAY


# Protectores de racha: cada SHIELD_EVERY días hechos de la racha se gana uno,
# y se guardan hasta SHIELD_MAX. No se almacenan: salen de recorrer el historial,
# así que marcar tarde un día olvidado devuelve el protector que se había gastado.
SHIELD_EVERY = 7
SHIELD_MAX = 2


@dataclass
class StreakWalk:
    current: int = 0                  # racha hasta hoy
    best: int = 0                     # la más larga del historial
    shields: int = 0                  # protectores guardados ahora
    progress: int = 0                 # días hechos hacia el próximo (0..SHIELD_EVERY-1)
    protected: List[date_type] = field(default_factory=list)   # días cubiertos
    # Ayer no se hizo nada, no era de descanso y había racha: lo que el cliente
    # pregunta al abrir ("¿olvidaste anotar?"). None si no aplica.
    missed_yesterday: Optional[dict] = None
    # Racha actual de cada hábito (solo > 0); la llena calculate_streak
    habit_streaks: Dict[str, int] = field(default_factory=dict)
    # Días en pausa por vacaciones (para el calendario); la llena calculate_streak
    paused: List[date_type] = field(default_factory=list)


def _walk_streak(done_dates: Set[date_type], rest_days: Set[int], today: date_type,
                 paused: Set[date_type] = frozenset()) -> StreakWalk:
    """
    La regla de la racha, en un solo lugar, recorriendo los días hacia adelante:
    - Día con algo hecho: la racha suma 1 y avanza hacia el próximo protector.
    - Hoy sin nada: no corta (el día sigue en curso).
    - Día de descanso o en pausa por vacaciones sin nada: congela (no suma y no corta).
    - Cualquier otro día sin nada: si hay racha y queda un protector, se gasta y
      la racha sigue sin sumar; si no, la racha se corta.
    Vale igual para todos los hábitos juntos o para uno solo.
    """
    walk = StreakWalk()
    if not done_dates:
        return walk
    yesterday = today - timedelta(days=1)
    run = 0
    day = min(done_dates)
    while day <= today:
        if day in done_dates:
            run += 1
            walk.best = max(walk.best, run)
            walk.progress += 1
            if walk.progress == SHIELD_EVERY:
                walk.progress = 0
                walk.shields = min(SHIELD_MAX, walk.shields + 1)
        elif day == today or day.weekday() in rest_days or day in paused:
            pass
        elif run > 0 and walk.shields > 0:
            walk.shields -= 1
            walk.protected.append(day)
            if day == yesterday:
                walk.missed_yesterday = {"date": day, "streak": run, "shielded": True}
        else:
            if day == yesterday and run > 0:
                walk.missed_yesterday = {"date": day, "streak": run, "shielded": False}
            run = 0
            walk.progress = 0
        day += timedelta(days=1)
    walk.current = run
    return walk


def _streak_payload(walk: StreakWalk) -> dict:
    """Los campos de racha que comparten GET /api/habits y GET /api/habits/streak."""
    return {
        "streak": walk.current,
        "best_streak": walk.best,
        "streak_shields": walk.shields,
        "shield_next_in": SHIELD_EVERY - walk.progress if walk.shields < SHIELD_MAX else None,
        "protected_days": [str(d) for d in walk.protected],
        "missed_yesterday": walk.missed_yesterday,
        "habit_streaks": walk.habit_streaks,
        "paused_days": [str(d) for d in walk.paused],
    }
