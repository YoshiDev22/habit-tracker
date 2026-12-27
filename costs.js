// ============================================
// Costos: lo que cuesta cada proyecto (plan Maker, épica 24 Fase 3)
// ============================================
//
// Cuarta vista, solo con el plan Maker encendido. Arriba, el resumen de
// /api/costs/summary (costo y margen por proyecto, gasto por categoría,
// totales por moneda); abajo, la hoja de gastos del proyecto elegido, que se
// edita celda por celda. Varios gastos entran de una vez pegando filas de
// Excel o Google Sheets (llegan como texto separado por tabuladores) o con un
// CSV, siempre con vista previa. Los cálculos de dinero son del backend
// (backend/costing.py); aquí solo se formatean. Carga después de
// project-overview.js: usa formatMoney y CURRENCIES de ahí, y barList,
// summaryStat, reportCard y el de reports.js.

const costsState = {
    summary: null,
    estimates: null,      // /api/costs/estimates: cuánto te desvías de lo que estimas
    categories: [],
    projectId: null,      // proyecto de la hoja
    costs: [],
    currency: 'MXN',
    loaded: false,
    pending: null,        // filas de la vista previa, antes de "Agregar"
    period: 'all',        // month | year | all: what the summary covers. It always opens in all
    periodStart: null,    // Date local, first day of the month or the year
    requestId: 0,         // drops the answer of a period that is no longer on screen
};

const costsSummaryEl = document.getElementById('costsSummary');
const costsProjectSelect = document.getElementById('costsProject');
const costsRows = document.getElementById('costsRows');
const costsTotalEl = document.getElementById('costsTotal');
const costsError = document.getElementById('costsError');
const costsCategoryList = document.getElementById('costsCategoryList');
const costsCategoryError = document.getElementById('costsCategoryError');
const costsPeriodBtns = document.querySelectorAll('[data-costs-period]');
const costsPeriodNav = document.getElementById('costsPeriodNav');
const costsPeriodLabel = document.getElementById('costsPeriodLabel');
const costsPeriodPrev = document.getElementById('costsPeriodPrev');
const costsPeriodNext = document.getElementById('costsPeriodNext');
const costsSheetAll = document.getElementById('costsSheetAll');
const costsImportModal = document.getElementById('costsImportModal');
const COSTS_PROJECT_KEY = 'costs_project';
// La gráfica "Costos" filtrada por un proyecto ('' = todos), en este dispositivo
const COSTS_CHART_PROJECT_KEY = 'costs_chart_project';

function readChartProject() {
    try { return localStorage.getItem(COSTS_CHART_PROJECT_KEY) || ''; } catch (error) { return ''; }
}

function saveChartProject(value) {
    try {
        if (value) localStorage.setItem(COSTS_CHART_PROJECT_KEY, value);
        else localStorage.removeItem(COSTS_CHART_PROJECT_KEY);
    } catch (error) { /* sin almacenamiento: vuelve a Todos al recargar */ }
}

function isCostsVisible() {
    return typeof currentViewId !== 'undefined' && currentViewId === 'costs';
}

// En computadora (≥ 900 px) la app se ensancha mientras se ve Costos, como
// el tablero: la hoja necesita sus siete columnas
const wideCostsQuery = window.matchMedia ? window.matchMedia('(min-width: 900px)') : null;

function applyCostsWide() {
    document.body.classList.toggle('costs-wide', isCostsVisible() && !!(wideCostsQuery && wideCostsQuery.matches));
}

if (wideCostsQuery && wideCostsQuery.addEventListener) {
    wideCostsQuery.addEventListener('change', applyCostsWide);
}

// ============================================
// Módulo: la pestaña existe solo con el plan Maker
// ============================================

function applyCostsModule() {
    const on = moduleEnabled('maker');
    // Antes de mostrarla: setViewVisible() pasa por goToView(), que recuerda la
    // pestaña actual y taparía que se recargó estando en Costos
    const wasOnCosts = readLastView() === 'costs';
    setViewVisible('costs', on);
    // Recargar estando en Costos: la vista se pidió antes de saber del plan
    if (on && wasOnCosts && currentViewId !== 'costs') {
        goToView('costs', { animate: false });
    }
    if (!on) costsState.loaded = false;
}

// ============================================
// Period: a month, a year, or everything (the default)
// ============================================
//
// It changes the summary, the table and the chart. The sheet keeps every expense of its
// project, and the estimates their whole history; both say so.

// The last day of the period on screen, or null in Todo
function costsPeriodEnd() {
    const { period, periodStart: start } = costsState;
    if (period === 'all') return null;
    return period === 'year' ? new Date(start.getFullYear(), 11, 31)
        : new Date(start.getFullYear(), start.getMonth() + 1, 0);
}

function costsPeriodName() {
    const { period, periodStart: start } = costsState;
    if (period === 'all') return '';
    if (period === 'year') return String(start.getFullYear());
    const name = MONTH_NAMES[start.getMonth()];
    return `${name.charAt(0).toUpperCase()}${name.slice(1)} ${start.getFullYear()}`;
}

function costsSummaryUrl() {
    const end = costsPeriodEnd();
    if (!end) return '/api/costs/summary';
    return `/api/costs/summary?date_from=${getDateKey(costsState.periodStart)}&date_to=${getDateKey(end)}`;
}

function paintCostsPeriod() {
    const end = costsPeriodEnd();
    costsPeriodBtns.forEach(btn => {
        btn.setAttribute('aria-pressed', String(btn.dataset.costsPeriod === costsState.period));
    });
    costsPeriodNav.classList.toggle('hidden', !end);
    costsPeriodLabel.textContent = costsPeriodName();
    costsPeriodNext.disabled = !end || end >= startOfToday();
    costsSheetAll.hidden = !end;
}

function setCostsPeriod(period, start = startOfToday()) {
    costsState.period = period;
    costsState.periodStart = period === 'all' ? null
        : new Date(start.getFullYear(), period === 'year' ? 0 : start.getMonth(), 1);
    paintCostsPeriod();
    refreshCostsSummary();
}

function shiftCostsPeriod(direction) {
    const { period, periodStart: start } = costsState;
    setCostsPeriod(period, period === 'year' ? new Date(start.getFullYear() + direction, 0, 1)
        : new Date(start.getFullYear(), start.getMonth() + direction, 1));
}

costsPeriodBtns.forEach(btn => btn.addEventListener('click', () => {
    const period = btn.dataset.costsPeriod;
    if (period === costsState.period) return;
    // From October to its year, and from a past year to its last month
    const end = costsPeriodEnd();
    setCostsPeriod(period, end && end < startOfToday() ? end : startOfToday());
}));
costsPeriodPrev.addEventListener('click', () => shiftCostsPeriod(-1));
costsPeriodNext.addEventListener('click', () => shiftCostsPeriod(1));

// ============================================
// Carga
// ============================================

async function loadCosts() {
    if (!getToken() || !moduleEnabled('maker')) return;
    const requestId = ++costsState.requestId;
    try {
        const [summary, categories, estimates] = await Promise.all([
            apiFetch(costsSummaryUrl()),
            apiFetch('/api/costs/categories'),
            apiFetch('/api/costs/estimates'),
        ]);
        // Another period was asked for meanwhile: its answer paints the summary
        if (requestId === costsState.requestId) costsState.summary = summary;
        if (!costsState.summary) costsState.summary = summary;
        costsState.categories = categories.categories;
        costsState.estimates = estimates;
        costsState.loaded = true;
    } catch (error) {
        costsSummaryEl.replaceChildren(reportsMessage(error.message || 'No se pudo cargar Costos.'));
        return;
    }
    renderCostsSummary();
    renderCostsProjectSelect();
    renderCostCategories();
    await loadCostRows();
    loadRecurringCosts();   // costs-recurring.js
}

async function loadCostRows() {
    costsError.classList.add('hidden');
    if (!costsState.projectId) {
        costsState.costs = [];
        renderCostRows();
        return;
    }
    try {
        const data = await apiFetch(`/api/costs?project_id=${costsState.projectId}`);
        costsState.costs = data.costs;
        costsState.currency = data.currency;
    } catch (error) {
        showError(costsError, error.message);
        costsState.costs = [];
    }
    renderCostRows();
}

// Tras guardar algo: el resumen cambia, la hoja ya está al día
async function refreshCostsSummary() {
    const requestId = ++costsState.requestId;
    try {
        const summary = await apiFetch(costsSummaryUrl());
        if (requestId !== costsState.requestId) return;
        costsState.summary = summary;
        renderCostsSummary();
    } catch (error) {
        console.error('Error actualizando el resumen de costos:', error);
    }
}

// ============================================
// Resumen
// ============================================

function renderCostsSummary() {
    const { summary } = costsState;
    if (!summary) return;
    const cards = [];
    const periodName = costsPeriodName();

    // Una tarjeta de totales por moneda: nunca se suman monedas distintas
    summary.totals.forEach(total => {
        const stats = el('div', 'report-stats');
        stats.append(
            summaryStat(formatMoney(total.total_cost_cents, total.currency), 'costo total'),
            summaryStat(formatMoney(total.labor_cents, total.currency), 'mano de obra'),
            summaryStat(formatMoney(total.costs_cents, total.currency), 'gastos'),
            summaryStat(total.budget_cents ? formatMoney(total.budget_cents, total.currency) : '—', 'presupuestado'),
        );
        cards.push(reportCard(['Resumen', periodName, summary.totals.length > 1 ? total.currency : '']
            .filter(Boolean).join(' · '), stats));
    });

    if (summary.projects.length === 0) {
        cards.push(reportsMessage('Todavía no tienes proyectos. Crea uno en Tableros para costearlo.'));
    } else {
        cards.push(reportCard('Por proyecto', costsProjectTable(summary.projects, summary.groups || []),
            periodName ? el('p', 'costs-hint costs-period-note', costsPeriodNote()) : null));
    }
    if (periodName && !summary.totals.some(total => total.total_cost_cents)) {
        cards.push(reportsMessage('Sin costos en este periodo.'));
    }

    // Costos: la mano de obra (horas × tarifa) como una columna más, y cada
    // categoría de gasto. De todos los proyectos (una gráfica por moneda) o
    // de uno, elegido arriba de la gráfica
    const withCosts = summary.projects.filter(p => (p.labor_cents || 0) > 0 || p.categories.length);
    let chosen = withCosts.find(p => String(p.project_id) === readChartProject()) || null;
    const filter = withCosts.length > 1 ? costsChartFilter(withCosts, chosen) : null;
    if (chosen) {
        const rows = projectBreakdownRows(chosen, summary.categories);
        if (rows.length) cards.push(reportCard(`Costos · ${chosen.name}`, filter, costsBreakdownChart(rows, chosen.currency)));
    } else {
        summary.totals.forEach((total, i) => {
            const rows = [];
            if (total.labor_cents > 0) {
                rows.push({ key: 'labor', name: 'Mano de obra', color: 'var(--accent)', cents: total.labor_cents });
            }
            summary.categories
                .filter(c => c.currency === total.currency)
                .forEach(c => rows.push({ key: `cat-${c.category_id}`, name: c.name, color: c.color, cents: c.cents }));
            if (!rows.length) return;
            const title = summary.totals.length > 1 ? `Costos · ${total.currency}` : 'Costos';
            cards.push(reportCard(title, i === 0 ? filter : null, costsBreakdownChart(rows, total.currency)));
        });
    }

    // Tus estimados, de todos tus proyectos: la base del cotizador (Fase 5)
    if (costsState.estimates) {
        const card = estimatesCard(costsState.estimates, 'Tus estimados');
        if (periodName) card.appendChild(el('p', 'costs-hint', 'De todo tu historial, no solo de este periodo.'));
        cards.push(card);
    }
    costsSummaryEl.replaceChildren(...cards);
}

// What the table does not take from the period: the budget and the price are of the whole
// project, so what is left is measured against everything spent until its end
function costsPeriodNote() {
    const end = costsPeriodEnd();
    const until = end >= startOfToday() ? 'hasta hoy'
        : `hasta el ${end.getDate()} de ${MONTH_NAMES[end.getMonth()]} de ${end.getFullYear()}`;
    return `Disponible y Margen cuentan todo lo gastado en el proyecto ${until}, no solo este periodo.`;
}

// Las columnas de un solo proyecto: su mano de obra y su gasto por categoría
function projectBreakdownRows(project, categories) {
    const info = new Map(categories.map(c => [c.category_id, c]));
    const rows = [];
    if ((project.labor_cents || 0) > 0) {
        rows.push({ key: 'labor', name: 'Mano de obra', color: 'var(--accent)', cents: project.labor_cents });
    }
    project.categories.forEach(c => {
        const cat = info.get(c.category_id);
        if (cat) rows.push({ key: `cat-${c.category_id}`, name: cat.name, color: cat.color, cents: c.cents });
    });
    return rows;
}

// "Todos los proyectos" o uno: filtra solo la gráfica, no la tabla ni los totales
function costsChartFilter(projects, chosen) {
    const wrap = el('label', 'costs-chart-filter');
    wrap.appendChild(el('span', 'costs-chart-filter-label', 'Proyecto'));
    const select = document.createElement('select');
    select.id = 'costsChartProject';
    select.appendChild(new Option('Todos los proyectos', ''));
    projects.forEach(p => select.appendChild(new Option(p.name, String(p.project_id))));
    select.value = chosen ? String(chosen.project_id) : '';
    select.addEventListener('change', () => {
        saveChartProject(select.value);
        renderCostsSummary();
        const again = document.getElementById('costsChartProject');
        if (again) again.focus();
    });
    wrap.appendChild(select);
    return wrap;
}

// Ocultas de la gráfica (no de los totales), en esta sesión: "labor" o "cat-<id>"
const hiddenBreakdown = new Set();

// Margen sobre el gasto más alto: el tope del eje siempre queda al menos un
// 10 % por encima, para que la columna más alta no toque el borde.
const COSTS_AXIS_HEADROOM = 1.1;

// Escala del eje en centavos: tope = gasto más alto + margen, redondeado hacia
// arriba a un paso "redondo" (1, 2, 2.5 o 5 × 10^n) con 2 a 5 divisiones, para
// que las marcas se lean de un vistazo.
function costsAxisScale(maxCents) {
    const target = Math.max(1, maxCents) * COSTS_AXIS_HEADROOM;
    const raw = target / 4;
    const magnitude = 10 ** Math.floor(Math.log10(raw));
    // Nunca menos de una unidad entera por paso: nada de marcas en centavos
    const step = Math.max(100, [1, 2, 2.5, 5, 10].map(f => f * magnitude).find(s => s >= raw));
    const divisions = Math.ceil(target / step);
    const ticks = Array.from({ length: divisions + 1 }, (_, i) => i * step);
    return { top: divisions * step, ticks };
}

// "$2.5 k": las marcas del eje van cortas; la cifra exacta está en la leyenda.
// Armado a mano porque el formato compacto de es-MX pone el símbolo al final
// en unos navegadores ("2.5 k$") y al principio en otros.
function formatMoneyShort(cents, currency) {
    let symbol = currency;
    try {
        symbol = new Intl.NumberFormat('es-MX', { style: 'currency', currency, currencyDisplay: 'narrowSymbol' })
            .formatToParts(0).find(part => part.type === 'currency')?.value || currency;
    } catch (error) { /* moneda desconocida: queda el código */ }
    const units = cents / 100;
    const [value, suffix] = units >= 1e6 ? [units / 1e6, ' M'] : units >= 1e3 ? [units / 1e3, ' k'] : [units, ''];
    return `${symbol}${new Intl.NumberFormat('es-MX', { maximumFractionDigits: 1 }).format(value)}${suffix}`;
}

// Columnas de dinero sobre un eje de montos, con su leyenda abajo: tocar una
// entrada de la leyenda oculta o muestra su columna, y el eje se reajusta a las
// que quedan. Verticales y de alto fijo a propósito: ocultar una columna no
// cambia el alto de la tarjeta, así que nada de abajo se mueve. La leyenda
// lleva la cifra exacta; la columna, el porcentaje y el nombre.
function costsBreakdownChart(rows, currency) {
    const wrap = el('div', 'costs-breakdown');
    const plot = el('div', 'costs-plot');
    // Ancho según cuántas hay, no cuántas se ven: ocultar tampoco lo cambia
    plot.style.maxWidth = `calc(${rows.length} * 5.5rem + 5rem)`;
    const yAxis = el('div', 'costs-yaxis');
    yAxis.setAttribute('aria-hidden', 'true');
    const grid = el('div', 'costs-grid');
    grid.setAttribute('aria-hidden', 'true');
    const columns = el('div', 'costs-columns');
    columns.setAttribute('role', 'list');
    const legend = el('div', 'costs-legend');
    legend.setAttribute('role', 'group');
    legend.setAttribute('aria-label', 'Mostrar u ocultar en la gráfica');

    function paint() {
        const visible = rows.filter(r => !hiddenBreakdown.has(r.key));
        const { top, ticks } = costsAxisScale(Math.max(0, ...visible.map(r => r.cents)));
        plot.dataset.axisTop = String(top);
        yAxis.replaceChildren(...ticks.map(v => el('span', 'costs-ytick', formatMoneyShort(v, currency))));
        grid.replaceChildren(...ticks.map(v => {
            const line = el('i', 'costs-gridline');
            line.style.bottom = `${v / top * 100}%`;
            return line;
        }));
        const sum = visible.reduce((total, r) => total + r.cents, 0);
        columns.replaceChildren(...visible.map(r => {
            const pct = sum ? Math.round(r.cents / sum * 100) : 0;
            const height = (r.cents / top) * 100;
            const label = `${r.name}: ${formatMoney(r.cents, currency)} (${pct}%)`;

            const column = el('div', 'costs-col');
            column.setAttribute('role', 'listitem');
            column.setAttribute('aria-label', label);
            column.title = label;
            column.dataset.key = r.key;
            column.dataset.cents = String(r.cents);

            const track = el('div', 'costs-col-track');
            const fill = el('div', 'costs-col-fill');
            fill.style.height = `${height}%`;
            if (r.color) fill.style.background = r.color;
            const value = el('span', 'costs-col-pct', `${pct}%`);
            value.style.bottom = `calc(${height}% + 4px)`;
            track.append(value, fill);

            column.append(track, el('span', 'costs-col-name', r.name));
            return column;
        }));
        if (!visible.length) columns.appendChild(el('p', 'costs-legend-empty', 'Todo está oculto: toca un nombre de abajo para mostrarlo.'));
        legend.querySelectorAll('[data-key]').forEach(button => {
            button.setAttribute('aria-pressed', String(!hiddenBreakdown.has(button.dataset.key)));
        });
    }

    rows.forEach(r => {
        const button = el('button', 'costs-legend-item');
        button.type = 'button';
        button.dataset.key = r.key;
        button.title = 'Mostrar u ocultar en la gráfica';
        const dot = el('i', 'report-bar-dot');
        if (r.color) dot.style.background = r.color;
        button.append(dot, document.createTextNode(r.name),
            el('span', 'costs-legend-value', formatMoney(r.cents, currency)));
        button.addEventListener('click', () => {
            if (hiddenBreakdown.has(r.key)) hiddenBreakdown.delete(r.key);
            else hiddenBreakdown.add(r.key);
            paint();
        });
        legend.appendChild(button);
    });
    paint();
    const area = el('div', 'costs-plot-area');
    area.append(grid, columns);
    plot.append(yAxis, area);
    wrap.append(plot, legend);
    return wrap;
}

// Grupos (1.34): cada grupo es una fila de subtotal por moneda y, debajo y
// sangradas, su General (la fila del propio grupo, que se edita como cualquier
// proyecto) y sus proyectos. Un grupo cuya única fila es la suya sale suelto.
function costsTableItems(projects, groups) {
    const byId = new Map(projects.map(p => [p.project_id, p]));
    const items = [];
    const done = new Set();
    projects.forEach(p => {
        if (p.group_id == null) {
            items.push({ project: p });
            return;
        }
        if (done.has(p.group_id)) return;
        done.add(p.group_id);
        const own = groups.filter(g => g.group_id === p.group_id);
        own.forEach(g => {
            const rows = g.project_ids.map(id => byId.get(id)).filter(Boolean)
                .sort((a, b) => Number(b.is_group) - Number(a.is_group));
            if (rows.length === 1 && rows[0].is_group) {
                items.push({ project: rows[0] });
                return;
            }
            items.push({ group: g, label: own.length > 1 ? `${g.name} · ${g.currency}` : g.name });
            rows.forEach(r => items.push({ project: r, child: true }));
        });
    });
    return items;
}

function costsGroupRow(g, label) {
    const row = el('tr', 'costs-group-row');
    const name = el('td', 'costs-project-name');
    const dot = el('i', 'report-bar-dot');
    if (g.color) dot.style.background = g.color;
    name.append(dot, document.createTextNode(label), el('span', 'report-bar-note', ' grupo'));
    const money = cents => formatMoney(cents, g.currency);
    row.append(
        name,
        el('td', 'col-hide-narrow', formatDuration(g.total_seconds)),
        // Sin tarifa en ninguna de sus filas, "—" como ellas
        el('td', 'col-hide-narrow', g.labor_cents ? money(g.labor_cents) : '—'),
        el('td', 'col-hide-narrow', money(g.costs_cents)),
        el('td', '', money(g.total_cost_cents)),
        el('td', 'col-hide-narrow', g.budget_cents ? money(g.budget_cents) : '—'),
        el('td', '', '—'),
        el('td', 'col-hide-narrow', '—'),
        el('td', '', '—'),
    );
    row.title = 'Subtotal del grupo: lo general más sus proyectos';
    return row;
}

function costsProjectTable(projects, groups = []) {
    const wrap = el('div', 'costs-sheet-scroll');
    const table = el('table', 'costs-projects');
    const head = el('tr');
    // Disponible = presupuesto − costo; Margen = precio − costo (solo con precio)
    [['Proyecto', ''], ['Horas', 'col-hide-narrow'], ['Mano de obra', 'col-hide-narrow'],
        ['Gastos', 'col-hide-narrow'], ['Costo', ''], ['Presupuesto', 'col-hide-narrow'], ['Disponible', ''],
        ['Precio', 'col-hide-narrow'], ['Margen', '']]
        .forEach(([text, cls]) => head.appendChild(el('th', cls, text)));
    const thead = el('thead');
    thead.appendChild(head);
    const tbody = el('tbody');
    costsTableItems(projects, groups).forEach(({ project: p, group, label, child }) => {
        if (group) {
            tbody.appendChild(costsGroupRow(group, label));
            return;
        }
        const row = el('tr', [p.project_id === costsState.projectId ? 'selected' : '', child ? 'in-group' : '']
            .filter(Boolean).join(' '));
        row.dataset.projectId = String(p.project_id);
        row.tabIndex = 0;
        row.title = 'Ver sus gastos';
        const name = el('td', 'costs-project-name');
        const dot = el('i', 'report-bar-dot');
        if (p.color) dot.style.background = p.color;
        // Dentro de su grupo, la fila del grupo es lo general: lo que no es de un proyecto
        name.append(dot, document.createTextNode(child && p.is_group ? 'General' : p.name));
        if (child && p.is_group) name.appendChild(el('span', 'report-bar-note', ' del grupo'));
        if (!p.is_active) name.appendChild(el('span', 'report-bar-note', ' archivado'));
        if (p.is_quote) name.appendChild(el('span', 'costing-badge', 'Cotización'));
        const money = cents => (cents == null ? '—' : formatMoney(cents, p.currency));
        const signed = cents => (cents == null ? '' : (cents < 0 ? 'negative' : 'positive'));
        const left = el('td', signed(p.budget_left_cents), money(p.budget_left_cents));
        // Un proyecto personal no se cobra: sin precio ni margen
        const personal = p.kind === 'personal';
        const margin = el('td', personal ? '' : signed(p.margin_cents), personal ? '—' : money(p.margin_cents));
        const price = el('td', `col-hide-narrow${personal ? '' : ' costs-editable'}`, personal ? '—' : money(p.price_cents));
        if (!personal) {
            price.dataset.edit = 'price_cents';
            price.dataset.value = p.price_cents == null ? '' : (p.price_cents / 100).toFixed(2);
            price.title = 'Toca para cambiar el precio (lo que cobras)';
        }
        // Mano de obra y presupuesto se editan tocándolos. La mano de obra se
        // calcula (horas × tarifa): lo que se cambia es la tarifa por hora.
        const labor = el('td', 'col-hide-narrow costs-editable', money(p.labor_cents));
        labor.dataset.edit = 'hourly_rate_cents';
        labor.dataset.value = p.hourly_rate_cents == null ? '' : (p.hourly_rate_cents / 100).toFixed(2);
        labor.title = p.hourly_rate_cents == null
            ? 'Toca para poner la tarifa por hora'
            : `Tarifa: ${formatMoney(p.hourly_rate_cents, p.currency)}/h. Toca para cambiarla`;
        const budget = el('td', 'col-hide-narrow costs-editable', money(p.budget_cents));
        budget.dataset.edit = 'budget_cents';
        budget.dataset.value = p.budget_cents == null ? '' : (p.budget_cents / 100).toFixed(2);
        budget.title = 'Toca para cambiar el presupuesto';
        row.append(
            name,
            el('td', 'col-hide-narrow', formatDuration(p.total_seconds)),
            labor,
            el('td', 'col-hide-narrow', money(p.costs_cents)),
            el('td', '', money(p.total_cost_cents)),
            budget,
            left,
            price,
            margin,
        );
        tbody.appendChild(row);
    });
    table.append(thead, tbody);
    wrap.appendChild(table);
    return wrap;
}

// Editar en la celda: un campo en su lugar; Enter o salir guarda, Escape cancela
function startCostsCellEdit(td) {
    if (td.querySelector('input')) return;
    const projectId = Number(td.closest('tr').dataset.projectId);
    const field = td.dataset.edit;
    const shown = td.textContent;
    const input = document.createElement('input');
    input.type = 'number';
    input.min = '0';
    input.step = '0.01';
    input.inputMode = 'decimal';
    input.className = 'costs-cell-input';
    input.value = td.dataset.value;
    const CELL_LABELS = { hourly_rate_cents: ['Tarifa/h', 'Tarifa por hora'], budget_cents: ['Presupuesto', 'Presupuesto'],
        price_cents: ['Precio', 'Precio: lo que cobras'] };
    const [placeholder, label] = CELL_LABELS[field] || ['', field];
    input.placeholder = placeholder;
    input.setAttribute('aria-label', label);
    td.replaceChildren(input);
    input.focus();
    input.select();

    let done = false;
    const finish = async (save) => {
        if (done) return;
        done = true;
        if (!save || input.value === td.dataset.value) {
            td.textContent = shown;
            return;
        }
        costsError.classList.add('hidden');
        try {
            await apiFetch(`/api/projects/${projectId}/finance`, {
                method: 'PUT',
                json: { [field]: input.value === '' ? null : centsFromInput(input.value) },
            });
            await refreshCostsSummary();
        } catch (error) {
            td.textContent = shown;
            showError(costsError, error.message);
        }
    };
    input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') { event.preventDefault(); finish(true); }
        else if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); finish(false); }
    });
    input.addEventListener('blur', () => finish(true));
}

costsSummaryEl.addEventListener('click', (event) => {
    const editable = event.target.closest('.costs-editable');
    if (editable) {
        startCostsCellEdit(editable);
        return;
    }
    if (event.target.closest('.costs-cell-input')) return;
    const row = event.target.closest('tr[data-project-id]');
    if (row) selectCostsProject(Number(row.dataset.projectId), { scroll: true });
});
costsSummaryEl.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' || event.target.closest('.costs-cell-input')) return;
    const row = event.target.closest('tr[data-project-id]');
    if (row) selectCostsProject(Number(row.dataset.projectId), { scroll: true });
});

// ============================================
// Hoja de gastos
// ============================================

function renderCostsProjectSelect() {
    const projects = (costsState.summary && costsState.summary.projects) || [];
    costsProjectSelect.innerHTML = '';
    projects.forEach(p => {
        costsProjectSelect.appendChild(new Option(p.is_active ? p.name : `${p.name} (archivado)`, String(p.project_id)));
    });
    let stored = null;
    try { stored = Number(localStorage.getItem(COSTS_PROJECT_KEY)); } catch (error) { /* sin almacenamiento */ }
    const ids = projects.map(p => p.project_id);
    if (!ids.includes(costsState.projectId)) {
        costsState.projectId = ids.includes(stored) ? stored : (ids[0] || null);
    }
    if (costsState.projectId) costsProjectSelect.value = String(costsState.projectId);
    costsProjectSelect.disabled = projects.length === 0;
}

async function selectCostsProject(projectId, { scroll = false } = {}) {
    // Los borradores eran del proyecto anterior
    if (projectId !== costsState.projectId) costsRows.replaceChildren();
    costsState.projectId = projectId;
    costsProjectSelect.value = String(projectId);
    try { localStorage.setItem(COSTS_PROJECT_KEY, String(projectId)); } catch (error) { /* solo no se recuerda */ }
    costsSummaryEl.querySelectorAll('tr[data-project-id]').forEach(row => {
        row.classList.toggle('selected', Number(row.dataset.projectId) === projectId);
    });
    await loadCostRows();
    // Solo en vertical: scrollIntoView() también correría en horizontal el
    // contenedor de las vistas, y dejaba la pestaña desplazada a un lado
    if (scroll) {
        const top = document.querySelector('.costs-sheet-card').getBoundingClientRect().top + window.scrollY - 12;
        window.scrollTo({ top, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
    }
}

costsProjectSelect.addEventListener('change', () => selectCostsProject(Number(costsProjectSelect.value)));

function categoryOptions(select, selectedId) {
    select.innerHTML = '';
    costsState.categories.forEach(c => select.appendChild(new Option(c.name, String(c.id))));
    if (selectedId) select.value = String(selectedId);
}

function money2(cents) {
    return cents == null ? '' : (cents / 100).toFixed(2);
}

function cell(child, cls) {
    const td = el('td', cls);
    td.appendChild(child);
    return td;
}

function sheetInput(field, type, value, attrs = {}) {
    const input = document.createElement('input');
    input.type = type;
    input.dataset.field = field;
    input.value = value;
    Object.entries(attrs).forEach(([name, attr]) => input.setAttribute(name, attr));
    return input;
}

// Una fila de la hoja. Sin id es un borrador: se crea en el backend al tener
// concepto. Con id, cada celda se guarda al cambiar (PATCH de esa celda).
function buildCostRow(cost) {
    const row = el('tr', 'cost-row');
    if (cost.id) row.dataset.costId = String(cost.id);
    const category = document.createElement('select');
    category.dataset.field = 'category_id';
    category.setAttribute('aria-label', 'Categoría');
    categoryOptions(category, cost.category_id);

    const remove = el('button', 'cost-delete', '×');
    remove.type = 'button';
    remove.title = 'Borrar este gasto';
    remove.setAttribute('aria-label', `Borrar ${cost.concept || 'este gasto'}`);

    // Concepto, con 🔁 si lo anotó un recurrente y "↔ 65 %" si está repartido (1.24)
    const concept = el('td', 'col-concept');
    concept.appendChild(sheetInput('concept', 'text', cost.concept || '', { maxlength: '200', placeholder: 'Concepto', 'aria-label': 'Concepto' }));
    const tags = el('span', 'cost-tags');
    if (cost.recurring_id) {
        const tag = el('span', 'cost-tag', '🔁');
        tag.title = 'Lo anotó un gasto recurrente';
        tags.appendChild(tag);
    }
    if (cost.split_id) {
        const others = (cost.split_with || []).filter(w => w.project_id !== cost.project_id)
            .map(w => `${w.name} ${String(w.bp / 100)} %`);
        const tag = el('span', 'cost-tag split', `↔ ${String(cost.split_bp / 100)} %`);
        tag.title = `Repartido: ${formatMoney(cost.group_total_cents, costsState.currency)} en total, con ${others.join(', ')}`;
        tags.appendChild(tag);
    }
    if (tags.childNodes.length) concept.appendChild(tags);

    const total = el('td', 'col-total', cost.id ? formatMoney(cost.total_cents, costsState.currency) : '');
    if (cost.split_id) total.appendChild(el('small', 'cost-of-total', `de ${formatMoney(cost.group_total_cents, costsState.currency)}`));

    const actions = el('td', 'col-actions');
    if (cost.id && !cost.recurring_id) {
        const repeat = el('button', 'cost-make-recurring', '🔁');
        repeat.type = 'button';
        repeat.title = 'Hacer recurrente (cada mes o cada año)';
        repeat.setAttribute('aria-label', `Hacer recurrente ${cost.concept || 'este gasto'}`);
        actions.appendChild(repeat);
    }
    if (cost.id) {
        const split = el('button', 'cost-split', '↔');
        split.type = 'button';
        split.title = cost.split_id ? 'Cambiar el reparto' : 'Repartir entre proyectos';
        split.setAttribute('aria-label', `Repartir ${cost.concept || 'este gasto'}`);
        actions.appendChild(split);
    }
    actions.appendChild(remove);

    row.append(
        cell(sheetInput('cost_date', 'date', cost.cost_date, { 'aria-label': 'Fecha', required: '' }), 'col-date'),
        concept,
        cell(category, 'col-category'),
        cell(sheetInput('quantity', 'number', String(cost.quantity ?? 1), { min: '0', step: 'any', inputmode: 'decimal', 'aria-label': 'Cantidad' }), 'col-qty'),
        cell(sheetInput('unit_cost_cents', 'number', money2(cost.unit_cost_cents), { min: '0', step: '0.01', inputmode: 'decimal', placeholder: '0.00', 'aria-label': 'Costo unitario' }), 'col-unit'),
        total,
        actions,
    );
    return row;
}

function renderCostRows() {
    // Las filas nuevas sin guardar (sin concepto todavía) sobreviven al repintado:
    // "＋ Agregar fila" justo mientras llegaban los gastos las borraba
    const drafts = [...costsRows.querySelectorAll('tr.cost-row:not([data-cost-id])')];
    costsRows.replaceChildren(...drafts, ...costsState.costs.map(buildCostRow));
    if (!costsState.projectId) {
        const empty = el('tr', 'cost-empty');
        const td = el('td', '', 'Elige un proyecto para ver sus gastos.');
        td.colSpan = 7;
        empty.appendChild(td);
        costsRows.appendChild(empty);
    }
    paintCostsTotal();
    document.getElementById('costsAddRow').disabled = !costsState.projectId;
}

function paintCostsTotal() {
    const total = costsState.costs.reduce((sum, c) => sum + (c.total_cents || 0), 0);
    costsTotalEl.textContent = costsState.projectId ? formatMoney(total, costsState.currency) : '';
}

function addDraftRow() {
    if (!costsState.projectId || !costsState.categories.length) return;
    const draft = {
        cost_date: getDateKey(new Date()), concept: '', quantity: 1, unit_cost_cents: null,
        category_id: costsState.categories[costsState.categories.length - 1].id,   // "Otro" de inicio
    };
    const row = buildCostRow(draft);
    costsRows.prepend(row);
    row.querySelector('[data-field="concept"]').focus();
}

document.getElementById('costsAddRow').addEventListener('click', addDraftRow);

function readCostField(input) {
    const field = input.dataset.field;
    if (field === 'category_id') return Number(input.value);
    if (field === 'quantity') return input.value === '' ? null : Number(input.value);
    if (field === 'unit_cost_cents') return input.value === '' ? 0 : centsFromInput(input.value);
    if (field === 'concept') return input.value.trim();
    return input.value;
}

async function saveCostCell(input) {
    const row = input.closest('tr.cost-row');
    if (!row) return;
    costsError.classList.add('hidden');
    const id = row.dataset.costId;
    try {
        let saved;
        if (id) {
            saved = await apiFetch(`/api/costs/${id}`, { method: 'PATCH', json: { [input.dataset.field]: readCostField(input) } });
            costsState.costs = costsState.costs.map(c => (c.id === saved.id ? saved : c));
        } else {
            // Un borrador se crea cuando ya tiene concepto, con todas sus celdas
            const fields = {};
            row.querySelectorAll('[data-field]').forEach(f => { fields[f.dataset.field] = readCostField(f); });
            if (!fields.concept) return;
            saved = await apiFetch('/api/costs', { method: 'POST', json: { project_id: costsState.projectId, ...fields } });
            row.dataset.costId = String(saved.id);
            costsState.costs = [saved, ...costsState.costs];
        }
        if (saved.split_id) {
            // Un repartido cambió entero: su fila se pinta otra vez (su parte y el total)
            row.replaceWith(buildCostRow(saved));
        } else {
            row.querySelector('.col-total').textContent = formatMoney(saved.total_cents, costsState.currency);
        }
        paintCostsTotal();
        refreshCostsSummary();
    } catch (error) {
        showError(costsError, error.message);
    }
}

costsRows.addEventListener('change', (event) => {
    if (event.target.dataset.field) saveCostCell(event.target);
});

// Enter baja a la misma columna de la fila siguiente, como en una hoja
costsRows.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' || !event.target.dataset.field || event.target.tagName === 'SELECT') return;
    event.preventDefault();
    const field = event.target.dataset.field;
    const next = event.target.closest('tr').nextElementSibling;
    event.target.blur();   // dispara su change: se guarda
    const target = next && next.querySelector(`[data-field="${field}"]`);
    if (target) target.focus();
});

costsRows.addEventListener('click', async (event) => {
    const repeatButton = event.target.closest('.cost-make-recurring');
    if (repeatButton) {
        const cost = costsState.costs.find(c => String(c.id) === repeatButton.closest('tr.cost-row').dataset.costId);
        if (cost) openRecurringFromCost(cost);   // costs-recurring.js
        return;
    }
    const splitButton = event.target.closest('.cost-split');
    if (splitButton) {
        const cost = costsState.costs.find(c => String(c.id) === splitButton.closest('tr.cost-row').dataset.costId);
        if (cost) openSplitDialog(cost);   // costs-recurring.js
        return;
    }
    const button = event.target.closest('.cost-delete');
    if (!button) return;
    const row = button.closest('tr.cost-row');
    const id = row.dataset.costId;
    if (!id) {           // borrador sin guardar
        row.remove();
        return;
    }
    const cost = costsState.costs.find(c => String(c.id) === id);
    const shared = cost && cost.split_id
        ? ` Está repartido: se borra también de ${(cost.split_with || []).filter(w => w.project_id !== cost.project_id).map(w => w.name).join(', ')}.`
        : '';
    const ok = await confirmDialog(`¿Borrar el gasto "${cost ? cost.concept : ''}"?${shared}`, { confirmLabel: 'Borrar', danger: true });
    if (!ok) return;
    try {
        await apiFetch(`/api/costs/${id}`, { method: 'DELETE' });
        costsState.costs = costsState.costs.filter(c => String(c.id) !== id);
        row.remove();
        paintCostsTotal();
        refreshCostsSummary();
    } catch (error) {
        showError(costsError, error.message);
    }
});

// ============================================
// Pegar de una hoja / importar un CSV
// ============================================

const HEADER_ALIASES = {
    cost_date: ['fecha', 'date', 'dia', 'día'],
    concept: ['concepto', 'descripcion', 'descripción', 'concept', 'description', 'detalle', 'articulo', 'artículo', 'producto'],
    category: ['categoria', 'categoría', 'category', 'tipo', 'rubro'],
    quantity: ['cantidad', 'qty', 'quantity', 'cant', 'unidades', 'piezas'],
    unit_cost: ['costo unitario', 'precio unitario', 'costo', 'precio', 'unit cost', 'price', 'importe', 'monto', 'unitario'],
    note: ['nota', 'notas', 'note', 'comentario', 'observaciones'],
};
// Sin encabezado: el orden de las columnas de la hoja
const DEFAULT_ORDER = ['cost_date', 'concept', 'category', 'quantity', 'unit_cost', 'note'];

function parseQuantity(text) {
    if (String(text).trim() === '') return 1;
    const cents = parseMoneyCents(text);
    return cents == null ? null : cents / 100;
}

// Filas de texto → gastos para la vista previa, con el problema de cada una
function rowsToCosts(table) {
    if (!table.length) return { rows: [], newCategories: [] };
    // ¿La primera fila es un encabezado? Si alguna celda se reconoce, sí
    const header = table[0].map(normalize);
    const columns = {};
    header.forEach((name, i) => {
        Object.entries(HEADER_ALIASES).forEach(([field, aliases]) => {
            if (columns[field] === undefined && aliases.some(alias => name === normalize(alias))) columns[field] = i;
        });
    });
    const hasHeader = columns.concept !== undefined || columns.unit_cost !== undefined;
    const body = hasHeader ? table.slice(1) : table;
    if (!hasHeader) DEFAULT_ORDER.forEach((field, i) => { columns[field] = i; });

    const byName = new Map(costsState.categories.map(c => [normalize(c.name), c]));
    const fallback = costsState.categories[costsState.categories.length - 1];
    const newCategories = new Set();
    const rows = body.map(cells => {
        const get = field => (columns[field] === undefined ? '' : (cells[columns[field]] || '').trim());
        const categoryName = get('category');
        const known = categoryName ? byName.get(normalize(categoryName)) : null;
        if (categoryName && !known) newCategories.add(categoryName);
        const row = {
            cost_date: parseDate(get('cost_date')),
            concept: get('concept').slice(0, 200),
            categoryName: known ? known.name : (categoryName || fallback.name),
            category_id: known ? known.id : (categoryName ? null : fallback.id),
            quantity: parseQuantity(get('quantity')),
            unit_cost_cents: get('unit_cost') === '' ? 0 : parseMoneyCents(get('unit_cost')),
            note: get('note').slice(0, 500) || null,
        };
        row.problem = !row.concept ? 'sin concepto'
            : row.cost_date == null ? `fecha "${get('cost_date')}" no válida`
                : row.quantity == null || row.quantity <= 0 ? `cantidad "${get('quantity')}" no válida`
                    : row.unit_cost_cents == null || row.unit_cost_cents < 0 ? `costo "${get('unit_cost')}" no válido`
                        : null;
        return row;
    });
    return { rows, newCategories: [...newCategories] };
}

function openCostsImport(text) {
    if (!costsState.projectId) {
        showError(costsError, 'Elige primero el proyecto al que van los gastos.');
        return;
    }
    const { rows, newCategories } = rowsToCosts(parseTable(text));
    if (!rows.length) {
        showError(costsError, 'No encontré filas para agregar.');
        return;
    }
    costsState.pending = { rows, newCategories };
    const project = costsState.summary.projects.find(p => p.project_id === costsState.projectId);
    const valid = rows.filter(r => !r.problem).length;
    document.getElementById('costsImportSummary').textContent =
        `${valid} de ${rows.length} ${rows.length === 1 ? 'fila' : 'filas'} se agregarán a "${project ? project.name : ''}".`
        + (valid < rows.length ? ' Las marcadas en rojo se saltan.' : '');
    const tbody = document.getElementById('costsImportRows');
    tbody.replaceChildren(...rows.map(r => {
        const tr = el('tr', r.problem ? 'invalid' : '');
        const total = r.problem ? '' : formatMoney(Math.round((r.quantity || 0) * (r.unit_cost_cents || 0)), costsState.currency);
        [r.cost_date || '—', r.concept || '—', r.categoryName, r.quantity == null ? '—' : String(r.quantity),
            r.unit_cost_cents == null ? '—' : formatMoney(r.unit_cost_cents, costsState.currency), total]
            .forEach(text => tr.appendChild(el('td', '', text)));
        if (r.problem) tr.title = r.problem;
        return tr;
    }));
    const option = document.getElementById('costsImportNewCatsOption');
    option.classList.toggle('hidden', newCategories.length === 0);
    document.getElementById('costsImportNewCats').checked = true;
    document.getElementById('costsImportNewCatsLabel').textContent =
        `Crear ${newCategories.length === 1 ? 'la categoría' : 'las categorías'} ${newCategories.map(n => `"${n}"`).join(', ')} (si no, van a "${costsState.categories[costsState.categories.length - 1].name}")`;
    document.getElementById('costsImportError').classList.add('hidden');
    document.getElementById('costsImportConfirm').disabled = valid === 0;
    showModal(costsImportModal);
}

// Un color que ninguna categoría use, para las que se crean al importar: sin
// color salían del mismo azul que la mano de obra en la gráfica
const CATEGORY_PALETTE = ['#e67e22', '#3498db', '#27ae60', '#9b59b6', '#95a5a6', '#e74c3c',
    '#1abc9c', '#f1c40f', '#e84393', '#8d6e63', '#34495e', '#00b894'];

function freeCategoryColor() {
    const used = new Set(costsState.categories.map(c => (c.color || '').toLowerCase()));
    return CATEGORY_PALETTE.find(color => !used.has(color)) || CATEGORY_PALETTE[costsState.categories.length % CATEGORY_PALETTE.length];
}

function closeCostsImport() {
    costsState.pending = null;
    hideModal(costsImportModal);
}

async function confirmCostsImport() {
    const pending = costsState.pending;
    if (!pending) return;
    const errorEl = document.getElementById('costsImportError');
    const confirmBtn = document.getElementById('costsImportConfirm');
    confirmBtn.disabled = true;
    try {
        // Las categorías nuevas primero, si se pidió; si no, a la de "otro"
        const fallback = costsState.categories[costsState.categories.length - 1];
        const created = new Map();
        if (document.getElementById('costsImportNewCats').checked) {
            for (const name of pending.newCategories) {
                const category = await apiFetch('/api/costs/categories', {
                    method: 'POST', json: { name: name.slice(0, 40), color: freeCategoryColor() },
                });
                costsState.categories.push(category);   // para que la siguiente tome otro color
                created.set(name, category.id);
            }
        }
        const rows = pending.rows.filter(r => !r.problem).map(r => ({
            cost_date: r.cost_date, concept: r.concept, quantity: r.quantity,
            unit_cost_cents: r.unit_cost_cents, note: r.note,
            category_id: r.category_id ?? created.get(r.categoryName) ?? fallback.id,
        }));
        await apiFetch('/api/costs/import', { method: 'POST', json: { project_id: costsState.projectId, rows } });
        closeCostsImport();
        await loadCosts();
    } catch (error) {
        showError(errorEl, error.message);
        confirmBtn.disabled = false;
    }
}

// Pegar varias celdas en la hoja abre la vista previa. Una sola celda (sin
// tabulador ni salto de línea) se pega normal en la celda.
document.querySelector('.costs-sheet-card').addEventListener('paste', (event) => {
    const text = event.clipboardData && event.clipboardData.getData('text/plain');
    if (!text || !/[\t\n]/.test(text.trim())) return;
    event.preventDefault();
    openCostsImport(text);
});

document.getElementById('costsImportBtn').addEventListener('click', () => document.getElementById('costsImportFile').click());
document.getElementById('costsImportFile').addEventListener('change', async (event) => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    if (file.size > 1024 * 1024) {
        showError(costsError, 'El archivo pesa más de 1 MB.');
        return;
    }
    openCostsImport(await file.text());
});
document.getElementById('costsImportConfirm').addEventListener('click', confirmCostsImport);
document.getElementById('costsImportCancel').addEventListener('click', closeCostsImport);
document.getElementById('costsImportClose').addEventListener('click', closeCostsImport);
costsImportModal.querySelector('.modal-overlay').addEventListener('click', closeCostsImport);
document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || costsImportModal.classList.contains('hidden')) return;
    event.stopPropagation();
    closeCostsImport();
}, true);

// ============================================
// Categorías
// ============================================

function renderCostCategories() {
    costsCategoryList.replaceChildren(...costsState.categories.map((c, i, all) => {
        const row = el('div', 'config-row');
        row.dataset.categoryId = String(c.id);
        // Asa para arrastrar, como las columnas de Organizar (con mouse; en
        // táctil quedan las flechas)
        const handle = el('span', 'config-drag', '⠿');
        handle.title = 'Arrastra para ordenar';
        handle.setAttribute('aria-hidden', 'true');
        const color = document.createElement('input');
        color.type = 'color';
        color.className = 'config-color';
        color.value = c.color || '#95a5a6';
        color.setAttribute('aria-label', `Color de ${c.name}`);
        const name = document.createElement('input');
        name.type = 'text';
        name.className = 'config-name';
        name.maxLength = 40;
        name.value = c.name;
        name.setAttribute('aria-label', `Nombre de ${c.name}`);
        const count = el('span', 'config-type', c.cost_count ? `${c.cost_count} ${c.cost_count === 1 ? 'gasto' : 'gastos'}` : '');
        const up = configButton('config-action cost-cat-move', `Subir ${c.name}`, '↑');
        up.dataset.delta = '-1';
        up.disabled = i === 0;
        const down = configButton('config-action cost-cat-move', `Bajar ${c.name}`, '↓');
        down.dataset.delta = '1';
        down.disabled = i === all.length - 1;
        const remove = configButton('config-action danger cost-cat-delete', `Eliminar ${c.name}`, '×');
        row.append(handle, color, name, count, up, down, remove);
        return row;
    }));
}

async function costCategoryAction(request) {
    costsCategoryError.classList.add('hidden');
    try {
        await request();
    } catch (error) {
        showError(costsCategoryError, error.message);
    }
    await loadCosts();
}

costsCategoryList.addEventListener('change', (event) => {
    const row = event.target.closest('[data-category-id]');
    if (!row) return;
    const id = row.dataset.categoryId;
    const json = event.target.type === 'color' ? { color: event.target.value } : { name: event.target.value };
    costCategoryAction(() => apiFetch(`/api/costs/categories/${id}`, { method: 'PATCH', json }));
});

costsCategoryList.addEventListener('click', (event) => {
    const row = event.target.closest('[data-category-id]');
    if (!row) return;
    const id = Number(row.dataset.categoryId);
    if (event.target.closest('.cost-cat-delete')) {
        costCategoryAction(() => apiFetch(`/api/costs/categories/${id}`, { method: 'DELETE' }));
        return;
    }
    const move = event.target.closest('.cost-cat-move');
    if (!move) return;
    const list = [...costsState.categories];
    const from = list.findIndex(c => c.id === id);
    const to = from + Number(move.dataset.delta);
    if (to < 0 || to >= list.length) return;
    [list[from], list[to]] = [list[to], list[from]];
    saveCategoryOrder(list);
});

// Reescribe el orden de las que cambian de lugar, como las columnas
function saveCategoryOrder(list) {
    if (!list.some((c, index) => c.order !== index)) return;
    costCategoryAction(() => Promise.all(list
        .map((c, index) => ({ c, index }))
        .filter(({ c, index }) => c.order !== index)
        .map(({ c, index }) => apiFetch(`/api/costs/categories/${c.id}`, { method: 'PATCH', json: { order: index } }))));
}

// Arrastrar por el asa ⠿: la fila solo es arrastrable mientras se sujeta,
// para que se pueda seleccionar el texto del nombre
let draggedCategoryId = null;
const categoryDropIndicator = el('div', 'drop-indicator');

costsCategoryList.addEventListener('pointerdown', (event) => {
    const handle = event.target.closest('.config-drag');
    if (handle) handle.closest('.config-row').draggable = true;
});

costsCategoryList.addEventListener('dragstart', (event) => {
    const row = event.target.closest('.config-row');
    if (!row || !row.draggable) return;
    draggedCategoryId = Number(row.dataset.categoryId);
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', row.dataset.categoryId);
    row.classList.add('dragging');
});

function categoryRowBeforePointer(clientY) {
    return [...costsCategoryList.querySelectorAll('.config-row:not(.dragging)')].find(row => {
        const box = row.getBoundingClientRect();
        return clientY < box.top + box.height / 2;
    }) || null;
}

costsCategoryList.addEventListener('dragover', (event) => {
    if (draggedCategoryId === null) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    const before = categoryRowBeforePointer(event.clientY);
    if (before) costsCategoryList.insertBefore(categoryDropIndicator, before);
    else costsCategoryList.appendChild(categoryDropIndicator);
});

costsCategoryList.addEventListener('drop', (event) => {
    if (draggedCategoryId === null) return;
    event.preventDefault();
    const before = categoryRowBeforePointer(event.clientY);
    const moved = costsState.categories.find(c => c.id === draggedCategoryId);
    const others = costsState.categories.filter(c => c.id !== draggedCategoryId);
    let index = before ? others.findIndex(c => c.id === Number(before.dataset.categoryId)) : others.length;
    if (index < 0) index = others.length;
    endCategoryDrag();
    saveCategoryOrder([...others.slice(0, index), moved, ...others.slice(index)]);
});

function endCategoryDrag() {
    draggedCategoryId = null;
    categoryDropIndicator.remove();
    costsCategoryList.querySelectorAll('.config-row').forEach(row => {
        row.draggable = false;
        row.classList.remove('dragging');
    });
}

costsCategoryList.addEventListener('dragend', endCategoryDrag);
// Soltar el asa sin arrastrar no debe dejar la fila arrastrable
document.addEventListener('pointerup', () => {
    if (draggedCategoryId === null) {
        costsCategoryList.querySelectorAll('.config-row[draggable="true"]').forEach(row => { row.draggable = false; });
    }
});

document.getElementById('costsCategoryForm').addEventListener('submit', (event) => {
    event.preventDefault();
    const name = document.getElementById('costsCategoryName');
    const color = document.getElementById('costsCategoryColor');
    if (!name.value.trim()) return;
    costCategoryAction(async () => {
        await apiFetch('/api/costs/categories', { method: 'POST', json: { name: name.value.trim(), color: color.value } });
        name.value = '';
    });
});

// ============================================
// Ciclo de vida
// ============================================

function resetCosts() {
    Object.assign(costsState, { summary: null, categories: [], projectId: null, costs: [], loaded: false, pending: null,
        period: 'all', periodStart: null, requestId: costsState.requestId + 1 });
    paintCostsPeriod();
    hiddenBreakdown.clear();
    costsSummaryEl.replaceChildren();
    costsRows.replaceChildren();
    hideModal(costsImportModal);
    setViewVisible('costs', false);
    try {
        localStorage.removeItem(COSTS_PROJECT_KEY);
        localStorage.removeItem(COSTS_CHART_PROJECT_KEY);
    } catch (error) { /* nada que limpiar */ }
}

// Primero: los hooks de datos corren en serie, y al final la pestaña aparecía
// segundos después, cuando ya habían cargado hábitos y tableros. La cuenta ya se
// conoce al correr el primero, y loadCosts() no necesita a los demás.
window.appDataHooks.unshift(applyCostsModule);
window.modulesChangedHooks.push(() => {
    applyCostsModule();
    if (isCostsVisible()) loadCosts();
});
// Al entrar a la vista se pide de nuevo: el tiempo cambia desde Tableros
window.viewChangedHooks.push(viewId => {
    applyCostsWide();
    if (viewId === 'costs') loadCosts();
});
// Un proyecto nuevo, renombrado o con más tiempo: el resumen cambia
window.projectsChangedHooks.push(() => {
    if (isCostsVisible() && costsState.loaded) refreshCostsSummary();
});
// Al principio: ocultar la vista pasa por goToView(), que recuerda la pestaña,
// y el hook de projects.js (que corre después) es el que la olvida al salir
window.appLogoutHooks.unshift(resetCosts);
