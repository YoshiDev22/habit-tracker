// ============================================
// Habits marked by time (1.35, backend/habit_time.py)
// ============================================
//
// A rule per habit: its projects, groups or tags have to add up to N minutes a day.
// The backend decides and marks; this file shows it. Three parts: the progress of
// each day in the calendar popover ("40 de 60 min · se marcó solo"), the message when
// today's mark changes on its own, and the page of a rule (Configuración › Hábitos ›
// ⏱). Loaded after projects.js and settings.js: it uses groupedProjects() and
// showSettingsPage().

const habitTimeState = {
    loaded: false,        // the first load announces nothing
    rules: [],            // GET /api/habits/time-rules
    months: {},           // "AAAA-MM" -> {date: {habit_key: {seconds, minutes, state}}}
    loading: new Set(),
    requestId: 0,         // drops the answers of an older refresh
    projects: [],         // of the open page, archived ones included
    tags: [],
    habitId: null,
    initial: '',          // the form as it was opened, to ask before losing changes
};

const HABIT_TOAST_MS = 7000;
const habitToast = document.getElementById('habitToast');
const habitTimeForm = document.getElementById('habitTimeForm');
const habitTimeHabit = document.getElementById('habitTimeHabit');
const habitTimeMinutes = document.getElementById('habitTimeMinutes');
const habitTimeProjects = document.getElementById('habitTimeProjects');
const habitTimeTags = document.getElementById('habitTimeTags');
const habitTimeTagsGroup = document.getElementById('habitTimeTagsGroup');
const habitTimeError = document.getElementById('habitTimeError');
const habitTimeStatus = document.getElementById('habitTimeStatus');
const habitTimeRemove = document.getElementById('habitTimeRemove');
let habitToastTimer = null;

function todayKey() {
    return getDateKey(new Date());
}

function habitTimeRule(habitId) {
    return habitTimeState.rules.find(rule => rule.habit_id === habitId) || null;
}

// ============================================
// Progress of each day
// ============================================

function habitTimeOn(dateKey, habit) {
    const month = habitTimeState.months[dateKey.slice(0, 7)];
    return (month && month[dateKey] && month[dateKey][habit]) || null;
}

async function fetchMonthTime(monthKey) {
    const [year, month] = monthKey.split('-').map(Number);
    const last = new Date(year, month, 0).getDate();
    const data = await apiFetch(`/api/habits/time-progress?date_from=${monthKey}-01&date_to=${monthKey}-${last}`);
    const byDate = {};
    (data.days || []).forEach(day => {
        (byDate[day.date] = byDate[day.date] || {})[day.habit_key] = day;
    });
    return byDate;
}

// Called by renderCalendar() with the month it shows, like its notes
async function loadMonthTime(year, month) {
    const key = monthKeyOf(year, month);
    if (habitTimeState.months[key] || habitTimeState.loading.has(key) || !getToken()) return;
    habitTimeState.loading.add(key);
    const requestId = habitTimeState.requestId;
    try {
        const byDate = await fetchMonthTime(key);
        if (requestId !== habitTimeState.requestId) return;
        habitTimeState.months[key] = byDate;
        refreshPopoverTime();
    } catch (error) {
        console.error('Error cargando el tiempo de los hábitos:', error);
    } finally {
        habitTimeState.loading.delete(key);
    }
}

function habitTimeText(dateKey, habit) {
    const day = habitTimeOn(dateKey, habit);
    if (!day || dateKey > todayKey()) return '';
    const done = !!(habitsData[dateKey] || {})[habit];
    const auto = day.state === 'auto';
    const origin = done ? (auto ? 'se marcó solo' : 'marcado a mano')
        : day.state === 'off' ? 'desmarcado a mano' : '';
    // The rule is gone, but it did mark this day
    if (day.minutes === null) return done && auto ? 'Se marcó solo por tiempo' : '';
    const text = `${Math.floor(day.seconds / 60)} de ${day.minutes} min`;
    return origin ? `${text} · ${origin}` : text;
}

// Under the habit in the popover, above its note
function buildHabitTime(row, dateKey, habit) {
    const text = document.createElement('p');
    text.className = 'habit-time-text';
    text.dataset.habit = habit;
    text.textContent = habitTimeText(dateKey, habit);
    text.hidden = !text.textContent;
    row.insertBefore(text, row.querySelector('.habit-note-text'));
}

function refreshPopoverTime() {
    if (!selectedDate) return;
    habitsList.querySelectorAll('.habit-time-text').forEach(text => {
        text.textContent = habitTimeText(selectedDate, text.dataset.habit);
        text.hidden = !text.textContent;
    });
}

// The user marked or unmarked it: that day is theirs, as the backend records it (habits.js)
function setManualMark(dateKey, habit, done) {
    const day = habitTimeOn(dateKey, habit);
    if (day) day.state = done ? null : 'off';
}

// ============================================
// When time changes
// ============================================

function showHabitToast(lines) {
    clearTimeout(habitToastTimer);
    habitToast.textContent = lines.join('\n');
    habitToast.classList.remove('hidden');
    habitToastTimer = setTimeout(() => habitToast.classList.add('hidden'), HABIT_TOAST_MS);
}

function announceHabitTime(before, dateKey) {
    const after = (habitTimeState.months[dateKey.slice(0, 7)] || {})[dateKey] || {};
    const lines = [];
    Object.keys(after).forEach(habit => {
        const was = before[habit];
        const now = after[habit];
        if (!was || now.minutes === null || (was.state === 'auto') === (now.state === 'auto')) return;
        const name = HABIT_LABELS[habit] || habit;
        const time = `${Math.floor(now.seconds / 60)} de ${now.minutes} min`;
        if (now.state === 'auto') {
            lines.push(`${name} se marcó solo: ${time}.`);
        } else if (now.state !== 'off' && !(habitsData[dateKey] || {})[habit]) {
            lines.push(`Se quitó la marca de ${name}: hoy llevas ${time}.`);
        }
    });
    if (lines.length) showHabitToast(lines);
}

// Everything that records, corrects or moves time ends in loadProjects(), and that
// runs projectsChangedHooks: the marks of the backend are read again here
async function refreshHabitTime() {
    if (!getToken() || !moduleEnabled('habits')) return;
    const requestId = ++habitTimeState.requestId;
    const dateKey = todayKey();
    const monthKey = dateKey.slice(0, 7);
    const before = habitTimeState.loaded ? { ...((habitTimeState.months[monthKey] || {})[dateKey] || {}) } : {};
    try {
        const [ruleData, byDate] = await Promise.all([
            apiFetch(`/api/habits/time-rules?today=${dateKey}`),
            fetchMonthTime(monthKey),
        ]);
        if (requestId !== habitTimeState.requestId) return;
        const first = !habitTimeState.loaded;
        habitTimeState.rules = ruleData.rules || [];
        habitTimeState.months = { [monthKey]: byDate };
        habitTimeState.loaded = true;
        // The first time loadHabitsModule() has just read them
        if (!first && habitTimeState.rules.length) await loadHabitsFromAPI();
        if (requestId !== habitTimeState.requestId) return;
        // The month on screen, when it is not the current one
        loadMonthTime(currentDate.getFullYear(), currentDate.getMonth());
        refreshPopoverTime();
        announceHabitTime(before, dateKey);
    } catch (error) {
        console.error('Error cargando los hábitos por tiempo:', error);
    }
}

// What the confirmation of deleting a project or a tag adds: its rules lose it
function habitRuleWarning({ projectId = null, tagId = null }) {
    const uses = habitTimeState.rules.filter(rule =>
        rule.project_ids.includes(projectId) || rule.tag_ids.includes(tagId));
    if (!uses.length) return '';
    const names = uses.map(rule => HABIT_LABELS[rule.habit_key] || rule.habit_key).join(', ');
    return uses.length === 1
        ? ` El hábito ${names} deja de contar su tiempo.`
        : ` Los hábitos ${names} dejan de contar su tiempo.`;
}

// ============================================
// The page of a rule
// ============================================

// "60 min al día de Tesis, Clases"; names come from the last list of projects and tags
function habitRuleSummary(rule) {
    const projects = new Map([...habitTimeState.projects, ...projectsState.projects].map(p => [p.id, p.name]));
    const tags = new Map([...habitTimeState.tags, ...boardState.tags].map(t => [t.id, t.name]));
    const names = [
        ...rule.project_ids.map(id => projects.get(id) || 'un proyecto archivado'),
        ...rule.tag_ids.map(id => tags.get(id)).filter(Boolean),
    ];
    return `Se marca solo con ${rule.minutes} min al día${names.length ? ` de ${names.join(', ')}` : ''}`;
}

// The ⏱ of each habit in Configuración, and its rule below when it has one. A habit
// that is not saved yet has no id: it gets the ⏱ after Guardar
function addHabitTimeButton(row, habitId) {
    if (!habitId) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'habit-time-btn';
    button.dataset.habitId = String(habitId);
    button.textContent = '⏱';
    button.title = 'Marcar por tiempo';
    button.setAttribute('aria-label', `Marcar ${row.dataset.habitLabel} por tiempo`);
    const summary = document.createElement('p');
    summary.className = 'habit-time-summary';
    row.insertBefore(button, row.querySelector('.habit-color'));
    row.appendChild(summary);
    syncHabitTimeRow(row);
}

function syncHabitTimeRow(row) {
    const button = row.querySelector('.habit-time-btn');
    if (!button) return;
    const rule = habitTimeRule(Number(button.dataset.habitId));
    button.classList.toggle('active', !!rule);
    const summary = row.querySelector('.habit-time-summary');
    summary.textContent = rule ? habitRuleSummary(rule) : '';
    summary.hidden = !rule;
}

function syncHabitTimeRows() {
    habitsOptions.querySelectorAll('.habit-option').forEach(syncHabitTimeRow);
}

function buildSourceOption({ kind, id, name, color, depth = 0, hint = '', checked }) {
    const option = document.createElement('label');
    option.className = 'module-option habit-time-source';
    if (depth) option.classList.add('in-group');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.dataset.kind = kind;
    input.value = String(id);
    input.checked = checked;
    const dot = document.createElement('span');
    dot.className = 'habit-suggestion-dot';
    dot.style.backgroundColor = color || '#95a5a6';
    const text = document.createElement('span');
    text.className = 'module-text';
    const label = document.createElement('span');
    label.textContent = name;
    text.appendChild(label);
    if (hint) {
        const small = document.createElement('span');
        small.className = 'module-hint';
        small.textContent = hint;
        text.appendChild(small);
    }
    option.append(input, dot, text);
    return option;
}

// The projects of a checked group already count: they show checked and locked
function syncGroupSources() {
    const byId = new Map([...habitTimeProjects.querySelectorAll('input')].map(input => [Number(input.value), input]));
    habitTimeState.projects.forEach(project => {
        const input = byId.get(project.id);
        const parent = byId.get(project.parent_id);
        if (!input || !parent) return;
        if (parent.checked) {
            if (!input.disabled) input.dataset.own = input.checked ? '1' : '';
            input.checked = true;
            input.disabled = true;
        } else if (input.disabled) {
            input.checked = input.dataset.own === '1';
            input.disabled = false;
        }
    });
}

function habitTimeFormValue() {
    const picked = kind => [...habitTimeForm.querySelectorAll(`input[data-kind="${kind}"]:checked:not(:disabled)`)]
        .map(input => Number(input.value));
    return { minutes: Number(habitTimeMinutes.value), project_ids: picked('project'), tag_ids: picked('tag') };
}

function isHabitTimeDirty() {
    return habitTimeState.habitId !== null && settingsPage === 'habit-time'
        && JSON.stringify(habitTimeFormValue()) !== habitTimeState.initial;
}

// Leaving the page (‹, Escape or ×): asks if the rule has unsaved changes
async function leaveHabitTime() {
    if (isHabitTimeDirty()) {
        const ok = await confirmDialog('Tienes cambios sin guardar en esta regla. ¿Seguro que quieres salir?', {
            confirmLabel: 'Salir sin guardar', cancelLabel: 'Seguir editando', danger: true,
        });
        if (!ok) return false;
    }
    habitTimeState.habitId = null;
    return true;
}

async function openHabitTime(habitId, name) {
    try {
        const [projectData, tagData, ruleData] = await Promise.all([
            apiFetch('/api/projects?include_inactive=true'),
            apiFetch('/api/tags'),
            apiFetch(`/api/habits/time-rules?today=${todayKey()}`),
        ]);
        habitTimeState.projects = projectData.projects;
        habitTimeState.tags = tagData.tags;
        habitTimeState.rules = ruleData.rules || [];
    } catch (error) {
        console.error('Error cargando la regla del hábito:', error);
        showError(document.getElementById('setupError'), error.message);
        return;
    }
    const rule = habitTimeRule(habitId);
    const own = new Set(rule ? rule.project_ids : []);
    const ownTags = new Set(rule ? rule.tag_ids : []);
    habitTimeState.habitId = habitId;
    habitTimeHabit.textContent = name;
    habitTimeMinutes.value = rule ? String(rule.minutes) : '';

    habitTimeProjects.replaceChildren();
    // An archived one shows only if the rule already uses it
    groupedProjects(habitTimeState.projects.filter(p => p.is_active || own.has(p.id))).forEach(({ project, depth, members }) => {
        const hints = [];
        if (members) hints.push(`Grupo: suma ${members === 1 ? 'su proyecto' : `sus ${members} proyectos`}`);
        if (!project.is_active) hints.push('Archivado');
        habitTimeProjects.appendChild(buildSourceOption({
            kind: 'project', id: project.id, name: project.icon ? `${project.icon} ${project.name}` : project.name,
            color: project.color, depth, hint: hints.join(' · '), checked: own.has(project.id),
        }));
    });
    habitTimeTags.replaceChildren();
    habitTimeState.tags.forEach(tag => {
        habitTimeTags.appendChild(buildSourceOption({
            kind: 'tag', id: tag.id, name: tag.name, color: tag.color, checked: ownTags.has(tag.id),
        }));
    });
    habitTimeTagsGroup.hidden = habitTimeState.tags.length === 0;
    syncGroupSources();
    habitTimeRemove.hidden = !rule;
    habitTimeError.classList.add('hidden');
    habitTimeStatus.textContent = '';
    habitTimeState.initial = JSON.stringify(habitTimeFormValue());
    showSettingsPage('habit-time');
}

habitTimeProjects.addEventListener('change', syncGroupSources);

habitTimeForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    habitTimeError.classList.add('hidden');
    habitTimeStatus.textContent = '';
    const value = habitTimeFormValue();
    if (!Number.isInteger(value.minutes) || value.minutes < 1 || value.minutes > 1440) {
        showError(habitTimeError, 'Los minutos van de 1 a 1440.');
        return;
    }
    if (!value.project_ids.length && !value.tag_ids.length) {
        showError(habitTimeError, 'Elige al menos un proyecto, grupo o etiqueta.');
        return;
    }
    const button = habitTimeForm.querySelector('button[type="submit"]');
    button.disabled = true;
    try {
        await apiFetch(`/api/habits/definitions/${habitTimeState.habitId}/time-rule?today=${todayKey()}`,
            { method: 'PUT', json: value });
        habitTimeState.initial = JSON.stringify(value);
        habitTimeRemove.hidden = false;
        await refreshHabitTime();
        syncHabitTimeRows();
        const rule = habitTimeRule(habitTimeState.habitId);
        const today = rule && habitTimeOn(todayKey(), rule.habit_key);
        habitTimeStatus.textContent = today
            ? `Guardado. Hoy llevas ${Math.floor(today.seconds / 60)} de ${today.minutes} min.` : 'Guardado.';
    } catch (error) {
        showError(habitTimeError, error.message);
    } finally {
        button.disabled = false;
    }
});

habitTimeRemove.addEventListener('click', async () => {
    const ok = await confirmDialog('El hábito se queda y lo marcas a mano. Los días que ya se marcaron no cambian.', {
        title: '¿Quitar la regla?', confirmLabel: 'Quitar', danger: true,
    });
    if (!ok) return;
    try {
        await apiFetch(`/api/habits/definitions/${habitTimeState.habitId}/time-rule`, { method: 'DELETE' });
        habitTimeState.habitId = null;
        await refreshHabitTime();
        syncHabitTimeRows();
        showSettingsPage('habits', { direction: 'back' });
    } catch (error) {
        showError(habitTimeError, error.message);
    }
});

habitsOptions.addEventListener('click', (event) => {
    const button = event.target.closest('.habit-time-btn');
    if (!button) return;
    event.preventDefault();
    const row = button.closest('.habit-option');
    openHabitTime(Number(button.dataset.habitId), habitDisplayName(getRowIcon(row), row.dataset.habitLabel));
});

function resetHabitTime() {
    Object.assign(habitTimeState, {
        loaded: false, rules: [], months: {}, projects: [], tags: [], habitId: null,
        requestId: habitTimeState.requestId + 1,
    });
    clearTimeout(habitToastTimer);
    habitToast.classList.add('hidden');
}

window.projectsChangedHooks.push(refreshHabitTime);
window.modulesChangedHooks.push(refreshHabitTime);
window.appLogoutHooks.push(resetHabitTime);
