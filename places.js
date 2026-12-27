// ============================================
// Lugares: where the work was done (BACKLOG 33)
// ============================================
//
// Three levels, the most specific one wins: the board's place, the task's and the
// one of the time record. The server applies the first two when a record is saved
// (backend/places.py); here they are only shown, and a place chosen by hand is sent.
// The history never changes when a board or a task does.

const placesState = {
    places: [],             // PlaceResponse[], in their order
    timerTaskId: undefined, // the task whose place the bar is showing
    timerDefault: null,     // the place the running time gets if nobody changes it
};

async function loadPlaces() {
    if (!getToken()) return;
    try {
        placesState.places = (await apiFetch('/api/places')).places;
    } catch (error) {
        console.error('Could not load the places:', error);
    }
}

function placeById(id) {
    return placesState.places.find(place => place.id === id) || null;
}

function boardPlaceId(boardId) {
    const board = boardState.boards.find(b => b.id === boardId);
    return board && board.place_id !== undefined ? board.place_id : null;
}

function taskPlaceId(task) {
    return task.place_id ?? boardPlaceId(task.board_id);
}

// The place a record of this task would get. The task may be on another board
async function defaultPlaceOf(taskId) {
    if (!taskId) return null;
    let task = boardState.tasks.find(t => t.id === taskId) || logTimeTasks.find(t => t.id === taskId);
    if (!task) {
        try {
            task = (await apiFetch('/api/tasks')).tasks.find(t => t.id === taskId);
        } catch (error) {
            return null;
        }
    }
    return task ? taskPlaceId(task) : null;
}

function fillPlaceSelect(select, emptyLabel, value) {
    select.replaceChildren(new Option(emptyLabel, ''),
        ...placesState.places.map(place => new Option(place.name, String(place.id))));
    select.value = placeById(value) ? String(value) : '';
}

function readPlaceSelect(select) {
    return select.value ? Number(select.value) : null;
}

// ============================================
// The card: "Lugar", empty = the board's
// ============================================

const cardPlaceSelect = document.getElementById('cardPlace');

function renderCardPlace(task) {
    const inherited = placeById(boardPlaceId(task.board_id));
    fillPlaceSelect(cardPlaceSelect, inherited ? `${inherited.name} (el del tablero)` : 'Sin lugar', task.place_id);
}

cardPlaceSelect.addEventListener('change', async () => {
    await patchCardTask({ place_id: readPlaceSelect(cardPlaceSelect) });
    syncTimerPlace();
});

// ============================================
// Registering or correcting time by hand
// ============================================

const logTimePlaceSelect = document.getElementById('logTimePlace');
let logTimePlaceTouched = false;

// A new record starts with its task's place and follows it until it is chosen by
// hand; one being corrected keeps its own, whatever its task says.
async function startLogTimePlace(session) {
    logTimePlaceTouched = !!session;
    fillPlaceSelect(logTimePlaceSelect, 'Sin lugar', session ? session.place_id : null);
    if (!session) await followLogTimeTask();
}

async function followLogTimeTask() {
    const taskId = Number(logTimeTaskEl.value) || null;
    const placeId = logTimePlaceTouched ? null : await defaultPlaceOf(taskId);
    if (logTimePlaceTouched || (Number(logTimeTaskEl.value) || null) !== taskId) return;
    fillPlaceSelect(logTimePlaceSelect, 'Sin lugar', placeId);
}

logTimePlaceSelect.addEventListener('change', () => { logTimePlaceTouched = true; });
logTimeTaskEl.addEventListener('change', followLogTimeTask);

// ============================================
// The timer bar: 📍 and the place of this record only
// ============================================

const pomodoroBarPlaceBtn = document.getElementById('pomodoroBarPlaceBtn');
const timerPlaceModal = document.getElementById('timerPlaceModal');
const timerPlaceList = document.getElementById('timerPlaceList');

// Chosen in the bar (pomoState.placeId, null = none) or the one it gets by default
function timerPlaceId() {
    return pomoState.placeId !== undefined ? pomoState.placeId : placesState.timerDefault;
}

// Whoever doesn't use places never sees the 📍
function usesPlaces() {
    return boardState.boards.some(b => b.place_id) || boardState.tasks.some(t => t.place_id)
        || placesState.places.some(p => p.session_count);
}

// renderPomoUI() calls it on every tick: it only writes what changed
function renderTimerPlace() {
    const working = pomoState.status !== 'idle' && ['stopwatch', 'focus'].includes(pomoState.mode);
    if (working && placesState.timerTaskId !== pomoState.taskId) syncTimerPlace();
    const place = placeById(timerPlaceId());
    const shown = working && placesState.places.length > 0 && (!!place || usesPlaces());
    pomodoroBarPlaceBtn.hidden = !shown;
    if (!shown) return;
    const text = `📍 ${place ? place.name : 'Sin lugar'}`;
    if (pomodoroBarPlaceBtn.textContent === text) return;
    pomodoroBarPlaceBtn.textContent = text;
    pomodoroBarPlaceBtn.setAttribute('aria-label', `Lugar: ${place ? place.name : 'sin lugar'}. Cambiarlo`);
}

async function syncTimerPlace() {
    const { taskId } = pomoState;
    placesState.timerTaskId = taskId;
    placesState.timerDefault = null;
    const placeId = await defaultPlaceOf(taskId);
    if (pomoState.taskId !== taskId) return;
    placesState.timerDefault = placeId;
    renderTimerPlace();
}

function openTimerPlace() {
    const current = timerPlaceId();
    timerPlaceList.replaceChildren(...[...placesState.places, { id: null, name: 'Sin lugar' }].map(place => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'timer-place-option';
        button.dataset.placeId = place.id === null ? '' : String(place.id);
        button.setAttribute('aria-pressed', String(place.id === (placeById(current) ? current : null)));
        const dot = document.createElement('i');
        dot.className = 'report-bar-dot';
        dot.style.background = place.color || 'var(--neutral-solid)';
        button.append(dot, document.createTextNode(place.name));
        return button;
    }));
    showModal(timerPlaceModal);
    timerPlaceList.querySelector('[aria-pressed="true"]').focus();
}

function closeTimerPlace() {
    hideModal(timerPlaceModal);
}

pomodoroBarPlaceBtn.addEventListener('click', (event) => {
    event.stopPropagation();   // the click on the bar goes to Tableros
    openTimerPlace();
});
timerPlaceList.addEventListener('click', (event) => {
    const button = event.target.closest('.timer-place-option');
    if (!button) return;
    closeTimerPlace();
    if (pomoState.status === 'idle') return;   // it ended meanwhile, here or in another tab
    pomoState.placeId = button.dataset.placeId ? Number(button.dataset.placeId) : null;
    savePomoState();
    renderTimerPlace();
    pomodoroBarPlaceBtn.focus();
});
document.getElementById('closeTimerPlaceBtn').addEventListener('click', closeTimerPlace);
timerPlaceModal.querySelector('.modal-overlay').addEventListener('click', closeTimerPlace);
document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || timerPlaceModal.classList.contains('hidden')) return;
    event.preventDefault();
    closeTimerPlace();
});

// ============================================
// Organizar › Lugares: the list, and the place of each board
// ============================================

const configPlacesEl = document.getElementById('configPlaces');
const configBoardPlacesEl = document.getElementById('configBoardPlaces');
const configPlaceForm = document.getElementById('configPlaceForm');

function renderConfigPlaces() {
    const { places } = placesState;
    configPlacesEl.replaceChildren(...places.map((place, index) => {
        const row = buildConfigRow({
            id: place.id, color: place.color, name: place.name, maxLength: 40,
            first: index === 0, last: index === places.length - 1, reorder: true, deleteClass: 'config-delete-place',
        });
        row.querySelector('.config-drag').remove();   // the arrows are enough for a short list
        return row;
    }));
    configBoardPlacesEl.replaceChildren(...configState.boards.filter(b => b.is_active).map(board => {
        const label = document.createElement('label');
        label.className = 'config-board-place';
        const name = document.createElement('span');
        name.textContent = board.name;
        const select = document.createElement('select');
        select.className = 'config-board-select';
        select.dataset.boardId = String(board.id);
        fillPlaceSelect(select, 'Sin lugar', board.place_id);
        label.append(name, select);
        return label;
    }));
}

configPlacesEl.addEventListener('change', (event) => {
    const row = event.target.closest('.config-row');
    if (!row) return;
    const url = `/api/places/${row.dataset.itemId}`;
    if (event.target.classList.contains('config-color')) {
        configAction(() => apiFetch(url, { method: 'PATCH', json: { color: event.target.value } }));
    } else if (event.target.classList.contains('config-name')) {
        const name = event.target.value.trim();
        if (name) configAction(() => apiFetch(url, { method: 'PATCH', json: { name } }));
        else renderConfigPlaces();
    }
});

configPlacesEl.addEventListener('click', (event) => {
    const row = event.target.closest('.config-row');
    if (!row) return;
    const placeId = Number(row.dataset.itemId);
    const move = event.target.closest('.config-move');
    if (move) {
        const requests = reorderRequests(placesState.places, placeId, Number(move.dataset.delta),
            place => `/api/places/${place.id}`);
        if (requests) configAction(requests);
    } else if (event.target.closest('.config-delete-place')) {
        // Without asking: one with time records is not deleted (409), so at most a
        // board or a task is left without its default
        configAction(() => apiFetch(`/api/places/${placeId}`, { method: 'DELETE' }));
    }
});

configPlaceForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const input = configPlaceForm.querySelector('input[type="text"]');
    const name = input.value.trim();
    if (!name) return;
    configAction(async () => {
        await apiFetch('/api/places', {
            method: 'POST', json: { name, color: document.getElementById('configPlaceColor').value },
        });
        input.value = '';
    });
});

configBoardPlacesEl.addEventListener('change', (event) => {
    const select = event.target.closest('select');
    if (!select) return;
    configAction(() => apiFetch(`/api/boards/${select.dataset.boardId}`, {
        method: 'PATCH', json: { place_id: readPlaceSelect(select) },
    }));
});

// ============================================
// Reports: time per place (reports.js and saved-reports.js)
// ============================================

// The rows of barList(), from `by_place` of /api/metrics. Work at night or on days off
// goes next to its place: that is how what is taken home shows.
function placeRows(byPlace, format) {
    return byPlace.map(p => ({
        name: p.name, color: p.color, seconds: p.seconds, muted: p.place_id === null,
        detail: [
            p.night_seconds >= 60 ? `${format(p.night_seconds)} de noche` : '',
            p.off_day_seconds >= 60 ? `${format(p.off_day_seconds)} en días no hábiles` : '',
        ].filter(Boolean).join(' · '),
    }));
}

function placeNote() {
    return el('p', 'report-compare-small', 'De noche es de las 19 a las 5 h.');
}

function resetPlaces() {
    Object.assign(placesState, { places: [], timerTaskId: undefined, timerDefault: null });
    if (!timerPlaceModal.classList.contains('hidden')) closeTimerPlace();
}

window.appDataHooks.push(loadPlaces);
// A board or a task may have changed place, or the tasks may have just arrived
window.projectsChangedHooks.push(() => {
    if (pomoState.status !== 'idle') syncTimerPlace();
});
window.appLogoutHooks.push(resetPlaces);
