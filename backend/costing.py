"""
Cálculos de dinero del plan maker (épica 24): mano de obra, gastos, costo y
margen. Los usan la ficha del proyecto (routers/projects.py) y la pestaña
Costos (routers/costs.py), así que las cifras son las mismas en las dos.

Todo en centavos enteros. Lo único decimal es la cantidad de un gasto (2.5 m),
que no es dinero: el total del renglón se redondea al centavo una sola vez.

También vive aquí el estimado contra real (Fase 4), por la misma razón: la ficha
y Costos lo calculan con la misma función y sus cifras cuadran.
"""
from datetime import date as date_type
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Iterable, List, Optional

from sqlalchemy import func
from sqlmodel import Session, select

from backend.models import (CostCategory, PomodoroSession, Project, ProjectCost, ProjectFinance, Tag, Task,
                            TaskTag)
from backend.schemas import (CostsCategorySummary, CostsCurrencyTotal, CostsGroupSummary, CostsProjectSummary,
                             CostsSummaryResponse, EstimateDeviation, EstimateRow, EstimateTagRow, ProjectFinanceResponse)

# Con menos tareas que esto, una fila dice "todavía hay poco historial": una
# sola tarea que salió muy mal (o muy bien) no es una tendencia
ESTIMATE_MIN_TASKS = 3


def line_total_cents(quantity: float, unit_cost_cents: int) -> int:
    """Cantidad × costo unitario, con .5 hacia arriba como se espera del dinero
    (round() de Python redondea al par). Decimal desde el texto de la cantidad
    para que 2.675 sea 2.675 y no 2.67499..."""
    exact = Decimal(str(quantity)) * unit_cost_cents
    return int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def cost_total_cents(cost: ProjectCost) -> int:
    """Lo que un renglón de gasto le cuesta a su proyecto: su parte si el gasto
    está repartido (1.24), o cantidad × costo unitario si no."""
    if cost.share_cents is not None:
        return cost.share_cents
    return line_total_cents(cost.quantity, cost.unit_cost_cents)


BP_TOTAL = 10000   # puntos base: 6500 = 65 %


def split_shares(total_cents: int, bps: List[int], base: int = BP_TOTAL) -> List[int]:
    """Reparte un total en partes que suman exacto (método del mayor resto):
    cada una se lleva el piso de su proporción (bp / base), y las unidades que
    sobran van a las de mayor resto (a igual resto, a la primera). Nunca se
    pierde un centavo."""
    exact = [total_cents * bp for bp in bps]
    shares = [value // base for value in exact]
    left = total_cents - sum(shares)
    order = sorted(range(len(bps)), key=lambda i: (-(exact[i] % base), i))
    for i in order[:left]:
        shares[i] += 1
    return shares


def labor_cents(total_seconds: int, hourly_rate_cents: Optional[int]) -> Optional[int]:
    """Horas × tarifa, redondeado al centavo; None sin tarifa"""
    if hourly_rate_cents is None:
        return None
    # Enteros: segundos × tarifa ÷ 3600, con .5 hacia arriba
    return (total_seconds * hourly_rate_cents + 1800) // 3600


def percent(part: int, whole: Optional[int]) -> Optional[int]:
    return (part * 100 * 2 + whole) // (whole * 2) if whole else None


def costs_cents_by_project(session: Session, user_id: int, project_ids: Optional[Iterable[int]] = None) -> Dict[int, int]:
    """Suma de los gastos de cada proyecto (cada renglón redondeado aparte,
    igual que en la hoja)"""
    query = select(ProjectCost).where(ProjectCost.user_id == user_id)
    if project_ids is not None:
        query = query.where(ProjectCost.project_id.in_(list(project_ids)))
    totals: Dict[int, int] = {}
    for cost in session.exec(query).all():
        totals[cost.project_id] = totals.get(cost.project_id, 0) + cost_total_cents(cost)
    return totals


def finance_row(session: Session, user_id: int, project_id: int) -> Optional[ProjectFinance]:
    return session.exec(
        select(ProjectFinance).where(ProjectFinance.user_id == user_id, ProjectFinance.project_id == project_id)
    ).first()


def finance_response(project_id: int, row: Optional[ProjectFinance], total_seconds: int,
                     costs_cents: int = 0) -> ProjectFinanceResponse:
    """El costeo guardado (o vacío, sin fila) cruzado con el tiempo y los
    gastos del proyecto."""
    rate = row.hourly_rate_cents if row else None
    labor = labor_cents(total_seconds, rate)
    budget_cents = row.budget_cents if row else None
    budget_minutes = row.budget_minutes if row else None
    total_cost = (labor or 0) + costs_cents
    has_cost = labor is not None or costs_cents > 0
    return ProjectFinanceResponse(
        project_id=project_id,
        client_name=row.client_name if row else None,
        hourly_rate_cents=rate,
        currency=row.currency if row else "MXN",
        budget_cents=budget_cents,
        budget_minutes=budget_minutes,
        total_seconds=total_seconds,
        labor_cents=labor,
        # El presupuesto en dinero se consume con todo el costo: horas y gastos
        budget_money_pct=percent(total_cost, budget_cents) if has_cost else None,
        budget_time_pct=percent(total_seconds, budget_minutes * 60 if budget_minutes else None),
        # Una cotización: hay presupuesto y aún no se ha trabajado en él
        is_quote=bool(budget_cents or budget_minutes) and total_seconds == 0,
        costs_cents=costs_cents,
        total_cost_cents=total_cost,
        budget_left_cents=budget_cents - total_cost if budget_cents is not None else None,
        kind=row.kind if row else None,
        price_cents=row.price_cents if row else None,
        margin_cents=margin_cents(row.price_cents if row else None, total_cost),
    )


def margin_cents(price_cents: Optional[int], total_cost_cents: int) -> Optional[int]:
    """Margen: lo que se cobra menos lo que costó. Sin precio, no hay margen."""
    return price_cents - total_cost_cents if price_cents is not None else None


# ==================== Estimado contra real ====================

def estimate_counts(estimate_minutes: Optional[int], is_done: bool, seconds: int) -> bool:
    """Si una tarea entra en el desvío: con estimado y con tiempo, terminada o
    ya pasada de su estimado. Una abierta que va por debajo no cuenta todavía:
    su tiempo real no se conoce, y contarla diría "tardas 0.3×" de una tarea a
    medias. Una abierta pasada sí: al terminar solo puede desviarse más."""
    if not estimate_minutes or seconds <= 0:
        return False
    return is_done or seconds > estimate_minutes * 60


def _estimate_row(tasks: int, estimate_seconds: int, actual_seconds: int) -> dict:
    return {
        "tasks": tasks,
        "estimate_seconds": estimate_seconds,
        "actual_seconds": actual_seconds,
        # Cociente de sumas, no promedio de cocientes: una tarea de 5 minutos
        # estimada en 1 no domina la cifra
        "ratio_pct": percent(actual_seconds, estimate_seconds) if tasks >= ESTIMATE_MIN_TASKS else None,
    }


def estimate_deviation(tasks: Iterable[Task], seconds_by_task: Dict[int, int],
                       tags_by_task: Dict[int, List[int]], tags: Dict[int, Tag]) -> EstimateDeviation:
    """Real contra estimado: en total (cada tarea una vez), por etiqueta (una
    tarea con dos etiquetas cuenta en las dos) y sin etiqueta. Pura: recibe el
    tiempo de cada tarea y sus etiquetas ya leídos."""
    overall = [0, 0, 0]
    untagged = [0, 0, 0]
    by_tag: Dict[int, List[int]] = {}
    for t in tasks:
        actual = seconds_by_task.get(t.id, 0)
        if not estimate_counts(t.estimate_minutes, t.is_done, actual):
            continue
        estimate = t.estimate_minutes * 60
        task_tags = [tag_id for tag_id in tags_by_task.get(t.id, []) if tag_id in tags]
        for acc in [overall] + ([by_tag.setdefault(tag_id, [0, 0, 0]) for tag_id in task_tags] or [untagged]):
            acc[0] += 1
            acc[1] += estimate
            acc[2] += actual
    return EstimateDeviation(
        min_tasks=ESTIMATE_MIN_TASKS,
        overall=EstimateRow(**_estimate_row(*overall)),
        tags=sorted(
            (EstimateTagRow(tag_id=tag_id, name=tags[tag_id].name, color=tags[tag_id].color, **_estimate_row(*acc))
             for tag_id, acc in by_tag.items()),
            key=lambda row: (-row.tasks, row.name),
        ),
        untagged=EstimateRow(**_estimate_row(*untagged)),
    )


def estimates_for_tasks(session: Session, user_id: int, project_id: Optional[int] = None) -> EstimateDeviation:
    """El desvío de las tareas de un proyecto, o de todas las del usuario. El
    tiempo de cada tarea es el de su campo seconds (sesiones focus de la tarea,
    sea cual sea su proyecto), así que vale también en proyectos archivados."""
    query = select(Task).where(Task.user_id == user_id, Task.estimate_minutes.is_not(None))
    if project_id is not None:
        query = query.where(Task.project_id == project_id)
    tasks = session.exec(query).all()
    ids = [t.id for t in tasks]
    seconds: Dict[int, int] = {}
    tags_by_task: Dict[int, List[int]] = {}
    tags: Dict[int, Tag] = {}
    if ids:
        seconds = dict(session.exec(
            select(PomodoroSession.task_id, func.sum(PomodoroSession.duration_seconds))
            .where(PomodoroSession.user_id == user_id, PomodoroSession.task_id.in_(ids),
                   PomodoroSession.mode == "focus")
            .group_by(PomodoroSession.task_id)
        ).all())
        for task_id, tag in session.exec(
            select(TaskTag.task_id, Tag).join(Tag, Tag.id == TaskTag.tag_id)
            .where(TaskTag.user_id == user_id, Tag.user_id == user_id, TaskTag.task_id.in_(ids))
        ).all():
            tags_by_task.setdefault(task_id, []).append(tag.id)
            tags[tag.id] = tag
    return estimate_deviation(tasks, {k: v or 0 for k, v in seconds.items()}, tags_by_task, tags)


def costs_summary(session: Session, user_id: int, date_from: Optional[date_type] = None,
                  date_to: Optional[date_type] = None) -> CostsSummaryResponse:
    """
    Resumen de la pestaña Costos: cada proyecto activo (y los archivados con
    costeo o gastos) con horas, mano de obra, gastos, costo, presupuesto y
    margen; el gasto por categoría; y los totales por moneda. Nunca se suman
    monedas distintas. Con fechas (locales: session_date y cost_date), solo el
    tiempo y los gastos de ese rango; el presupuesto y el precio siguen siendo
    los del proyecto entero. Lo usan la pestaña y el reporte de costos.

    With dates, what compares against the whole project (budget_left_cents,
    margin_cents, is_quote) uses everything spent up to `date_to`, not only the
    range: a month's cost says nothing about what is left of the budget.
    """
    projects = session.exec(
        select(Project).where(Project.user_id == user_id, Project.is_system == False)  # noqa: E712
        .order_by(Project.order, Project.id)
    ).all()
    finances = {f.project_id: f for f in session.exec(select(ProjectFinance).where(ProjectFinance.user_id == user_id)).all()}
    all_costs = session.exec(select(ProjectCost).where(ProjectCost.user_id == user_id)).all()
    # An archived project with costs outside the range keeps its row (at zero): the
    # tab also takes from here the projects its sheet can open
    ever_spent = {c.project_id for c in all_costs}
    to_date_costs = [c for c in all_costs if date_to is None or c.cost_date <= date_to]
    costs = [c for c in to_date_costs if date_from is None or c.cost_date >= date_from]

    def seconds_since(start: Optional[date_type]) -> Dict[int, int]:
        return dict(session.exec(
            select(PomodoroSession.project_id, func.sum(PomodoroSession.duration_seconds))
            .where(PomodoroSession.user_id == user_id, PomodoroSession.mode == "focus",
                   *([PomodoroSession.session_date >= start] if start is not None else []),
                   *([PomodoroSession.session_date <= date_to] if date_to is not None else []))
            .group_by(PomodoroSession.project_id)
        ).all())

    def by_project(rows: Iterable[ProjectCost]) -> Dict[int, int]:
        cents: Dict[int, int] = {}
        for cost in rows:
            cents[cost.project_id] = cents.get(cost.project_id, 0) + cost_total_cents(cost)
        return cents

    seconds, costs_by_project = seconds_since(date_from), by_project(costs)
    to_date_seconds, to_date_by_project = (
        (seconds, costs_by_project) if date_from is None else (seconds_since(None), by_project(to_date_costs)))

    # Grupos (1.34): un proyecto con proyectos dentro
    known = {p.id for p in projects}
    group_ids = {p.parent_id for p in projects if p.parent_id in known}

    rows: List[CostsProjectSummary] = []
    currency_of: Dict[int, str] = {}
    for p in projects:
        finance = finances.get(p.id)
        costs_cents = costs_by_project.get(p.id, 0)
        if not p.is_active and finance is None and p.id not in ever_spent:
            continue
        currency = finance.currency if finance else "MXN"
        currency_of[p.id] = currency
        total_seconds = seconds.get(p.id, 0) or 0
        rate = finance.hourly_rate_cents if finance else None
        labor = labor_cents(total_seconds, rate)
        total_cost = (labor or 0) + costs_cents
        worked = to_date_seconds.get(p.id, 0) or 0
        spent = (labor_cents(worked, rate) or 0) + to_date_by_project.get(p.id, 0)
        budget = finance.budget_cents if finance else None
        budget_minutes = finance.budget_minutes if finance else None
        rows.append(CostsProjectSummary(
            project_id=p.id, name=p.name, color=p.color, is_active=p.is_active, currency=currency,
            total_seconds=total_seconds, hourly_rate_cents=rate, labor_cents=labor,
            costs_cents=costs_cents, total_cost_cents=total_cost, budget_cents=budget,
            budget_left_cents=budget - spent if budget is not None else None,
            kind=finance.kind if finance else None,
            price_cents=finance.price_cents if finance else None,
            margin_cents=margin_cents(finance.price_cents if finance else None, spent),
            is_quote=bool(budget or budget_minutes) and worked == 0,
            group_id=p.id if p.id in group_ids else (p.parent_id if p.parent_id in group_ids else None),
            is_group=p.id in group_ids,
        ))

    categories = {c.id: c for c in session.exec(select(CostCategory).where(CostCategory.user_id == user_id)).all()}
    by_category: Dict[tuple, int] = {}
    by_project_category: Dict[int, Dict[int, int]] = {}
    for cost in costs:
        if cost.project_id not in currency_of:
            continue
        cents = cost_total_cents(cost)
        key = (cost.category_id, currency_of[cost.project_id])
        by_category[key] = by_category.get(key, 0) + cents
        per_project = by_project_category.setdefault(cost.project_id, {})
        per_project[cost.category_id] = per_project.get(cost.category_id, 0) + cents
    for row in rows:
        row.categories = [{"category_id": cid, "cents": cents}
                          for cid, cents in sorted(by_project_category.get(row.project_id, {}).items(),
                                                   key=lambda item: -item[1])]
    category_rows = sorted(
        (CostsCategorySummary(category_id=cid, name=categories[cid].name, color=categories[cid].color,
                              currency=currency, cents=cents)
         for (cid, currency), cents in by_category.items() if cid in categories),
        key=lambda c: (c.currency, -c.cents, c.name),
    )

    totals: Dict[str, CostsCurrencyTotal] = {}
    for row in rows:
        t = totals.setdefault(row.currency, CostsCurrencyTotal(
            currency=row.currency, labor_cents=0, costs_cents=0, total_cost_cents=0, budget_cents=0))
        t.labor_cents += row.labor_cents or 0
        t.costs_cents += row.costs_cents
        t.total_cost_cents += row.total_cost_cents
        t.budget_cents += row.budget_cents or 0
    # Un subtotal por grupo y moneda: nunca se suman monedas distintas
    names = {p.id: p for p in projects}
    groups: Dict[tuple, CostsGroupSummary] = {}
    for row in rows:
        if row.group_id is None:
            continue
        group = names[row.group_id]
        g = groups.setdefault((row.group_id, row.currency), CostsGroupSummary(
            group_id=group.id, name=group.name, color=group.color, currency=row.currency, total_seconds=0,
            labor_cents=0, costs_cents=0, total_cost_cents=0, budget_cents=0, project_ids=[]))
        g.total_seconds += row.total_seconds
        g.labor_cents += row.labor_cents or 0
        g.costs_cents += row.costs_cents
        g.total_cost_cents += row.total_cost_cents
        g.budget_cents += row.budget_cents or 0
        g.project_ids.append(row.project_id)
    return CostsSummaryResponse(projects=rows, categories=category_rows,
                                totals=sorted(totals.values(), key=lambda t: t.currency),
                                groups=list(groups.values()))
