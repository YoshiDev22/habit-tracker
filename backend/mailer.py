"""
The mail this app sends (BACKLOG 26): confirming an address and recovering an account.
Nothing else goes out by mail.

Through any SMTP service, with the standard library. The settings are of each instance
and live in backend/.env, never in the repo:

  SMTP_HOST      the service's server. Without it, MAIL_FROM or APP_URL, there is no mail
                 and the app works as before: an account is created on the spot and there
                 is no recovery (see is_configured)
  SMTP_PORT      587 by default (465 with SMTP_SECURITY=ssl)
  SMTP_SECURITY  starttls (default), ssl, or none (only for a server on this machine)
  SMTP_USER      optional, with SMTP_PASSWORD
  MAIL_FROM      who it comes from: "Habit Tracker <no-reply@your-domain.com>"
  APP_URL        the public address of the app, for the links. Never the request's Host
                 header: whoever asks for a link could point it at another site

Read on every call: after changing the .env, restarting the service is enough.
"""
import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import List
from urllib.parse import urlsplit

TIMEOUT_SECONDS = 20
SECURITY = ("starttls", "ssl", "none")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
# One address and nothing else: "a@x.com,b@y.com" passes the sign-up form's check, and as a
# header it would send the mail to both
ADDRESS = re.compile(r"[^\s@,;:<>()\[\]\"\\]+@[^\s@,;:<>()\[\]\"\\]+\.[^\s@,;:<>()\[\]\"\\.]+")


def _env(name: str) -> str:
    return (os.getenv(name) or "").strip()


def _security() -> str:
    return _env("SMTP_SECURITY").lower() or "starttls"


def problems() -> List[str]:
    """What is missing or wrong for the mail to go out, in Spanish. Empty: ready."""
    found = [f"Falta {name}" for name in ("SMTP_HOST", "MAIL_FROM", "APP_URL") if not _env(name)]
    if _env("MAIL_FROM") and "@" not in parseaddr(_env("MAIL_FROM"))[1]:
        found.append("MAIL_FROM no tiene un correo")
    if _env("APP_URL"):
        url = urlsplit(_env("APP_URL"))
        if not url.hostname or not (url.scheme == "https" or (url.scheme == "http" and url.hostname in LOCAL_HOSTS)):
            found.append("APP_URL debe empezar con https://")
    if _security() not in SECURITY:
        found.append(f"SMTP_SECURITY debe ser {', '.join(SECURITY)}")
    elif _security() == "none" and _env("SMTP_HOST") and _env("SMTP_HOST") not in LOCAL_HOSTS:
        found.append("SMTP_SECURITY=none solo vale con un servidor en esta misma máquina")
    if _env("SMTP_PORT") and not _env("SMTP_PORT").isdigit():
        found.append("SMTP_PORT debe ser un número")
    if bool(_env("SMTP_USER")) != bool(_env("SMTP_PASSWORD")):
        found.append("SMTP_USER y SMTP_PASSWORD van juntos")
    return found


def is_configured() -> bool:
    return not problems()


def valid_address(address: str) -> bool:
    return ADDRESS.fullmatch(address) is not None


def app_link(fragment: str) -> str:
    """A link to the app with its token after the #: a browser never sends that part, so
    it stays out of the server's logs, the proxy's and the Referer header."""
    return f"{_env('APP_URL').rstrip('/')}/#{fragment}"


def deliver(to: str, subject: str, text: str) -> None:
    """Sends one plain-text mail. Raises if it cannot."""
    if not valid_address(to):
        raise ValueError("Not a mail address")
    message = EmailMessage()
    message["From"] = _env("MAIL_FROM")
    message["To"] = to
    message["Subject"] = subject
    message["Date"] = formatdate()
    message["Message-ID"] = make_msgid(domain=parseaddr(_env("MAIL_FROM"))[1].rpartition("@")[2])
    # So an out-of-office reply does not come back
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(text)

    security = _security()
    port = int(_env("SMTP_PORT") or (465 if security == "ssl" else 587))
    context = ssl.create_default_context()
    if security == "ssl":
        server = smtplib.SMTP_SSL(_env("SMTP_HOST"), port, timeout=TIMEOUT_SECONDS, context=context)
    else:
        server = smtplib.SMTP(_env("SMTP_HOST"), port, timeout=TIMEOUT_SECONDS)
    with server:
        if security == "starttls":
            server.starttls(context=context)
        if _env("SMTP_USER"):
            server.login(_env("SMTP_USER"), _env("SMTP_PASSWORD"))
        server.send_message(message, to_addrs=[to])
