// ============================================
// AI assistants: their keys, in Configuración › Asistentes (BACKLOG 55)
// ============================================
//
// Each assistant (Claude Code and the like) reads the account through /mcp with
// its own key: what it can read is chosen here, it expires, and one tap revokes
// it. The whole key exists only in the answer that creates it: this page shows
// it once and forgets it when the page or the modal closes.
//
// Three views of the same page, one at a time: the list, the form and the new
// key. The row in the menu and the page need the Asistentes module on
// ([data-assistants-only]); its checkbox shows only with access.

const assistantsPage = document.querySelector('.settings-page[data-section="assistants"]');
const assistantsList = document.getElementById('assistantsList');
const assistantsViews = {
    list: document.getElementById('assistantsListView'),
    form: document.getElementById('assistantForm'),
    created: document.getElementById('assistantCreated'),
};
const assistantForm = assistantsViews.form;
const assistantFormError = document.getElementById('assistantFormError');
const assistantsError = document.getElementById('assistantsError');
const ASSISTANT_PERMISSIONS = { tasks: 'Tareas', time: 'Tiempo', habits: 'Hábitos', metrics: 'Métricas' };
const ASSISTANT_STATES = { expired: 'Venció', revoked: 'Revocada' };

function showAssistantsView(name) {
    Object.entries(assistantsViews).forEach(([key, view]) => { view.hidden = key !== name; });
    if (name !== 'created') forgetAssistantKey();
    settingsScroll.scrollTop = 0;
}

function forgetAssistantKey() {
    ['assistantKey', 'assistantCommand'].forEach(id => { document.getElementById(id).textContent = ''; });
}

// UTC without a zone, as the backend stores it
function assistantDate(iso, options = { day: 'numeric', month: 'short', year: 'numeric' }) {
    return new Date(`${iso}Z`).toLocaleDateString('es-MX', options);
}

function assistantLastUse(iso) {
    if (!iso) return 'Todavía no se usa';
    const time = new Date(`${iso}Z`).toLocaleTimeString('es-MX', { hour: '2-digit', minute: '2-digit' });
    return `Último uso: ${assistantDate(iso, { day: 'numeric', month: 'short' })}, ${time}`;
}

function assistantRow(key) {
    const row = el('li', `assistant-row${key.state === 'active' ? '' : ' assistant-off'}`);
    const text = el('div', 'assistant-text');
    text.append(el('strong', '', key.name),
        el('span', 'module-hint', `Lee: ${key.permissions.map(p => ASSISTANT_PERMISSIONS[p] || p).join(', ')}`),
        el('span', 'module-hint', key.state === 'active'
            ? `${assistantLastUse(key.last_used_at)} · Vence el ${assistantDate(key.expires_at)}`
            : `${ASSISTANT_STATES[key.state]} el ${assistantDate(key.revoked_at || key.expires_at)}`),
        el('code', 'assistant-start', `${key.key_start}…`));
    row.append(text);
    if (key.state === 'active') {
        const revoke = el('button', 'submit-btn btn-neutral assistant-revoke', 'Revocar');
        revoke.type = 'button';
        revoke.setAttribute('aria-label', `Revocar la clave de ${key.name}`);
        revoke.addEventListener('click', () => revokeAssistant(key));
        row.append(revoke);
    }
    return row;
}

async function loadAssistants() {
    assistantsError.classList.add('hidden');
    let data;
    try {
        data = await apiFetch('/api/assistants/keys');
    } catch (error) {
        assistantsList.replaceChildren();
        showError(assistantsError, error.message);
        return;
    }
    const active = data.keys.filter(key => key.state === 'active').length;
    assistantsList.replaceChildren(...data.keys.map(assistantRow));
    document.getElementById('assistantsEmpty').hidden = data.keys.length > 0;
    document.getElementById('assistantNew').disabled = active >= data.max_active;
    document.getElementById('assistantsFull').hidden = active < data.max_active;
}

async function revokeAssistant(key) {
    const sure = await confirmDialog(`${key.name} dejará de leer tu cuenta ahora mismo. Para volver a conectarlo, crea otra clave.`,
        { title: '¿Revocar esta clave?', confirmLabel: 'Revocar', danger: true });
    if (!sure) return;
    try {
        await apiFetch(`/api/assistants/keys/${key.id}`, { method: 'DELETE' });
    } catch (error) {
        showError(assistantsError, error.message);
        return;
    }
    loadAssistants();
}

document.getElementById('assistantNew').addEventListener('click', () => {
    assistantForm.reset();
    assistantFormError.classList.add('hidden');
    // Without the Hábitos module there is nothing to read there
    document.getElementById('assistantHabits').hidden = !moduleEnabled('habits');
    showAssistantsView('form');
    document.getElementById('assistantName').focus();
});
document.getElementById('assistantCancel').addEventListener('click', () => showAssistantsView('list'));

assistantForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    assistantFormError.classList.add('hidden');
    const name = document.getElementById('assistantName').value.trim();
    const permissions = [...assistantForm.querySelectorAll('[name="permission"]:checked')].map(input => input.value);
    if (!name || !permissions.length) {
        showError(assistantFormError, name ? 'Elige al menos una cosa que pueda leer.' : 'Escribe el nombre del asistente.');
        return;
    }
    const submit = document.getElementById('assistantSubmit');
    submit.disabled = true;   // two taps would make two keys
    try {
        const created = await apiFetch('/api/assistants/keys', {
            method: 'POST',
            json: { name, permissions, days: Number(document.getElementById('assistantDays').value) },
        });
        showAssistantKey(created);
    } catch (error) {
        showError(assistantFormError, error.message);
    } finally {
        submit.disabled = false;
    }
});

function showAssistantKey(created) {
    const address = `${location.origin}/mcp`;
    document.getElementById('assistantCreatedName').textContent = created.name;
    document.getElementById('assistantKey').textContent = created.key;
    document.getElementById('assistantAddress').textContent = address;
    document.getElementById('assistantCommand').textContent =
        `claude mcp add --transport http habit-tracker ${address} --header "Authorization: Bearer ${created.key}"`;
    showAssistantsView('created');
}

assistantsViews.created.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-copy]');
    if (!button) return;
    const label = button.textContent;
    try {
        await copyText(document.getElementById(button.dataset.copy).textContent);
        button.textContent = 'Copiado ✓';
    } catch (error) {
        button.textContent = 'Cópialo a mano';
    }
    setTimeout(() => { button.textContent = label; }, 2000);
});
document.getElementById('assistantDone').addEventListener('click', () => {
    showAssistantsView('list');
    loadAssistants();
});

// Opening the page always starts at the list; leaving it, or closing Configuración, forgets the key
let assistantsOpen = false;
const assistantsObserver = new MutationObserver(() => {
    const open = assistantsPage.classList.contains('active') && !habitsSetupModal.classList.contains('hidden');
    if (open === assistantsOpen) return;
    assistantsOpen = open;
    showAssistantsView('list');
    if (open) loadAssistants();
});
[assistantsPage, habitsSetupModal].forEach(element => {
    assistantsObserver.observe(element, { attributes: true, attributeFilter: ['class'] });
});

function applyAssistantsModule() {
    const state = currentUser && currentUser.modules && currentUser.modules.assistants;
    document.getElementById('moduleAssistantsOption').hidden = !(state && state.allowed);
    document.querySelectorAll('[data-assistants-only]').forEach(part => { part.hidden = !moduleEnabled('assistants'); });
}

function resetAssistants() {
    forgetAssistantKey();
    assistantsList.replaceChildren();
    document.getElementById('moduleAssistantsOption').hidden = true;
    document.querySelectorAll('[data-assistants-only]').forEach(part => { part.hidden = true; });
}

window.appDataHooks.push(applyAssistantsModule);
window.modulesChangedHooks.push(applyAssistantsModule);
window.appLogoutHooks.push(resetAssistants);
