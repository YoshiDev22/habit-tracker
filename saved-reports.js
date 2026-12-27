// ============================================
// Reportes guardados (épica 30, Fase 4)
// ============================================
//
// Pinta un reporte guardado (POST/GET /api/reports) con las cifras que congeló
// al generarse: no vuelve a pedir sesiones. En la pestaña Reportes, con Semana
// o Mes, el botón genera o abre el del periodo que se ve; "Reportes guardados"
// abre la lista. "Imprimir / PDF" imprime solo el modal (@media print en
// styles.css). Usa el, svg, svgText, reportCard, summaryStat, barList,
// MONTH_NAMES y MONTH_SHORT de reports.js, y formatDuration de projects.js.
//
// Tres temas (1.23): tiempo y hábitos se piden en Reportes; costos, en la
// pestaña Costos (plan Maker). El mismo modal los pinta a los tres, cada uno a su
// manera (renderSavedReport); botones, espera y contador de IA son los mismos.

const savedModal = document.getElementById('savedReportsModal');
const savedTitle = document.getElementById('savedReportTitle');
const savedMeta = document.getElementById('savedReportMeta');
const savedActions = document.getElementById('savedReportActions');
const savedError = document.getElementById('savedReportError');
const savedList = document.getElementById('savedReportList');
const savedBody = document.getElementById('savedReportBody');
const savedBack = document.getElementById('savedReportBack');
const savedReportBtn = document.getElementById('savedReportBtn');
const savedRegenerate = document.getElementById('savedReportRegenerate');
const savedRewrite = document.getElementById('savedReportRewrite');
const savedStatus = document.getElementById('savedReportStatus');
const savedAiUsage = document.getElementById('savedReportAiUsage');
const PRINT_CHART_WIDTH = 680;   // ancho de las gráficas al imprimir: el de una hoja, no el de la pantalla
const SUBJECT_NAME = { time: 'tiempo', habits: 'hábitos', costs: 'costos' };
// El kind dice tema y periodo: week · month · habits-week · habits-month · costs-month
function kindSubject(kind) { return kind.includes('-') ? kind.split('-')[0] : 'time'; }
function kindPeriod(kind) { return kind.includes('-') ? kind.split('-')[1] : kind; }
function kindFor(subject, period) { return subject === 'time' ? period : `${subject}-${period}`; }
function reportTitle(kind) {
    return `Reporte ${kindPeriod(kind) === 'week' ? 'semanal' : 'mensual'} de ${SUBJECT_NAME[kindSubject(kind)]}`;
}

const savedState = {
    list: [],          // filas de GET /api/reports (sin cifras)
    loaded: false,
    current: null,     // el reporte abierto, completo
    fromList: false,   // se abrió desde la lista: ‹ vuelve a ella
    readyAt: 0,        // Date.now() desde el que se puede volver a generar (regenerate_in)
    busy: false,       // generando o reescribiendo: un clic más no manda otra petición
    printing: false,   // dibujando para imprimir
    scope: 'reports',  // la lista que se ve: 'reports' (tiempo y hábitos) o 'costs'
    statusTimer: null,
};

// ============================================
// Fechas y textos
// ============================================

function shortDay(key) {
    const d = dateFromKey(key);
    return `${d.getDate()} ${MONTH_SHORT[d.getMonth()]}`;
}

function savedPeriodLabel(report) {
    const from = dateFromKey(report.period_start);
    if (kindPeriod(report.kind) === 'month') {
        const name = MONTH_NAMES[from.getMonth()];
        return `${name.charAt(0).toUpperCase()}${name.slice(1)} ${from.getFullYear()}`;
    }
    const to = dateFromKey(report.period_end);
    return `${shortDay(report.period_start)} – ${shortDay(report.period_end)} ${to.getFullYear()}`;
}

function savedMetaText(report) {
    // created_at es UTC sin huso: se marca como UTC para verlo en hora local
    const made = new Date(`${report.created_at}Z`);
    const when = made.toLocaleString('es-MX', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
    const parts = [periodSentence(report)];
    if (report.through < report.period_end) parts.push(`con corte al ${longDay(report.through)}`);
    // Quién hizo la última generación: el timer, o el usuario (generar, regenerar o reescribir)
    parts.push(`generado ${report.trigger === 'auto' ? 'automáticamente' : 'manualmente'} el ${when}`);
    return parts.join(' · ');
}

// "✨ Sugerencias de IA" o "Texto de reglas": que se vea de un vistazo si la IA escribió los
// pasos y el tip (desde la 1.32 es lo único que escribe; lo demás sale de las reglas)
function sourceBadge(report) {
    const ai = report.text_source === 'ai';
    const badge = el('span', `saved-source ${ai ? 'ai' : 'rules'}`, ai ? '✨ Sugerencias de IA' : 'Texto de reglas');
    if (ai && report.text_model) badge.title = report.text_model;
    return badge;
}

function aiOn() {
    return Boolean(currentUser && currentUser.modules && currentUser.modules.ai && currentUser.modules.ai.enabled);
}

// ============================================
// El reporte (las secciones de los reportes de ejemplo)
// ============================================

// Horas en decimal, como los ejemplos: 14.3 h · 0.5 h · 0 h
function hoursText(seconds) {
    const value = Math.round((seconds || 0) / 360) / 10;
    return value === 0 ? '0 h' : `${value.toFixed(1)} h`;
}

function weekdayShort(key) {
    const name = WEEKDAY_NAMES[(dateFromKey(key).getDay() + 6) % 7];
    return name.charAt(0).toUpperCase() + name.slice(1, 3);
}

function longDay(key) {
    const d = dateFromKey(key);
    return `${WEEKDAY_NAMES[(d.getDay() + 6) % 7]} ${d.getDate()} de ${MONTH_NAMES[d.getMonth()]}`;
}

// "Semana del 28 de septiembre al 4 de octubre de 2026" · "Septiembre 2026"
function periodSentence(report) {
    if (kindPeriod(report.kind) === 'month') return savedPeriodLabel(report);
    const from = dateFromKey(report.period_start);
    const to = dateFromKey(report.period_end);
    const left = from.getMonth() === to.getMonth() ? `${from.getDate()}` : `${from.getDate()} de ${MONTH_NAMES[from.getMonth()]}`;
    return `Semana del ${left} al ${to.getDate()} de ${MONTH_NAMES[to.getMonth()]} de ${to.getFullYear()}`;
}

function rangeShort(fromKey, toKey) {
    const from = dateFromKey(fromKey);
    const to = dateFromKey(toKey);
    return from.getMonth() === to.getMonth()
        ? `${from.getDate()}–${to.getDate()} ${MONTH_SHORT[to.getMonth()]}`
        : `${shortDay(fromKey)}–${shortDay(toKey)}`;
}

function para(text, className = 'saved-report-text') {
    return text ? el('p', className, text) : null;
}

function listCard(title, items) {
    if (!items || !items.length) return null;
    const list = el('ul', 'saved-report-points');
    items.forEach(item => list.appendChild(el('li', '', item)));
    return reportCard(title, list);
}

// El texto de un día que no tiene barra: "festivo", "sin registro", "pendiente"
function dayNote(day) {
    if (day.seconds) return '';
    if (day.status === 'missing') return 'sin registro';
    if (day.status === 'pending') return 'pendiente';
    if (day.status === 'today') return 'hoy';
    if (day.status === 'off' && day.reason && day.reason !== 'fin de semana') {
        return day.reason === 'Vacaciones' ? 'vacaciones' : 'festivo';
    }
    return '';
}

// ---------- Métricas: la tabla, periodo anterior contra este ----------

function daysNote(m) {
    const notes = [];
    const missing = m.missing_workdays || [];
    // Uno o dos se nombran ("falta vie 25"); más, se cuentan
    if (missing.length > 2) notes.push(`faltan ${missing.length}`);
    else missing.forEach(d => notes.push(`falta ${weekdayShort(d).toLowerCase()} ${dateFromKey(d).getDate()}`));
    (m.non_working_days || []).forEach(d => {
        if (d.reason) {
            const what = d.reason === 'Vacaciones' ? 'vacaciones' : 'festivo';
            notes.push(`${weekdayShort(d.date).toLowerCase()} ${dateFromKey(d.date).getDate()} ${what}`);
        }
    });
    return notes.length ? ` (${notes.join('; ')})` : '';
}

function metricsTable(report) {
    const m = report.metrics;
    const p = m.previous || {};
    const hasPrev = 'avg_session_seconds' in p;
    const partial = report.through < report.period_end;
    const minutes = s => (s ? `${Math.round(s / 60)} min` : '—');
    const pct = v => (v === null || v === undefined ? '—' : `${v}%`);
    const avg = s => (s ? hoursText(s) : '—');
    const rows = [
        ['Horas totales', hoursText(p.total_seconds),
            hoursText(m.total_seconds) + (m.unconfirmed_seconds
                ? ` (${hoursText(m.total_seconds - m.unconfirmed_seconds)} sin lo no confirmado)` : '')],
        ['Días con registro / hábiles', `${p.active_workdays} de ${p.workdays}${daysNote(p)}`,
            `${m.active_workdays} de ${m.workdays}${partial ? ' hasta hoy' : ''}${daysNote(m)}`],
        ['Promedio por día registrado', avg(p.avg_seconds_per_active_day), avg(m.avg_seconds_per_active_day)],
        ['Duración media por sesión', minutes(p.avg_session_seconds), minutes(m.avg_session_seconds)],
        ['Registrado a mano', pct(p.manual_pct), pct(m.manual_pct)],
        ['Sesiones nocturnas (después de 23 h)', String(p.night_count ?? '—'), String(m.night_sessions.length)],
        ['Fin de semana', hoursText(p.weekend_seconds), hoursText(m.weekend_seconds)],
    ];
    if (m.pomodoros || p.pomodoros) {
        rows.push(['Pomodoros cortados', `${p.pomodoros_cut} de ${p.pomodoros}`, `${m.pomodoros_cut} de ${m.pomodoros}`]);
    }
    const table = el('table', 'saved-metrics');
    const head = el('tr');
    head.append(el('th', '', 'Métrica'));
    if (hasPrev) head.append(el('th', '', rangeShort(p.date_from, p.date_to)));
    head.append(el('th', '', `${rangeShort(report.period_start, report.period_end)}${partial ? ' (parcial)' : ''}`));
    const thead = el('thead');
    thead.appendChild(head);
    const tbody = el('tbody');
    rows.forEach(([label, before, now]) => {
        const tr = el('tr');
        tr.append(el('th', '', label));
        if (hasPrev) tr.append(el('td', '', before));
        tr.append(el('td', '', now));
        tbody.appendChild(tr);
    });
    table.append(thead, tbody);
    const wrap = el('div', 'saved-metrics-wrap');
    wrap.appendChild(table);
    return wrap;
}

// ---------- Gráficas (SVG, colores del tema) ----------

function chartFrame(maxSeconds, W, H, L, T, B, R) {
    const peakHours = Math.max(1, Math.ceil(maxSeconds / 3600));
    const step = peakHours <= 4 ? 1 : peakHours <= 10 ? 2 : Math.ceil(peakHours / 5);
    const top = Math.ceil(peakHours / step) * step;
    const plotH = H - T - B;
    const y = seconds => T + plotH - (seconds / (top * 3600)) * plotH;
    const chart = svg('svg', { viewBox: `0 0 ${W} ${H}`, class: 'report-chart', role: 'img' });
    for (let h = 0; h <= top; h += step) {
        chart.appendChild(svg('line', { x1: L, x2: W - R, y1: y(h * 3600), y2: y(h * 3600), class: 'chart-grid' }));
        chart.appendChild(svgText({ x: L - 6, y: y(h * 3600) + 4, class: 'chart-axis', 'text-anchor': 'end' }, `${h}`));
    }
    return { chart, y, base: T + plotH };
}

function chartWidthFor() {
    if (savedState.printing) return PRINT_CHART_WIDTH;
    return Math.max(300, Math.min(720, (savedBody.clientWidth || 600) - 34));
}

function legendOf(items) {
    const legend = el('div', 'report-legend');
    items.forEach(([cls, label]) => {
        const item = el('span', 'legend-item');
        item.append(el('i', `legend-swatch ${cls}`), document.createTextNode(label));
        legend.appendChild(item);
    });
    return legend;
}

// La semana: dos barras por día, la semana anterior (tenue) y esta
function weekDayChart(report) {
    const m = report.metrics;
    const days = m.days_detail || [];
    if (!days.length) return null;
    const prevDays = (m.previous && m.previous.by_day) || [];
    const shown = days.map((d, i) => ({ ...d, prev: (prevDays[i] || {}).seconds || 0, index: i }))
        .filter(d => d.index < 5 || d.seconds || d.prev);
    const W = chartWidthFor(), H = 210, L = 30, R = 6, T = 18, B = 40;
    const peak = Math.max(...shown.map(d => Math.max(d.seconds, d.prev)));
    const { chart, y, base } = chartFrame(peak, W, H, L, T, B, R);
    chart.setAttribute('aria-label', 'Horas por día, esta semana y la anterior');
    const step = (W - L - R) / shown.length;
    const barW = Math.max(6, Math.min(28, step * 0.32));
    shown.forEach((day, i) => {
        const cx = L + step * i + step / 2;
        const bars = [
            { seconds: day.prev, x: cx - barW - 1, cls: 'chart-bar-prev', label: 'semana anterior' },
            { seconds: day.seconds, x: cx + 1, cls: 'chart-bar', label: 'esta semana' },
        ];
        bars.forEach(bar => {
            if (!bar.seconds) return;
            const top = y(bar.seconds);
            const rect = svg('rect', { x: bar.x, y: top, width: barW, height: base - top, rx: 3, class: bar.cls });
            const tip = svg('title');
            tip.textContent = `${weekdayShort(day.date)} · ${bar.label}: ${hoursText(bar.seconds)}`;
            rect.appendChild(tip);
            chart.appendChild(rect);
        });
        if (day.seconds) {
            chart.appendChild(svgText({ x: cx + 1 + barW / 2, y: y(day.seconds) - 5, class: 'chart-value', 'text-anchor': 'middle' },
                (Math.round(day.seconds / 360) / 10).toFixed(1)));
        }
        const note = dayNote(day);
        if (note) {
            const nx = cx + 1 + barW / 2 + 4;
            chart.appendChild(svgText({ x: nx, y: base - 4, class: 'chart-note', transform: `rotate(-90 ${nx} ${base - 4})` }, note));
        }
        chart.appendChild(svgText({ x: cx, y: H - B + 17, class: 'chart-axis', 'text-anchor': 'middle' }, weekdayShort(day.date)));
        chart.appendChild(svgText({ x: cx, y: H - B + 30, class: 'chart-axis small', 'text-anchor': 'middle' },
            String(dateFromKey(day.date).getDate())));
    });
    const p = m.previous || {};
    const box = el('div', 'saved-chart');
    box.append(el('p', 'saved-chart-title', 'Horas por día'), chart);
    if (p.date_from) {
        box.appendChild(legendOf([
            ['prev', `Semana ${rangeShort(p.date_from, p.date_to)}`],
            ['current', `Semana ${rangeShort(report.period_start, report.period_end)}`],
        ]));
    }
    return box;
}

// El mes: una barra por semana, con su valor
function monthWeekChart(report) {
    const weeks = report.metrics.by_week || [];
    if (!weeks.length) return null;
    const W = chartWidthFor(), H = 210, L = 30, R = 6, T = 18, B = 44;
    const { chart, y, base } = chartFrame(Math.max(...weeks.map(w => w.seconds)), W, H, L, T, B, R);
    chart.setAttribute('aria-label', 'Horas por semana del mes');
    const step = (W - L - R) / weeks.length;
    const barW = Math.max(10, Math.min(60, step * 0.55));
    weeks.forEach((week, i) => {
        const cx = L + step * i + step / 2;
        if (week.seconds) {
            const top = y(week.seconds);
            const rect = svg('rect', { x: cx - barW / 2, y: top, width: barW, height: base - top, rx: 3, class: 'chart-bar' });
            const tip = svg('title');
            tip.textContent = `${rangeShort(week.start, week.end)}: ${hoursText(week.seconds)}`;
            rect.appendChild(tip);
            chart.appendChild(rect);
            chart.appendChild(svgText({ x: cx, y: top - 5, class: 'chart-value', 'text-anchor': 'middle' }, hoursText(week.seconds)));
        }
        chart.appendChild(svgText({ x: cx, y: H - B + 17, class: 'chart-axis', 'text-anchor': 'middle' },
            rangeShort(week.start, week.end)));
        let sub = '';
        if (week.pending) sub = 'pendiente';
        else if (week.workdays < 5) sub = `${week.workdays} ${week.workdays === 1 ? 'día hábil' : 'días hábiles'}`;
        if (sub) chart.appendChild(svgText({ x: cx, y: H - B + 31, class: 'chart-axis small', 'text-anchor': 'middle' }, sub));
    });
    const box = el('div', 'saved-chart');
    box.append(el('p', 'saved-chart-title', 'Horas por semana'), chart);
    return box;
}

function arcPath(cx, cy, r, ir, a0, a1) {
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const p = (rad, a) => `${(cx + rad * Math.cos(a)).toFixed(2)} ${(cy + rad * Math.sin(a)).toFixed(2)}`;
    return `M ${p(r, a0)} A ${r} ${r} 0 ${large} 1 ${p(r, a1)} L ${p(ir, a1)} A ${ir} ${ir} 0 ${large} 0 ${p(ir, a0)} Z`;
}

// Una dona con su leyenda (nombre, horas y %): la identidad no va solo en el color
// Rebanadas que comparten color (p. ej. todos los proyectos con el azul de inicio)
// no se distinguirían: la que repite toma uno libre de la paleta, y la leyenda
// usa el mismo. La identidad sigue en la leyenda (nombre y cifra), no en el color.
function distinctColors(rows) {
    const used = new Set();
    return rows.map(row => {
        let color = (row.color || '').toLowerCase();
        if (!color || used.has(color)) color = HABIT_PALETTE.find(c => !used.has(c.toLowerCase())) || color || 'var(--text-muted)';
        used.add(color.toLowerCase());
        return { ...row, color };
    });
}

function donut(caption, rows, total, format = hoursText, empty = 'Sin tiempo registrado.') {
    rows = distinctColors(rows);
    const box = el('div', 'saved-donut');
    box.appendChild(el('p', 'saved-chart-title', caption));
    if (!total) {
        box.appendChild(el('p', 'saved-report-text muted', empty));
        return box;
    }
    const size = 160, cx = 80, cy = 80, r = 76, ir = 46;
    const chart = svg('svg', { viewBox: `0 0 ${size} ${size}`, class: 'saved-donut-chart', role: 'img', 'aria-label': caption });
    let angle = -Math.PI / 2;
    rows.forEach(row => {
        if (!row.seconds) return;
        const span = (row.seconds / total) * Math.PI * 2;
        // Todo en un proyecto: un arco no puede cerrar el círculo; va un anillo
        const slice = span >= Math.PI * 2 - 1e-6
            ? svg('circle', { cx, cy, r: (r + ir) / 2, class: 'donut-ring', 'stroke-width': r - ir })
            : svg('path', { d: arcPath(cx, cy, r, ir, angle, angle + span), class: 'donut-slice' });
        if (slice.tagName === 'circle') slice.style.stroke = row.color || 'var(--text-muted)';
        else slice.style.fill = row.color || 'var(--text-muted)';
        const tip = svg('title');
        tip.textContent = `${row.name}: ${format(row.seconds)} (${row.pct}%)`;
        slice.appendChild(tip);
        chart.appendChild(slice);
        angle += span;
    });
    const legend = el('ul', 'saved-donut-legend');
    rows.forEach(row => {
        const item = el('li');
        const dot = el('i', 'report-bar-dot');
        if (row.color) dot.style.background = row.color;
        item.append(dot, el('span', '', row.name), el('span', 'saved-donut-value', `${format(row.seconds)} (${row.pct}%)`));
        legend.appendChild(item);
    });
    const body = el('div', 'saved-donut-body');
    body.append(chart, legend);
    box.appendChild(body);
    return box;
}

function whereTimeWent(report) {
    const m = report.metrics;
    if (!m.total_seconds) return null;
    const p = m.previous || {};
    const donuts = el('div', 'saved-donuts');
    if (p.by_project) {
        donuts.appendChild(donut(`${rangeShort(p.date_from, p.date_to)} · ${hoursText(p.total_seconds)}`,
            p.by_project, p.total_seconds));
    }
    donuts.appendChild(donut(`${rangeShort(report.period_start, report.period_end)} · ${hoursText(m.total_seconds)}`,
        m.by_project, m.total_seconds));
    const parts = [donuts];
    // Grupos (1.34): el subtotal de cada uno, con lo que lo formó
    if (m.by_group && m.by_group.length) {
        parts.push(el('p', 'saved-chart-title', 'Por grupo'));
        parts.push(barList(m.by_group.map(g => ({
            name: g.name, color: g.color, seconds: g.seconds,
            note: [...g.projects, ...(g.own_seconds ? ['general'] : [])].join(', '),
        })), m.total_seconds, hoursText));
    }
    if (m.top_tasks.length) {
        parts.push(el('p', 'saved-chart-title', report.kind === 'week' ? 'Tareas principales de esta semana' : 'Tareas principales'));
        parts.push(barList(m.top_tasks.map(task => ({ name: task.title, color: task.color, seconds: task.seconds })), null, hoursText));
        // Leyenda de proyectos: el color de cada barra es el de su proyecto
        const seen = new Map();
        m.top_tasks.forEach(task => { if (task.project && !seen.has(task.project)) seen.set(task.project, task.color); });
        if (seen.size > 1) {
            const legend = el('div', 'report-legend');
            seen.forEach((color, name) => {
                const item = el('span', 'legend-item');
                const swatch = el('i', 'legend-swatch');
                if (color) swatch.style.background = color;
                item.append(swatch, document.createTextNode(name));
                legend.appendChild(item);
            });
            parts.push(legend);
        }
    }
    return reportCard('¿En qué se fue el tiempo?', ...parts);
}

// El mes: el proyecto principal por etiqueta ("Tesis por actividad")
function topProjectByTag(report) {
    const t = report.metrics.top_project_tags;
    if (report.kind !== 'month' || !t || !t.tags || t.tags.length < 2) return null;
    const rows = t.tags.map(tag => ({ name: tag.name, color: tag.color, seconds: tag.seconds }));
    if (t.untagged_seconds) rows.push({ name: 'Sin etiqueta', seconds: t.untagged_seconds, muted: true });
    return reportCard(`${t.project} por actividad`, barList(rows, null, hoursText),
        el('p', 'report-compare-small',
            `Las horas suman más de ${hoursText(t.seconds)} porque una sesión cuenta en cada etiqueta de su tarea.`));
}

// Dónde se trabajó (places.js). Los reportes de antes no traen by_place
function whereWorked(report) {
    const m = report.metrics;
    if (!m.by_place || !m.by_place.length) return null;
    // Lo de noche y los días no hábiles ya lo dice el texto
    return reportCard('¿Dónde trabajaste?', para((report.text || {}).places),
        barList(m.by_place.map(p => ({ ...p, muted: p.place_id === null })), m.total_seconds, hoursText));
}

function closingCard(closing) {
    if (!closing) return null;
    if (typeof closing === 'string') return reportCard('Cierre', para(closing));   // reportes de antes
    const box = el('div', 'saved-closing');
    [['Bien hecho:', closing.well_done], ['Tip:', closing.tip]].forEach(([label, text]) => {
        if (!text) return;
        const item = el('p', 'saved-closing-item');
        item.append(el('strong', '', label), document.createTextNode(` ${text}`));
        box.appendChild(item);
    });
    return reportCard('Cierre', box);
}

function reviewLine(item) {
    const parts = [`${shortDay(item.date)} ${item.start}–${item.end}`, hoursText(item.seconds)];
    if (item.task) parts.push(item.task);
    return parts.join(' · ');
}

function savedReview(m) {
    const r = m.to_review;
    const groups = [
        ['Sin confirmar', r.unconfirmed.map(reviewLine)],
        ['De más de 4 h', r.long_sessions.map(reviewLine)],
        ['Se enciman con la siguiente', r.overlaps.map(o => `${reviewLine(o.first)} / ${reviewLine(o.second)}`)],
        ['Duración mayor que su horario', r.inconsistent.map(reviewLine)],
    ].filter(([, items]) => items.length);
    if (!groups.length) return null;
    const box = el('div', 'saved-report-review');
    groups.forEach(([title, items]) => {
        box.appendChild(el('p', 'work-subtitle', title));
        const list = el('ul', 'saved-report-points');
        items.forEach(text => list.appendChild(el('li', '', text)));
        box.appendChild(list);
    });
    return reportCard('Registros a revisar', box);
}

function nextStepsTitle(report) {
    if (kindPeriod(report.kind) === 'week') return 'Para la próxima semana';
    const end = dateFromKey(report.period_end);
    return `Metas para ${MONTH_NAMES[(end.getMonth() + 1) % 12]}`;
}

function renderTimeReport(report) {
    const m = report.metrics;
    const t = report.text || {};
    const review = m.unconfirmed_seconds
        ? el('p', 'report-review-note', `Incluye ${hoursText(m.unconfirmed_seconds)} sin confirmar.`)
        : null;
    savedBody.replaceChildren(...[
        reportCard('Resumen', para(t.summary), para(t.data_cleanup, 'saved-report-text muted'), review),
        reportCard('Métricas', metricsTable(report), report.kind === 'month' ? monthWeekChart(report) : weekDayChart(report)),
        whereTimeWent(report),
        topProjectByTag(report),
        whereWorked(report),
        listCard('Patrones', t.patterns),
        listCard('Legibilidad y etiquetado', t.legibility),
        t.comparison ? reportCard('Comparativa', para(t.comparison)) : null,
        listCard('Observaciones', t.observations),
        listCard(nextStepsTitle(report), t.next_steps),
        listCard('Recomendaciones', t.recommendations),   // reportes de antes
        closingCard(t.closing),
        savedReview(m),
    ].filter(Boolean));
}


// ============================================
// Reporte de hábitos (1.23): las mismas piezas que el de tiempo
// ============================================

function habitName(h) {
    return h.icon ? `${h.icon} ${h.label}` : h.label;
}

function pctText(value) {
    return value === null || value === undefined ? '—' : `${value} %`;
}

// La tabla de métricas, periodo anterior contra este (como la del de tiempo)
function compareTable(report, prevRange, rows) {
    const partial = report.through < report.period_end;
    const table = el('table', 'saved-metrics');
    const head = el('tr');
    head.append(el('th', '', 'Métrica'));
    if (prevRange) head.append(el('th', '', rangeShort(prevRange[0], prevRange[1])));
    head.append(el('th', '', `${rangeShort(report.period_start, report.period_end)}${partial ? ' (parcial)' : ''}`));
    const thead = el('thead');
    thead.appendChild(head);
    const tbody = el('tbody');
    rows.forEach(([label, before, now]) => {
        const tr = el('tr');
        tr.append(el('th', '', label));
        if (prevRange) tr.append(el('td', '', before));
        tr.append(el('td', '', now));
        tbody.appendChild(tr);
    });
    table.append(thead, tbody);
    const wrap = el('div', 'saved-metrics-wrap');
    wrap.appendChild(table);
    return wrap;
}

function habitsMetricsTable(report) {
    const m = report.metrics;
    const p = m.previous || {};
    const has = Boolean(p.date_from);
    const partial = report.through < report.period_end;
    const marks = (done, possible, pct) => (possible ? `${done} de ${possible} (${pctText(pct)})` : '—');
    return compareTable(report, has ? [p.date_from, p.date_to] : null, [
        ['Cumplimiento (marcas hechas de las posibles)', marks(p.done_total, p.possible_total, p.completion_pct),
            marks(m.done_total, m.possible_total, m.completion_pct)],
        ['Días con algún hábito / que contaban', has ? `${p.active_days} de ${p.counted_days}` : '—',
            `${m.active_days} de ${m.counted_days}${partial ? ' hasta hoy' : ''}`],
        ['Racha al cierre', has ? String(p.streak) : '—', `${m.streak} (mejor ${m.best_streak})`],
        // Reportes de antes de la 1.23 no traen estos conteos del periodo anterior
        ['Días sin ningún hábito', p.missed_count ?? '—', String(m.missed_days.length)],
        ['Días protegidos 🛡️', p.protected_count ?? '—', String(m.protected_days.length)],
        ['Descanso, vacaciones o festivo', p.off_count ?? '—', String(m.off_days.length)],
    ]);
}

// La semana: hábitos hechos por día, la anterior (tenue) y esta, como las horas del de tiempo
function habitWeekChart(report) {
    const m = report.metrics;
    const prevDays = (m.previous && m.previous.by_day) || [];
    const days = m.days.map((d, i) => ({ ...d, count: d.done.length, prev: (prevDays[i] || {}).count || 0 }));
    const W = chartWidthFor(), H = 210, L = 30, R = 6, T = 18, B = 40;
    const peak = Math.max(1, m.habits.length, ...days.map(d => Math.max(d.count, d.prev)));
    // chartFrame mide en horas: un hábito = una "hora" del eje
    const { chart, y, base } = chartFrame(peak * 3600, W, H, L, T, B, R);
    chart.setAttribute('aria-label', 'Hábitos hechos por día, esta semana y la anterior');
    const step = (W - L - R) / days.length;
    const barW = Math.max(6, Math.min(28, step * 0.32));
    days.forEach((day, i) => {
        const cx = L + step * i + step / 2;
        [{ value: day.prev, x: cx - barW - 1, cls: 'chart-bar-prev', label: 'semana anterior' },
            { value: day.count, x: cx + 1, cls: 'chart-bar', label: 'esta semana' }].forEach(bar => {
            if (!bar.value) return;
            const top = y(bar.value * 3600);
            const rect = svg('rect', { x: bar.x, y: top, width: barW, height: base - top, rx: 3, class: bar.cls });
            const tip = svg('title');
            tip.textContent = `${weekdayShort(day.date)} · ${bar.label}: ${bar.value} ${bar.value === 1 ? 'hábito' : 'hábitos'}`;
            rect.appendChild(tip);
            chart.appendChild(rect);
        });
        if (day.count) {
            chart.appendChild(svgText({ x: cx + 1 + barW / 2, y: y(day.count * 3600) - 5, class: 'chart-value', 'text-anchor': 'middle' },
                String(day.count)));
        }
        const note = day.count ? '' : (HABIT_DAY_NOTE[day.status] || (day.status === 'off'
            ? (day.reason === 'descanso' || day.reason === 'vacaciones' ? day.reason : 'festivo') : ''));
        if (note && note !== '—') {
            const nx = cx + 1 + barW / 2 + 4;
            chart.appendChild(svgText({ x: nx, y: base - 4, class: 'chart-note', transform: `rotate(-90 ${nx} ${base - 4})` }, note));
        }
        chart.appendChild(svgText({ x: cx, y: H - B + 17, class: 'chart-axis', 'text-anchor': 'middle' }, weekdayShort(day.date)));
        chart.appendChild(svgText({ x: cx, y: H - B + 30, class: 'chart-axis small', 'text-anchor': 'middle' },
            String(dateFromKey(day.date).getDate())));
    });
    const p = m.previous || {};
    const box = el('div', 'saved-chart');
    box.append(el('p', 'saved-chart-title', 'Hábitos hechos por día'), chart);
    if (p.date_from) {
        box.appendChild(legendOf([
            ['prev', `Semana ${rangeShort(p.date_from, p.date_to)}`],
            ['current', `Semana ${rangeShort(report.period_start, report.period_end)}`],
        ]));
    }
    return box;
}

// Barras con su % (semanas del mes, días de la semana) en el eje de 0 a 100
function pctColumns(title, items) {
    if (!items.length) return null;
    const W = chartWidthFor(), H = 210, L = 30, R = 6, T = 18, B = 44;
    const { chart, y, base } = chartFrame(100 * 3600, W, H, L, T, B, R);
    chart.setAttribute('aria-label', title);
    const step = (W - L - R) / items.length;
    const barW = Math.max(10, Math.min(60, step * 0.55));
    items.forEach((item, i) => {
        const cx = L + step * i + step / 2;
        if (item.pct) {
            const top = y(item.pct * 3600);
            const rect = svg('rect', { x: cx - barW / 2, y: top, width: barW, height: base - top, rx: 3, class: 'chart-bar' });
            const tip = svg('title');
            tip.textContent = `${item.label}: ${pctText(item.pct)}`;
            rect.appendChild(tip);
            chart.appendChild(rect);
        }
        if (item.pct !== null && item.pct !== undefined) {
            chart.appendChild(svgText({ x: cx, y: (item.pct ? y(item.pct * 3600) : base) - 5, class: 'chart-value', 'text-anchor': 'middle' },
                pctText(item.pct)));
        }
        chart.appendChild(svgText({ x: cx, y: H - B + 17, class: 'chart-axis', 'text-anchor': 'middle' }, item.label));
        if (item.sub) chart.appendChild(svgText({ x: cx, y: H - B + 31, class: 'chart-axis small', 'text-anchor': 'middle' }, item.sub));
    });
    const box = el('div', 'saved-chart');
    box.append(el('p', 'saved-chart-title', title), chart);
    return box;
}

function habitMonthChart(report) {
    return pctColumns('Cumplimiento por semana (%)', (report.metrics.by_week || []).map(w => ({
        label: rangeShort(w.start, w.end), pct: w.pending ? null : w.pct,
        sub: w.pending ? 'pendiente' : `${w.done} de ${w.possible}`,
    })));
}

function habitWeekdayChart(report) {
    const rows = report.metrics.by_weekday.filter(w => w.possible);
    if (rows.length < 2 || kindPeriod(report.kind) !== 'month') return null;
    return reportCard('Por día de la semana', pctColumns('Cumplimiento por día de la semana (%)',
        rows.map(w => ({ label: w.name.slice(0, 3).replace(/^./, c => c.toUpperCase()), pct: w.pct, sub: `${w.done} de ${w.possible}` }))));
}

// ¿Cómo te fue con cada hábito? Una dona por periodo (las marcas hechas de cada uno) y su tabla
function habitsBreakdown(report) {
    const m = report.metrics;
    const p = m.previous || {};
    const colors = new Map(m.habits.map(h => [h.key, h.color]));
    const icons = new Map(m.habits.map(h => [h.key, h.icon]));
    const share = (habits, total) => habits.filter(h => h.days_done).map(h => ({
        name: habitName({ label: h.label, icon: h.icon || icons.get(h.key) }), color: h.color || colors.get(h.key),
        seconds: h.days_done, pct: total ? Math.round(h.days_done * 100 / total) : 0,
    }));
    const days = n => `${n} ${n === 1 ? 'marca' : 'marcas'}`;
    const donuts = el('div', 'saved-donuts');
    if (p.habits) {
        donuts.appendChild(donut(`${rangeShort(p.date_from, p.date_to)} · ${days(p.done_total)}`,
            share(p.habits, p.done_total), p.done_total, days, 'Sin hábitos marcados.'));
    }
    donuts.appendChild(donut(`${rangeShort(report.period_start, report.period_end)} · ${days(m.done_total)}`,
        share(m.habits, m.done_total), m.done_total, days, 'Sin hábitos marcados.'));

    const prev = new Map((p.habits || []).map(h => [h.key, h]));
    const table = el('table', 'saved-metrics');
    const head = el('tr');
    ['Hábito', 'Antes', 'Ahora', 'Racha'].forEach(t => head.append(el('th', '', t)));
    const thead = el('thead');
    thead.appendChild(head);
    const tbody = el('tbody');
    m.habits.forEach(h => {
        const before = prev.get(h.key);
        const tr = el('tr');
        tr.append(el('th', '', habitName(h) + (h.active ? '' : ' (oculto)')),
            el('td', '', before && before.days_possible ? `${before.days_done} de ${before.days_possible} (${pctText(before.pct)})` : '—'),
            el('td', '', h.days_possible ? `${h.days_done} de ${h.days_possible} (${pctText(h.pct)})` : 'no contaba'),
            el('td', '', h.best_streak ? `${h.current_streak} (mejor ${h.best_streak})` : '—'));
        tbody.appendChild(tr);
    });
    table.append(thead, tbody);
    const wrap = el('div', 'saved-metrics-wrap');
    wrap.appendChild(table);
    return reportCard('¿Cómo te fue con cada hábito?', donuts, el('p', 'saved-chart-title', 'Cada hábito, de los días que contaban'), wrap);
}

const HABIT_DAY_NOTE = { missed: 'sin hábitos', protected: '🛡️ protegido', today: 'hoy', pending: 'pendiente', none: '—' };

function renderHabitsReport(report) {
    const t = report.text || {};
    savedBody.replaceChildren(...[
        reportCard('Resumen', para(t.summary), para(t.data_cleanup, 'saved-report-text muted')),
        reportCard('Métricas', habitsMetricsTable(report),
            kindPeriod(report.kind) === 'month' ? habitMonthChart(report) : habitWeekChart(report)),
        habitsBreakdown(report),
        habitWeekdayChart(report),
        // Las notas del periodo (1.25): lo que escribiste en cada día
        listCard('Tus notas', (report.metrics.notes || []).map(n => `${weekdayShort(n.date)} ${dateFromKey(n.date).getDate()} · ${n.habit}: ${n.text}`)),
        listCard('Patrones', t.patterns),
        t.comparison ? reportCard('Comparativa', para(t.comparison)) : null,
        listCard('Observaciones', t.observations),
        listCard(nextStepsTitle(report), t.next_steps),
        closingCard(t.closing),
    ].filter(Boolean));
}

// ============================================
// Reporte de costos (1.23, plan Maker): las mismas piezas que el de tiempo
// ============================================

function costsMetricsTable(report, currency) {
    const m = report.metrics;
    const p = m.previous || {};
    const has = Boolean(p.date_from);
    const now = m.currencies.find(c => c.currency === currency) || {};
    // Un mes anterior sin nada en esta moneda es $0.00, no "—" (eso es sin periodo anterior)
    const before = (p.currencies || []).find(c => c.currency === currency)
        || (has ? { total_cost_cents: 0, labor_cents: 0, costs_cents: 0, total_seconds: 0 } : null);
    const money = (row, field) => (row && row[field] !== undefined ? formatMoney(row[field], currency) : '—');
    const projects = list => list.filter(x => x.currency === currency).length;
    const hours = row => (row && row.total_seconds !== undefined ? hoursText(row.total_seconds) : '—');
    // Reportes guardados antes de que las monedas trajeran sus horas: las del mes salen de sus proyectos
    const nowHours = now.total_seconds !== undefined ? now : {
        total_seconds: m.projects.filter(x => x.currency === currency).reduce((sum, x) => sum + (x.total_seconds || 0), 0) };
    return compareTable(report, has ? [p.date_from, p.date_to] : null, [
        ['Costo del mes', money(before, 'total_cost_cents'), money(now, 'total_cost_cents')],
        ['Mano de obra (horas × tarifa)', money(before, 'labor_cents'), money(now, 'labor_cents')],
        ['Gastos', money(before, 'costs_cents'), money(now, 'costs_cents')],
        ['Horas en proyectos con costeo', hours(before), hours(nowHours)],
        ['Proyectos con actividad', has ? String(projects(p.projects || [])) : '—', String(projects(m.projects))],
    ]);
}

// Mano de obra y cada categoría como columnas, igual que la gráfica de la pestaña Costos
function costsMonthChart(m, currency) {
    const total = m.currencies.find(c => c.currency === currency) || {};
    const rows = [];
    if (total.labor_cents > 0) rows.push({ key: 'labor', name: 'Mano de obra', color: 'var(--accent)', cents: total.labor_cents });
    m.categories.filter(c => c.currency === currency)
        .forEach((c, i) => rows.push({ key: `report-cat-${i}`, name: c.name, color: c.color, cents: c.cents }));
    if (!rows.length) return null;
    const box = el('div', 'saved-chart');
    box.append(el('p', 'saved-chart-title', 'Costo del mes: mano de obra y gastos por categoría'), costsBreakdownChart(rows, currency));
    return box;
}

// ¿En qué se fue el dinero? Una dona por mes, cada proyecto con su parte del costo
function costsBreakdown(report, currency) {
    const m = report.metrics;
    const p = m.previous || {};
    const money = cents => formatMoney(cents, currency);
    const share = (projects) => {
        const rows = projects.filter(x => x.currency === currency && x.total_cost_cents > 0);
        const total = rows.reduce((sum, x) => sum + x.total_cost_cents, 0);
        return { total, rows: rows.map(x => ({ name: x.name, color: x.color, seconds: x.total_cost_cents,
            pct: total ? Math.round(x.total_cost_cents * 100 / total) : 0 })) };
    };
    const now = share(m.projects);
    const donuts = el('div', 'saved-donuts');
    const before = p.projects ? share(p.projects) : null;
    if (before && before.total) {
        donuts.appendChild(donut(`${savedPeriodLabel({ kind: 'month', period_start: p.date_from, period_end: p.date_to })} · ${money(before.total)}`,
            before.rows, before.total, money, 'Sin costos.'));
    }
    donuts.appendChild(donut(`${savedPeriodLabel(report)} · ${money(now.total)}`, now.rows, now.total, money, 'Sin costos.'));
    const parts = [donuts];
    // Grupos (1.34): el subtotal del mes de cada uno, con lo que lo formó
    const groups = (m.groups || []).filter(g => g.currency === currency && g.total_cost_cents > 0);
    if (groups.length) {
        parts.push(el('p', 'saved-chart-title', 'Por grupo'));
        parts.push(barList(groups.map(g => ({ name: g.name, seconds: g.total_cost_cents,
            note: [...g.projects, ...(g.own_cost_cents ? ['general'] : [])].join(', ') })), now.total, money));
    }
    const top = m.top_costs.filter(c => c.currency === currency);
    if (top.length) {
        // Cada gasto con el color de su categoría, el mismo de la gráfica de columnas
        const categoryColor = new Map(m.categories.filter(c => c.currency === currency).map(c => [c.name, c.color]));
        parts.push(el('p', 'saved-chart-title', 'Gastos más grandes'));
        parts.push(barList(top.map(c => ({ name: `${c.concept} · ${c.project}`, note: c.category,
            color: categoryColor.get(c.category), seconds: c.cents })), null, money));
    }
    return reportCard(m.currencies.length > 1 ? `¿En qué se fue el dinero? · ${currency}` : '¿En qué se fue el dinero?', ...parts);
}

function costsProjectsTable(m) {
    const table = el('table', 'saved-metrics');
    const head = el('tr');
    ['Proyecto', 'Horas', 'Mano de obra', 'Gastos', 'Costo del mes', 'Disponible', 'Margen']
        .forEach(text => head.append(el('th', '', text)));
    const thead = el('thead');
    thead.appendChild(head);
    const tbody = el('tbody');
    const money = (cents, cur) => (cents === null || cents === undefined ? '—' : formatMoney(cents, cur));
    m.projects.forEach(p => {
        const tr = el('tr');
        const acc = p.to_date;
        const left = el('td', acc.budget_left_cents < 0 ? 'negative' : '', money(acc.budget_left_cents, p.currency));
        const margin = el('td', acc.margin_cents < 0 ? 'negative' : '',
            p.kind === 'personal' ? '—' : money(acc.margin_cents, p.currency));
        // El grupo entre paréntesis; la fila del grupo mismo es su parte general
        const label = !p.group ? p.name : (p.is_group ? `${p.name} (general del grupo)` : `${p.name} (${p.group})`);
        tr.append(el('th', '', label), el('td', '', hoursText(p.total_seconds)),
            el('td', '', p.labor_cents === null ? 'sin tarifa' : money(p.labor_cents, p.currency)),
            el('td', '', money(p.costs_cents, p.currency)), el('td', '', money(p.total_cost_cents, p.currency)),
            left, margin);
        tbody.appendChild(tr);
    });
    table.append(thead, tbody);
    const wrap = el('div', 'saved-metrics-wrap');
    wrap.append(table, el('p', 'report-compare-small',
        'Disponible y margen son acumulados hasta el cierre del mes: el presupuesto y el precio son del proyecto entero.'));
    return wrap;
}

function renderCostsReport(report) {
    const m = report.metrics;
    const t = report.text || {};
    const currencies = m.currencies.map(c => c.currency);
    savedBody.replaceChildren(...[
        reportCard('Resumen', para(t.summary), para(t.data_cleanup, 'saved-report-text muted')),
        ...currencies.map(cur => reportCard(currencies.length > 1 ? `Métricas · ${cur}` : 'Métricas',
            costsMetricsTable(report, cur), costsMonthChart(m, cur))),
        ...currencies.map(cur => costsBreakdown(report, cur)),
        m.projects.length ? reportCard('Por proyecto', costsProjectsTable(m)) : null,
        listCard('Patrones', t.patterns),
        t.comparison ? reportCard('Comparativa', para(t.comparison)) : null,
        listCard('Presupuesto y margen', t.observations),
        listCard(nextStepsTitle(report), t.next_steps),
        closingCard(t.closing),
    ].filter(Boolean));
}

function renderSavedReport(report) {
    const subject = kindSubject(report.kind);
    if (subject === 'habits') renderHabitsReport(report);
    else if (subject === 'costs') renderCostsReport(report);
    else renderTimeReport(report);
}

// ============================================
// El modal: lista o reporte
// ============================================

function showSavedError(message) {
    if (message) showError(savedError, message);
    else savedError.classList.add('hidden');
}

function openSavedModal() {
    showModal(savedModal);
}

function closeSavedModal() {
    clearTimeout(savedState.statusTimer);
    savedStatus.textContent = '';
    hideModal(savedModal);
    document.body.classList.remove('saved-report-open');
    savedState.current = null;
}

// "Reporte generado ✓ 11:22 p.m." o "Espera 25 s…": se borra solo
function showSavedStatus(text, ms = 6000) {
    clearTimeout(savedState.statusTimer);
    savedStatus.textContent = text;
    if (ms) savedState.statusTimer = setTimeout(() => { savedStatus.textContent = ''; }, ms);
}

function secondsToWait() {
    return Math.max(0, Math.ceil((savedState.readyAt - Date.now()) / 1000));
}

// Con la IA encendida: cuántos textos le quedan hoy a la cuenta en el contador
// del tema (tiempo y hábitos comparten uno; costos tiene el suyo)
const AI_POOL_NAME = { time: 'reportes de tiempo y hábitos', habits: 'reportes de tiempo y hábitos', costs: 'reportes de costos' };

let aiUsageRequest = 0;   // solo la última petición escribe: dos a la vez no se pisan

async function refreshAiUsage(subject = 'time') {
    const request = ++aiUsageRequest;
    savedAiUsage.hidden = true;
    if (!aiOn()) return;
    try {
        const usage = await apiFetch(`/api/reports/ai-usage?subject=${subject}`);
        if (request !== aiUsageRequest || !usage.configured) return;
        savedAiUsage.textContent = `IA: te quedan ${usage.remaining} de ${usage.limit} textos hoy (${AI_POOL_NAME[subject]}).`;
        savedAiUsage.hidden = false;
    } catch (error) {
        // Sin el dato no pasa nada: el servidor igual pone el límite
    }
}

// Solo rehace los pasos y el tip: las cifras se recalculan con Regenerar
function rewriteLabel(report) {
    return report.text_source === 'ai' ? 'Rehacer sugerencias con IA' : 'Pedir sugerencias a la IA';
}

function showSavedReport(report) {
    savedState.current = report;
    savedState.readyAt = Date.now() + (report.regenerate_in || 0) * 1000;
    savedTitle.textContent = reportTitle(report.kind);
    savedMeta.replaceChildren(document.createTextNode(`${savedMetaText(report)} `), sourceBadge(report));
    savedActions.hidden = false;
    savedRewrite.hidden = !aiOn();
    savedRewrite.textContent = rewriteLabel(report);
    savedBack.hidden = !savedState.fromList;
    savedList.replaceChildren();
    savedList.hidden = true;
    document.body.classList.add('saved-report-open');
    renderSavedReport(report);
    // Por qué las sugerencias no son de la IA, si le tocaba (límite, error, sin configurar)
    if (report.text_note) {
        const note = report.text_note;
        showSavedError(`Las sugerencias salieron de las reglas: ${note.charAt(0).toLowerCase()}${note.slice(1)}.`);
    }
    savedModal.querySelector('.modal-content').scrollTop = 0;
    refreshAiUsage(kindSubject(report.kind));
}

function showSavedLoading(text) {
    savedTitle.textContent = text;
    savedMeta.textContent = '';
    // El contador del reporte de antes no se queda a la vista (puede ser de otro tema)
    aiUsageRequest++;
    savedAiUsage.hidden = true;
    savedActions.hidden = true;
    savedBack.hidden = true;
    savedList.hidden = true;
    savedBody.replaceChildren(el('p', 'reports-message', 'Un momento…'));
}

async function loadSavedList() {
    try {
        const data = await apiFetch('/api/reports');
        savedState.list = data.reports;
        savedState.loaded = true;
    } catch (error) {
        console.error('No se pudieron cargar los reportes guardados:', error);
    }
    syncSavedReportButton();
}

// La lista del modal: en Reportes, los de tiempo y hábitos; en Costos, los de costos
function listedReports() {
    const costs = savedState.scope === 'costs';
    return savedState.list.filter(r => (kindSubject(r.kind) === 'costs') === costs);
}

function renderSavedList() {
    savedState.current = null;
    aiUsageRequest++;
    savedAiUsage.hidden = true;
    const costs = savedState.scope === 'costs';
    document.body.classList.remove('saved-report-open');
    savedTitle.textContent = costs ? 'Reportes de costos' : 'Reportes guardados';
    savedMeta.textContent = costs
        ? 'El automático sale cada día 1, del mes anterior, si hubo gastos o tiempo en proyectos con costeo.'
        : 'Los automáticos salen cada lunes (la semana anterior) y cada día 1 (el mes anterior), si hubo tiempo registrado o hábitos marcados.';
    savedActions.hidden = true;
    savedBack.hidden = true;
    savedBody.replaceChildren();
    savedList.hidden = false;
    const reports = listedReports();
    if (!reports.length) {
        savedList.replaceChildren(el('li', 'work-empty', costs
            ? 'Aún no hay reportes de costos. Genera el de un mes aquí arriba, o espera al primero automático.'
            : 'Aún no hay reportes. Genera uno desde Reportes, con Semana o Mes, o espera al primero automático.'));
        return;
    }
    savedList.replaceChildren(...reports.map(report => {
        const item = el('li');
        const button = el('button', 'saved-report-row');
        button.type = 'button';
        button.dataset.id = String(report.id);
        const text = el('span', 'saved-report-row-text');
        text.append(el('strong', '', savedPeriodLabel(report)),
            el('small', '', `${reportTitle(report.kind)} · ${report.headline} · ${report.text_source === 'ai' ? '✨ IA' : 'reglas'}`));
        button.append(text, el('span', 'settings-item-go', '›'));
        item.appendChild(button);
        return item;
    }));
}

async function openSavedList(scope = 'reports') {
    showSavedError(null);
    savedState.scope = scope;
    savedState.fromList = false;
    openSavedModal();
    if (!savedState.loaded) {
        showSavedLoading('Reportes guardados');
        await loadSavedList();
    }
    renderSavedList();
}

async function openSavedReportById(id) {
    showSavedError(null);
    showSavedLoading('Reporte');
    try {
        showSavedReport(await apiFetch(`/api/reports/${id}`));
    } catch (error) {
        showSavedError(error.message);
    }
}

// Genera el reporte de un periodo. Si ya hay uno abierto (Regenerar), se queda
// a la vista mientras tanto, y si falla (p. ej. la espera) no se pierde. Si la IA
// falla, el servidor lo guarda igual con las sugerencias de reglas y dice por qué.
async function generateSavedReport(kind, periodStart) {
    const regenerating = Boolean(savedState.current);
    showSavedError(null);
    if (regenerating) {
        savedState.busy = true;
        savedRegenerate.disabled = true;
        savedRegenerate.textContent = 'Generando…';
    } else {
        showSavedLoading('Generando reporte…');
    }
    try {
        const report = await apiFetch('/api/reports', {
            method: 'POST',
            json: { kind, period_start: periodStart, today: getDateKey(new Date()) },
        });
        showSavedReport(report);
        showSavedStatus(`Reporte generado ✓ ${new Date().toLocaleTimeString('es-MX', { hour: '2-digit', minute: '2-digit' })}`);
    } catch (error) {
        if (error.status === 429) showSavedStatus(error.message);
        else showSavedError(error.message);
    } finally {
        savedState.busy = false;
        savedRegenerate.disabled = false;
        savedRegenerate.textContent = 'Regenerar';
    }
    await loadSavedList();
}

// Un clic dentro de la espera no manda nada: dice cuánto falta
function blockedByCooldown() {
    if (savedState.busy) return true;
    const wait = secondsToWait();
    if (!wait) return false;
    showSavedStatus(`Acabas de generarlo. Espera ${wait} s para volver a hacerlo.`, 4000);
    return true;
}

// ============================================
// El botón de la pestaña Reportes
// ============================================

const savedHabitsReportBtn = document.getElementById('savedHabitsReportBtn');

function savedFor(kind, start) {
    return savedState.list.find(r => r.kind === kind && r.period_start === start) || null;
}

function savedForCurrentRange(subject = 'time') {
    const { kind, from } = reportsState;
    if ((kind !== 'week' && kind !== 'month') || !from) return null;
    return savedFor(kindFor(subject, kind), getDateKey(from));
}

// Lo llama setRange() de reports.js en cada cambio de periodo
function syncSavedReportButton() {
    // Solo hay reportes guardados de una semana o un mes
    const custom = reportsState.kind !== 'week' && reportsState.kind !== 'month';
    savedReportBtn.hidden = custom;
    savedReportBtn.textContent = `${savedForCurrentRange('time') ? 'Ver' : 'Generar'} reporte de tiempo`;
    savedHabitsReportBtn.hidden = custom || !moduleEnabled('habits');
    savedHabitsReportBtn.textContent = `${savedForCurrentRange('habits') ? 'Ver' : 'Generar'} reporte de hábitos`;
    syncCostsReportControls();
}

// Abre el reporte de ese tema y periodo, o lo genera si aún no existe
async function openOrGenerate(kind, periodStart, scope) {
    savedState.scope = scope;
    savedState.fromList = false;
    openSavedModal();
    const existing = savedFor(kind, periodStart);
    if (existing) await openSavedReportById(existing.id);
    else await generateSavedReport(kind, periodStart);
}

[[savedReportBtn, 'time'], [savedHabitsReportBtn, 'habits']].forEach(([button, subject]) => {
    button.addEventListener('click', () => {
        const { kind, from } = reportsState;
        if (kind !== 'week' && kind !== 'month') return;
        openOrGenerate(kindFor(subject, kind), getDateKey(from), 'reports');
    });
});

document.getElementById('savedReportsListBtn').addEventListener('click', () => openSavedList('reports'));

// ============================================
// La pestaña Costos: el reporte de un mes (plan Maker)
// ============================================

const costsReportMonth = document.getElementById('costsReportMonth');
const costsReportBtn = document.getElementById('costsReportBtn');

// Los últimos 12 meses, el actual primero (fechas locales: el día 1 de cada uno)
function fillCostsReportMonths() {
    if (costsReportMonth.options.length) return;
    const now = new Date();
    for (let i = 0; i < 12; i++) {
        const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
        const name = MONTH_NAMES[d.getMonth()];
        costsReportMonth.appendChild(new Option(`${name.charAt(0).toUpperCase()}${name.slice(1)} ${d.getFullYear()}`, getDateKey(d)));
    }
}

function syncCostsReportControls() {
    fillCostsReportMonths();
    costsReportBtn.textContent = `${savedFor('costs-month', costsReportMonth.value) ? 'Ver' : 'Generar'} reporte`;
}

costsReportMonth.addEventListener('change', syncCostsReportControls);
costsReportBtn.addEventListener('click', () => openOrGenerate('costs-month', costsReportMonth.value, 'costs'));
document.getElementById('costsReportsListBtn').addEventListener('click', () => openSavedList('costs'));

savedList.addEventListener('click', (event) => {
    const row = event.target.closest('.saved-report-row');
    if (!row) return;
    savedState.fromList = true;
    openSavedReportById(Number(row.dataset.id));
});

savedBack.addEventListener('click', () => {
    showSavedError(null);
    renderSavedList();
});

savedRegenerate.addEventListener('click', () => {
    const report = savedState.current;
    if (!report || blockedByCooldown()) return;
    generateSavedReport(report.kind, report.period_start);
});

savedRewrite.addEventListener('click', async () => {
    const report = savedState.current;
    if (!report || blockedByCooldown()) return;
    showSavedError(null);
    savedState.busy = true;
    savedRewrite.disabled = true;
    savedRewrite.textContent = 'Escribiendo…';
    try {
        showSavedReport(await apiFetch(`/api/reports/${report.id}/rewrite`, { method: 'POST' }));
        showSavedStatus(`Sugerencias rehechas ✓ ${new Date().toLocaleTimeString('es-MX', { hour: '2-digit', minute: '2-digit' })}`);
    } catch (error) {
        // El reporte se queda como estaba
        savedRewrite.textContent = rewriteLabel(report);
        if (error.status === 429) showSavedStatus(error.message);
        else showSavedError(error.message);
        refreshAiUsage(kindSubject(report.kind));
    } finally {
        savedState.busy = false;
        savedRewrite.disabled = false;
    }
});

// Imprimir: las gráficas se dibujan al ancho de una hoja (dibujadas al de la
// pantalla, en el teléfono salían enormes y con las fechas encimadas) y se
// vuelven a dibujar al terminar. También si se imprime desde el menú del navegador.
function renderForPrint(printing) {
    if (!savedState.current || savedState.printing === printing) return;
    savedState.printing = printing;
    // El navegador pone document.title arriba de cada hoja y lo propone como nombre
    // del PDF: el del reporte, no el reloj del pomodoro (que no lo toca mientras)
    document.body.classList.toggle('printing-report', printing);
    if (printing) {
        savedState.pageTitle = document.title;
        document.title = `${reportTitle(savedState.current.kind)} · ${savedPeriodLabel(savedState.current)}`;
    } else {
        document.title = savedState.pageTitle;
    }
    renderSavedReport(savedState.current);
}

window.addEventListener('beforeprint', () => renderForPrint(true));
window.addEventListener('afterprint', () => renderForPrint(false));
document.getElementById('savedReportPrint').addEventListener('click', () => {
    renderForPrint(true);
    window.print();
});
document.getElementById('savedReportClose').addEventListener('click', closeSavedModal);
savedModal.querySelector('.modal-overlay').addEventListener('click', closeSavedModal);
document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || savedModal.classList.contains('hidden')) return;
    event.preventDefault();
    if (savedState.current && savedState.fromList) renderSavedList();
    else closeSavedModal();
});

// La lista se pide al entrar a Reportes o a Costos (es corta: sin cifras)
window.viewChangedHooks.push(viewId => {
    if ((viewId === 'reports' || viewId === 'costs') && getToken()) loadSavedList();
});
// Hábitos apagado: sin su botón
window.modulesChangedHooks.push(syncSavedReportButton);
window.appLogoutHooks.push(() => {
    savedState.list = [];
    savedState.loaded = false;
    closeSavedModal();
});
