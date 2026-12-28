// ============================================
// Entrar con el correo (BACKLOG 26)
// ============================================
//
// What needs mail, only where the instance can send it (GET /api/auth/options): asking for
// the link to recover the account, and the two links that arrive by mail, /#confirm=… and
// /#reset=…. All of it lives in one modal, #mailModal, one page at a time.

const mailModal = document.getElementById('mailModal');
const MAIL_PAGE_TITLES = {
    sent: 'Revisa tu correo',
    forgot: 'Recuperar tu cuenta',
    confirm: 'Confirma tu correo',
    reset: 'Elige otra contraseña',
    done: 'Contraseña cambiada',
};

// The link's token, read once and out of the address bar before anything else runs: it must
// not stay in the history nor be sent along if the page is shared
const MAIL_LINK = /^#(confirm|reset)=([\w.-]+)$/;
const mailLink = (() => {
    const match = location.hash.match(MAIL_LINK);
    if (!match) return null;
    history.replaceState(null, '', location.pathname + location.search);
    return { page: match[1], token: match[2] };
})();

// The installed app can open the link in its own window, already loaded: only the hash changes
window.addEventListener('hashchange', () => {
    if (MAIL_LINK.test(location.hash)) location.reload();
});

function openMailPage(name) {
    hideAllModals();
    mailModal.querySelectorAll('[data-mail-page]').forEach(page => {
        page.hidden = page.dataset.mailPage !== name;
        if (page.tagName === 'FORM') page.reset();
    });
    document.getElementById('mailTitle').textContent = MAIL_PAGE_TITLES[name];
    showModal(mailModal);
    const field = mailModal.querySelector('[data-mail-page]:not([hidden]) input');
    if (field) field.focus();
}

async function postAuth(path, body) {
    const response = await fetch(`${API_BASE_URL}/api/auth/${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
    });
    if (response.status === 204) return null;
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Revisa lo que escribiste');
    return data;
}

// One submit at a time, with its error in the form
function onMailSubmit(id, action) {
    const form = document.getElementById(id);
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        const button = form.querySelector('[type="submit"]');
        const errorEl = form.querySelector('.form-error');
        errorEl.classList.add('hidden');
        button.disabled = true;
        try {
            await action();
        } catch (error) {
            showError(errorEl, error.message);
        } finally {
            button.disabled = false;
        }
    });
}

// ---------- "Revisa tu correo" ----------

let resendMail = null;

// What was sent and to whom. `again` asks for it once more; the server never says whether
// that address has an account, so neither does this
function showMailSent(text, again) {
    openMailPage('sent');
    document.getElementById('mailSentText').textContent = text;
    document.getElementById('mailSentStatus').textContent = '';
    resendMail = again;
}

function showRegisterSent(email, again) {
    showMailSent(`Te enviamos un correo a ${email}. Abre su enlace para terminar de crear tu cuenta: vale 48 horas.`, again);
}

document.getElementById('mailResend').addEventListener('click', async (event) => {
    const statusEl = document.getElementById('mailSentStatus');
    event.target.disabled = true;
    try {
        await resendMail();
        statusEl.textContent = 'Listo, lo pedimos otra vez.';
    } catch (error) {
        statusEl.textContent = error.message;
    } finally {
        event.target.disabled = false;
    }
});

// ---------- Recovering the account ----------

document.getElementById('forgotBtn').addEventListener('click', () => {
    const email = document.getElementById('loginEmail').value;
    openMailPage('forgot');
    document.getElementById('forgotEmail').value = email;
});

onMailSubmit('forgotForm', async () => {
    const email = document.getElementById('forgotEmail').value;
    const ask = () => postAuth('forgot-password', { email });
    await ask();
    showMailSent(`Si ${email} tiene una cuenta, le llegará un enlace para elegir otra contraseña. Vale una hora.`, ask);
});

onMailSubmit('resetForm', async () => {
    const password = document.getElementById('resetPassword').value;
    if (password !== document.getElementById('resetPasswordAgain').value) {
        throw new Error('Las contraseñas no coinciden');
    }
    await postAuth('reset-password', { token: mailLink.token, new_password: password });
    openMailPage('done');
});

document.getElementById('mailDoneLogin').addEventListener('click', () => {
    // A session that was open here was closed with the others: reloading lands on the login screen
    if (isAuthenticated()) {
        location.reload();
        return;
    }
    hideAllModals();
    showModal(loginModal);
});

// ---------- Confirming the address ----------

onMailSubmit('confirmForm', async () => {
    const { access_token } = await postAuth('confirm', {
        token: mailLink.token, password: document.getElementById('confirmPassword').value
    });
    // Someone else's session on this device ends first, with its timer
    if (isAuthenticated()) handleLogout();
    saveToken(access_token);
    location.reload();
});

window.appInitHooks.push(async () => {
    if (mailLink) openMailPage(mailLink.page);
    try {
        const response = await fetch(`${API_BASE_URL}/api/auth/options`);
        const options = await response.json();
        document.getElementById('forgotLine').hidden = !options.email;
    } catch (error) {
        console.warn('Could not load /api/auth/options:', error);
    }
});
