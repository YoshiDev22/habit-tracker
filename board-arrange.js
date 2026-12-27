// ============================================
// Tablero: the arrange mode (⇄), to move the columns and change their width
// ============================================
//
// Off, the board works as always. On, each column has a header to drag, two arrows and a
// right edge to stretch, and its cards rest: nothing moves or opens by accident. The
// order is the board's own (PATCH of each column, like Organizar). The width belongs to
// this device (localStorage), because a laptop and a monitor want different ones. On a
// phone, where one column shows at a time, only the arrows apply.
// Loaded after board.js: renderBoard() calls arrangeColumn() for every column.

// {columnId: px}. A column without a width grows to fill the board, as before
const COLUMN_WIDTHS_KEY = 'board_column_widths';
const COLUMN_WIDTH_MIN = 200;
const COLUMN_WIDTH_MAX = 640;
const COLUMN_WIDTH_STEP = 20;   // the arrow keys on the edge

const arrangeState = {
    on: false,
    drag: null,                 // {columnId, section, moved}
    saving: Promise.resolve(),  // the moves are saved one after another
    pending: 0,
};

const boardArrangeBtn = document.getElementById('boardArrangeBtn');
const boardArrangeBar = document.getElementById('boardArrangeBar');
const boardArrangeReset = document.getElementById('boardArrangeReset');
const boardArrangeError = document.getElementById('boardArrangeError');
const narrowBoardQuery = window.matchMedia('(max-width: 699px)');
const columnDropIndicator = document.createElement('div');
columnDropIndicator.className = 'column-drop-indicator';

// ============================================
// Widths
// ============================================

function readColumnWidths() {
    try {
        const widths = JSON.parse(readStored(COLUMN_WIDTHS_KEY) || '{}');
        return widths && typeof widths === 'object' ? widths : {};
    } catch (error) {
        return {};
    }
}

function clampColumnWidth(px) {
    return Math.round(Math.min(COLUMN_WIDTH_MAX, Math.max(COLUMN_WIDTH_MIN, px)));
}

function saveColumnWidths(changes) {
    const widths = { ...readColumnWidths(), ...changes };
    // Only of columns that still exist
    const ids = new Set(boardState.boards.flatMap(b => b.columns.map(c => String(c.id))));
    Object.keys(widths).forEach(id => {
        if (!ids.has(id) || widths[id] === null) delete widths[id];
    });
    writeStored(COLUMN_WIDTHS_KEY, JSON.stringify(widths));
    syncArrangeReset();
}

function paintColumnWidth(section, width) {
    section.style.flex = width ? `0 0 ${width}px` : '';
    const edge = section.querySelector('.column-edge');
    if (edge) edge.setAttribute('aria-valuenow', String(width || Math.round(section.offsetWidth)));
}

function syncArrangeReset() {
    const board = currentBoard();
    const widths = readColumnWidths();
    boardArrangeReset.hidden = !board || !board.columns.some(c => widths[c.id]);
}

function shownSections() {
    return [...boardColumns.querySelectorAll('.board-column')];
}

// Stretching one column must not move its left edge: the columns before it keep the
// width they have now, and the ones after it share the rest
function widthsUpTo(section) {
    const sections = shownSections();
    const widths = {};
    sections.slice(0, sections.indexOf(section) + 1).forEach(s => {
        widths[s.dataset.columnId] = clampColumnWidth(s.offsetWidth);
    });
    return widths;
}

function startColumnResize(event, section) {
    event.preventDefault();
    const id = section.dataset.columnId;
    const widths = widthsUpTo(section);
    const start = widths[id];
    const startX = event.clientX;
    shownSections().forEach(s => { if (widths[s.dataset.columnId]) paintColumnWidth(s, widths[s.dataset.columnId]); });
    document.body.classList.add('column-resizing');
    const move = e => {
        widths[id] = clampColumnWidth(start + e.clientX - startX);
        paintColumnWidth(section, widths[id]);
    };
    const end = () => {
        window.removeEventListener('pointermove', move);
        window.removeEventListener('pointerup', end);
        window.removeEventListener('pointercancel', end);
        document.body.classList.remove('column-resizing');
        saveColumnWidths(widths);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', end);
    window.addEventListener('pointercancel', end);
}

// ============================================
// Order
// ============================================

function columnMoveTargets(columnId) {
    const shown = shownSections().map(s => Number(s.dataset.columnId));
    const at = shown.indexOf(columnId);
    return {
        left: at > 0 ? shown[at - 1] : undefined,
        // Before the one after the next, or null = last
        right: at < shown.length - 1 ? (shown[at + 2] || null) : undefined,
    };
}

// Puts the column before `beforeId` (null = after the last one on screen). The order is
// that of every column of the board: the hidden ones keep their place
function moveColumn(columnId, beforeId) {
    const board = currentBoard();
    if (!board || beforeId === undefined || beforeId === columnId) return;
    const moved = board.columns.find(c => c.id === columnId);
    const others = board.columns.filter(c => c.id !== columnId);
    let index = others.findIndex(c => c.id === beforeId);
    if (beforeId === null) {
        const shown = shownSections().map(s => Number(s.dataset.columnId)).filter(id => id !== columnId);
        index = others.findIndex(c => c.id === shown[shown.length - 1]) + 1;
    }
    const list = [...others.slice(0, index), moved, ...others.slice(index)];
    if (list.every((column, i) => column.id === board.columns[i].id)) return;

    // The board shows it right away and the save follows
    boardArrangeError.classList.add('hidden');
    const changes = list.map((column, i) => ({ id: column.id, order: i, changed: column.order !== i })).filter(c => c.changed);
    list.forEach((column, i) => { column.order = i; });
    board.columns = list;
    renderBoard();

    arrangeState.pending++;
    arrangeState.saving = arrangeState.saving.then(async () => {
        try {
            await Promise.all(changes.map(change => apiFetch(`/api/boards/${board.id}/columns/${change.id}`,
                { method: 'PATCH', json: { order: change.order } })));
        } catch (error) {
            showError(boardArrangeError, error.message || 'No se pudo guardar el orden');
        }
        arrangeState.pending--;
        // With more moves waiting, reading the board now would undo them on screen
        if (arrangeState.pending) return;
        const focused = document.activeElement && document.activeElement.closest('.column-move');
        const columnId = focused && Number(focused.closest('.board-column').dataset.columnId);
        await loadBoard();
        if (focused) focusColumnMove(columnId, focused.dataset.move);
    });
}

// The board was painted again: the focus stays on the column that moved
function focusColumnMove(columnId, direction) {
    const moves = [...boardColumns.querySelectorAll(`.board-column[data-column-id="${columnId}"] .column-move:not(:disabled)`)];
    const next = moves.find(b => b.dataset.move === direction) || moves[0];
    if (next) next.focus();
}

function columnBeforePointer(clientX) {
    return shownSections().find(section => {
        if (section === arrangeState.drag.section) return false;
        const box = section.getBoundingClientRect();
        return clientX < box.left + box.width / 2;
    }) || null;
}

function moveColumnDrag(event) {
    const { drag } = arrangeState;
    if (!drag.moved && Math.abs(event.clientX - drag.startX) < 6) return;
    drag.moved = true;
    drag.section.classList.add('dragging');
    const before = columnBeforePointer(event.clientX);
    drag.beforeId = before ? Number(before.dataset.columnId) : null;
    boardColumns.insertBefore(columnDropIndicator, before);
    // Near an edge, the columns that do not fit come in
    const box = boardColumns.getBoundingClientRect();
    if (event.clientX > box.right - 40) boardColumns.scrollLeft += 16;
    else if (event.clientX < box.left + 40) boardColumns.scrollLeft -= 16;
}

function endColumnDrag(event) {
    const { drag } = arrangeState;
    window.removeEventListener('pointermove', moveColumnDrag);
    window.removeEventListener('pointerup', endColumnDrag);
    window.removeEventListener('pointercancel', endColumnDrag);
    arrangeState.drag = null;
    columnDropIndicator.remove();
    drag.section.classList.remove('dragging');
    if (drag.moved && event.type === 'pointerup') moveColumn(drag.columnId, drag.beforeId);
}

function startColumnDrag(event, section) {
    if (narrowBoardQuery.matches || arrangeState.drag) return;
    event.preventDefault();
    arrangeState.drag = { columnId: Number(section.dataset.columnId), section, startX: event.clientX, moved: false, beforeId: undefined };
    window.addEventListener('pointermove', moveColumnDrag);
    window.addEventListener('pointerup', endColumnDrag);
    window.addEventListener('pointercancel', endColumnDrag);
}

// ============================================
// Each column, called by renderBoard()
// ============================================

function arrangeColumn(section, column, position, total) {
    const width = readColumnWidths()[column.id];
    if (width) paintColumnWidth(section, clampColumnWidth(width));
    if (!arrangeState.on) return;

    section.querySelector('.board-cards').inert = true;
    const header = section.querySelector('.board-column-header');
    header.title = 'Arrastra para mover la columna';
    const left = configButton('config-action column-move', `Mover ${column.name} a la izquierda`, '←');
    left.dataset.move = 'left';
    left.disabled = position === 0;
    const right = configButton('config-action column-move', `Mover ${column.name} a la derecha`, '→');
    right.dataset.move = 'right';
    right.disabled = position === total - 1;
    header.prepend(left);
    header.append(right);

    const edge = document.createElement('div');
    edge.className = 'column-edge';
    edge.tabIndex = 0;
    edge.title = 'Arrastra para cambiar el ancho; doble clic para el ancho de siempre';
    edge.setAttribute('role', 'separator');
    edge.setAttribute('aria-orientation', 'vertical');
    edge.setAttribute('aria-label', `Ancho de ${column.name}`);
    edge.setAttribute('aria-valuemin', String(COLUMN_WIDTH_MIN));
    edge.setAttribute('aria-valuemax', String(COLUMN_WIDTH_MAX));
    edge.setAttribute('aria-valuenow', String(width || COLUMN_WIDTH_MIN));
    section.appendChild(edge);
}

boardColumns.addEventListener('pointerdown', (event) => {
    if (!arrangeState.on || event.button > 0) return;
    const section = event.target.closest('.board-column');
    if (!section) return;
    if (event.target.closest('.column-edge')) startColumnResize(event, section);
    else if (event.target.closest('.board-column-header') && !event.target.closest('button')) startColumnDrag(event, section);
});

boardColumns.addEventListener('click', (event) => {
    const button = event.target.closest('.column-move');
    if (!button) return;
    const columnId = Number(button.closest('.board-column').dataset.columnId);
    const direction = button.dataset.move;
    moveColumn(columnId, columnMoveTargets(columnId)[direction]);
    focusColumnMove(columnId, direction);
});

boardColumns.addEventListener('dblclick', (event) => {
    const edge = event.target.closest('.column-edge');
    if (!edge) return;
    const section = edge.closest('.board-column');
    saveColumnWidths({ [section.dataset.columnId]: null });
    paintColumnWidth(section, null);
});

// Its width is known only once every column is painted
boardColumns.addEventListener('focusin', (event) => {
    const edge = event.target.closest('.column-edge');
    if (edge) edge.setAttribute('aria-valuenow', String(edge.closest('.board-column').offsetWidth));
});

boardColumns.addEventListener('keydown', (event) => {
    const edge = event.target.closest('.column-edge');
    if (!edge || !['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    const section = edge.closest('.board-column');
    const id = section.dataset.columnId;
    const widths = widthsUpTo(section);
    widths[id] = clampColumnWidth(widths[id] + (event.key === 'ArrowRight' ? COLUMN_WIDTH_STEP : -COLUMN_WIDTH_STEP));
    shownSections().forEach(s => { if (widths[s.dataset.columnId]) paintColumnWidth(s, widths[s.dataset.columnId]); });
    saveColumnWidths(widths);
});

// On a tablet, dragging a column or its edge is not a swipe between tabs (projects.js)
['touchstart', 'touchmove'].forEach(type => boardColumns.addEventListener(type, (event) => {
    if (arrangeState.on && !narrowBoardQuery.matches && event.target.closest('.board-column-header, .column-edge')) {
        event.stopPropagation();
    }
}, { passive: true }));

// ============================================
// Turning it on and off
// ============================================

function setArrangeMode(on) {
    if (arrangeState.on === on) return;
    arrangeState.on = on;
    boardArrangeBtn.setAttribute('aria-pressed', String(on));
    boardArrangeBar.classList.toggle('hidden', !on);
    boardArrangeError.classList.add('hidden');
    boardView.classList.toggle('arranging', on);
    syncArrangeReset();
    renderBoard();
}

boardArrangeBtn.addEventListener('click', () => setArrangeMode(!arrangeState.on));
document.getElementById('boardArrangeDone').addEventListener('click', () => {
    setArrangeMode(false);
    boardArrangeBtn.focus();
});
boardArrangeReset.addEventListener('click', () => {
    const board = currentBoard();
    if (!board) return;
    saveColumnWidths(Object.fromEntries(board.columns.map(c => [c.id, null])));
    renderBoard();
});
document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || !arrangeState.on || document.querySelector('.modal:not(.hidden)')) return;
    setArrangeMode(false);
});
window.viewChangedHooks.push(viewId => { if (viewId !== 'projects') setArrangeMode(false); });
window.appLogoutHooks.push(() => setArrangeMode(false));
