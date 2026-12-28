"""Accounts by mail (BACKLOG 26), against a server of its own with a tiny SMTP server behind:
sign up, "Revisa tu correo", the link that confirms, "¿Olvidaste tu contraseña?" and the
link that recovers, in phone and desktop size. Without mail, none of it shows."""
import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import api
from cdp import Browser

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from smtp_stub import SmtpStub  # noqa: E402

EMAIL = "una.direccion.bastante.larga.para.un.celular@correo.example.com"


def start_server(stub):
    """The app with mail configured, on an empty database."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    tmp = Path(os.environ["HABIT_UI_TMP"])
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{(tmp / 'auth_mail_own.db').as_posix()}",
           "SECRET_KEY": "test-secret-key-not-for-production", "PYTHONIOENCODING": "utf-8", "HABIT_HOLIDAYS_OFFLINE": "1",
           "AI_PROVIDER": "", "AI_BASE_URL": "", "AI_MODEL": "",
           "HABIT_NOVEDADES_FILE": str(tmp / "sin-novedades.md"),
           "HABIT_FINANCE_NOVEDADES_FILE": str(tmp / "sin-novedades.md"), **stub.env(base)}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1)
            return proc, base
        except Exception:
            assert proc.poll() is None, "the server did not start"
            time.sleep(0.2)
    raise AssertionError("the server did not answer")


async def main():
    stub = SmtpStub()
    proc, base = start_server(stub)
    b = Browser()
    await b.start()
    results = []

    def check(cond, label):
        encoding = sys.stdout.encoding or "utf-8"
        results.append(("OK  " if cond else "FAIL") + " " + label.encode(encoding, "replace").decode(encoding))

    async def fill(**values):
        for field, value in values.items():
            await b.js(f"document.getElementById({json.dumps(field)}).value = {json.dumps(value)}")

    async def submit(form):
        await b.js(f"document.querySelector('#{form} [type=\"submit\"]').click()")

    async def mail_page(title):
        """Waits for that page of #mailModal and returns its text."""
        return await b.wait_for(f"""(() => {{ const m = document.getElementById('mailModal');
            return !m.classList.contains('hidden') && document.getElementById('mailTitle').textContent === {json.dumps(title)}
                ? [...m.querySelectorAll('[data-mail-page]:not([hidden])')].map(p => p.innerText).join('|') : null; }})()""",
                                lambda v: v)

    async def next_mail(count):
        for _ in range(100):
            if len(stub.messages) >= count:
                break
            await asyncio.sleep(0.1)
        recipients, message = stub.messages[count - 1]
        text = message.get_content()
        found = re.search(r"(http\S+/#(?:confirm|reset)=\S+)", text)
        return recipients, found and found.group(1)

    async def fits(label):
        wide = await b.js("""Math.max(document.documentElement.scrollWidth,
            document.querySelector('#mailModal .modal-content').scrollWidth)""")
        check(wide <= 390, f"{label}: no horizontal overflow on a phone ({wide}px)")

    async def shot(name):
        await b.js("document.getAnimations().forEach(a => a.finish())")
        await b.shot(name, full=False)

    error = "(form => { const e = document.querySelector(`#${form} .form-error`); return e.classList.contains('hidden') ? '' : e.textContent; })"

    try:
        await b.viewport(390, 844, mobile=True)

        # Without mail (the server of conftest) the login does not offer what it cannot do
        await b.goto(api.BASE + "/")
        await b.wait_idle()
        await b.js("document.getElementById('showLoginBtn').click()")
        check(await b.js("document.getElementById('forgotLine').offsetParent === null"), "without mail, no recovery link")

        # Signing up: no session yet, only "check your mail"
        await b.goto(base + "/")
        await b.js("document.getElementById('showRegisterBtn').click()")
        await fill(registerEmail=EMAIL, registerPassword="secret123", registerConfirmPassword="secret123",
                   registerDisplayName="Ana")
        await submit("registerForm")
        text = await mail_page("Revisa tu correo")
        check(text and EMAIL in text and "48 horas" in text, f"after signing up it says to check the mail ({text})")
        check(await b.js("!isAuthenticated() && document.getElementById('registerModal').classList.contains('hidden')"),
              "and there is no session yet")
        await fits("check your mail")
        await shot("mail_sent_phone")
        recipients, first = await next_mail(1)
        check(recipients == [EMAIL] and first, f"the link arrives ({recipients})")

        # Send it again
        await b.js("document.getElementById('mailResend').click()")
        status = await b.wait_for("document.getElementById('mailSentStatus').textContent", lambda v: v)
        _, link = await next_mail(2)
        check("otra vez" in status and link and link != first, f"it can be sent again ({status})")

        # Logging in before confirming says what is missing
        await b.js("hideAllModals(); document.getElementById('showLoginBtn').click()")
        await fill(loginEmail=EMAIL, loginPassword="secret123")
        await submit("loginForm")
        said = await b.wait_for("document.getElementById('loginError').textContent", lambda v: v)
        check(said and "Falta confirmar tu correo" in said, f"logging in too early explains it ({said})")

        # The link: its token leaves the address bar; the wrong password does not confirm
        await b.goto(link)
        text = await mail_page("Confirma tu correo")
        check(text and await b.js("location.hash") == "" and "confirm=" not in await b.js("location.href"),
              "the link opens its page and leaves the address bar")
        await shot("mail_confirm_phone")
        await fits("confirm")
        await fill(confirmPassword="otra-cosa")
        await submit("confirmForm")
        said = await b.wait_for(f"{error}('confirmForm')", lambda v: v)
        check(said and "No es la contraseña" in said, f"another password does not confirm ({said})")
        await fill(confirmPassword="secret123")
        await b.mark_page()
        await submit("confirmForm")
        await b.wait_loaded()
        name = await b.wait_for("currentUser && currentUser.display_name", lambda v: v)
        check(name == "Ana", f"confirming enters the app ({name})")
        await b.wait_idle()

        await b.js("document.getElementById('habitsSetupModal').classList.add('hidden')")

        # Recovering: asked for from the login, with the address already typed there
        await b.js("handleLogout()")
        await b.js("document.getElementById('showLoginBtn').click()")
        await b.wait_for("!document.getElementById('forgotLine').hidden")
        await fill(loginEmail=EMAIL)
        await shot("mail_login_phone")
        await b.js("document.getElementById('forgotBtn').click()")
        await mail_page("Recuperar tu cuenta")
        check(await b.js("document.getElementById('forgotEmail').value") == EMAIL, "the address typed at login is kept")
        await submit("forgotForm")
        text = await mail_page("Revisa tu correo")
        check(text and text.startswith(f"Si {EMAIL} tiene una cuenta"), f"it does not say whether it exists ({text})")
        _, link = await next_mail(3)

        # With another session open on this device, the link still works and closes it
        token = await b.js("login(" + json.dumps(EMAIL) + ", 'secret123').then(t => t.access_token)")
        await b.js(f"saveToken({json.dumps(token)})")
        await b.goto(link)
        text = await mail_page("Elige otra contraseña")
        check(text and await b.js("location.hash") == "", "the recovery link opens its page")
        # The welcome of an account without habits opens on its own: it must not cover it
        await b.wait_for("!document.getElementById('habitsSetupModal').classList.contains('hidden')")
        top = await b.js("!!document.elementFromPoint(195, 420).closest('#mailModal')")
        check(top, "and stays above what the app opens on its own")
        await shot("mail_reset_phone")
        await fits("reset")
        await fill(resetPassword="nueva-456", resetPasswordAgain="nueva-457")
        await submit("resetForm")
        said = await b.wait_for(f"{error}('resetForm')", lambda v: v)
        check(said == "Las contraseñas no coinciden", f"both have to match ({said})")
        await b.wait_idle()
        await fill(resetPasswordAgain="nueva-456")
        await submit("resetForm")
        check(await mail_page("Contraseña cambiada"), "the password changes")
        await b.mark_page()
        await b.js("document.getElementById('mailDoneLogin').click()")
        await b.wait_loaded()
        check(await b.wait_for("!isAuthenticated() && !document.getElementById('authScreen').classList.contains('hidden')",
                               lambda v: v), "the session that was open is closed")
        await b.js("document.getElementById('showLoginBtn').click()")
        await fill(loginEmail=EMAIL, loginPassword="nueva-456")
        await submit("loginForm")
        check(await b.wait_for("currentUser && currentUser.display_name", lambda v: v) == "Ana", "the new password enters")
        await b.wait_idle()
        await b.js("handleLogout()")

        # A spent link says so
        await b.goto(link)
        await mail_page("Elige otra contraseña")
        await fill(resetPassword="otra-7890", resetPasswordAgain="otra-7890")
        await submit("resetForm")
        said = await b.wait_for(f"{error}('resetForm')", lambda v: v)
        check(said and "ya no sirve" in said, f"a spent link says so ({said})")

        # Largest text, and desktop
        await b.js("document.documentElement.setAttribute('data-text-size', 'xlarge')")
        await fits("largest text")
        await b.js("document.documentElement.removeAttribute('data-text-size')")
        await b.viewport(1280, 800)
        await b.js("showRegisterSent('ana@correo.example.com', async () => {})")
        await shot("mail_sent_desktop")
        await b.js("hideAllModals(); document.getElementById('showLoginBtn').click()")
        await shot("mail_login_desktop")
    finally:
        await b.close()
        proc.terminate()
        proc.wait(timeout=10)
        stub.close()

    print("\n".join(results))
    # The refusals this test causes on purpose (400, 401, 403) are network lines, not app errors
    errors = [c for c in b.console if c.startswith(("[error]", "[exception]")) and "Failed to load resource" not in c]
    print("console errors:", errors or "none")
    if any(r.startswith("FAIL") for r in results) or errors:
        raise AssertionError("\n".join(r for r in results if not r.startswith("OK")) + f"\nconsole errors: {errors}")


def test_auth_mail():
    asyncio.run(main())
