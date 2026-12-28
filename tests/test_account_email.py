"""Accounts by mail (BACKLOG 26): confirming the address before the account exists, recovering
a forgotten password, and that no answer tells which addresses have an account."""
import re
from datetime import timedelta

import pytest
from sqlmodel import Session, select

from backend import account_email, mailer, ratelimit
from backend.database import engine
from backend.models import PendingRegistration, SecurityEvent, User, utc_now_naive

from smtp_stub import SmtpStub

PASSWORD = "secret123"
APP_URL = "https://app.example.com"
LINK = re.compile(re.escape(APP_URL) + r"/#(confirm|reset)=(\S+)")
SETTINGS = {"SMTP_HOST": "smtp.example.com", "MAIL_FROM": "Habit Tracker <no-reply@example.com>", "APP_URL": APP_URL}


@pytest.fixture
def outbox(monkeypatch):
    """Mail configured, and what would go out: (to, subject, text)."""
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    sent = []
    monkeypatch.setattr(mailer, "deliver", lambda to, subject, text: sent.append((to, subject, text)))
    return sent


def link(mail):
    page, token = LINK.search(mail[2]).groups()
    return page, token


def register(api, email="nueva@test.com", password=PASSWORD, **profile):
    api.token = None
    return api.call("POST", "/api/auth/register", {"email": email, "password": password, **profile})


def login(api, email="nueva@test.com", password=PASSWORD):
    api.token = None
    return api.call("POST", "/api/auth/login", form={"username": email, "password": password})


def rows(model):
    with Session(engine) as session:
        return session.exec(select(model)).all()


def kinds():
    return {event.kind for event in rows(SecurityEvent)}


# ---------- Without mail: everything as before ----------

def test_without_mail_nothing_changes(api):
    assert api.call("GET", "/api/auth/options", expect=200)[1] == {"email": False}
    status, body = register(api)
    assert status == 200 and body["email"] == "nueva@test.com" and "pending" not in body
    assert login(api)[0] == 200
    status, body = register(api)
    assert status == 400 and "ya está registrado" in body["detail"]
    assert api.call("POST", "/api/auth/forgot-password", {"email": "nueva@test.com"})[0] == 404


def test_accounts_from_before_keep_working_with_mail_on(api, monkeypatch):
    api.login("antes@test.com")
    session = api.token
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    assert login(api, "antes@test.com")[0] == 200
    api.token = session
    assert api.call("GET", "/api/auth/me")[0] == 200, "nor is an open session closed"


@pytest.mark.parametrize("name,value,problem", [
    ("SMTP_HOST", "", "Falta SMTP_HOST"), ("APP_URL", "", "Falta APP_URL"), ("MAIL_FROM", "nadie", "MAIL_FROM"),
    ("APP_URL", "http://app.example.com", "https://"), ("SMTP_SECURITY", "none", "misma máquina"),
    ("SMTP_SECURITY", "tls", "SMTP_SECURITY"), ("SMTP_PORT", "abc", "SMTP_PORT"), ("SMTP_USER", "yo", "van juntos")])
def test_half_configured_mail_counts_as_none(api, monkeypatch, name, value, problem):
    # Better an account without confirmation than one nobody can confirm
    for key, setting in {**SETTINGS, name: value}.items():
        monkeypatch.setenv(key, setting)
    assert any(problem in p for p in mailer.problems())
    assert api.call("GET", "/api/auth/options")[1] == {"email": False}
    assert register(api)[0] == 200


# ---------- Signing up ----------

def test_the_account_is_born_when_the_address_is_confirmed(api, outbox):
    assert api.call("GET", "/api/auth/options")[1] == {"email": True}
    status, body = register(api, display_name="  Ana ", first_name="")
    assert status == 202 and body == {"pending": True, "email": "nueva@test.com"}
    assert rows(User) == [], "no account yet"
    status, body = login(api)
    assert status == 403 and "Falta confirmar tu correo" in body["detail"]
    assert login(api, password="otra-cosa")[0] == 401, "only with the right password does it say so"

    to, subject, text = outbox[0]
    assert to == "nueva@test.com" and "48 horas" in text and "Confirma" in subject
    page, token = link(outbox[0])
    assert page == "confirm"
    assert rows(PendingRegistration)[0].token_hash != token, "only its hash is saved"
    status, body = api.call("POST", "/api/auth/confirm", {"token": token, "password": "otra-cosa"})
    assert status == 400 and "No es la contraseña" in body["detail"] and rows(User) == []
    _, body = api.call("POST", "/api/auth/confirm", {"token": token, "password": PASSWORD}, expect=200)
    api.token = body["access_token"]
    me = api.call("GET", "/api/auth/me", expect=200)[1]
    assert me["display_name"] == "Ana" and me["first_name"] is None
    assert rows(PendingRegistration) == []
    # The link works once
    api.token = None
    status, body = api.call("POST", "/api/auth/confirm", {"token": token, "password": PASSWORD})
    assert status == 400 and "ya no sirve" in body["detail"]
    assert login(api)[0] == 200 and "register" in kinds()


def test_signing_up_with_a_taken_address_says_nothing(api, outbox, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "")
    api.login("dueno@test.com")
    monkeypatch.setenv("SMTP_HOST", SETTINGS["SMTP_HOST"])
    taken, free = register(api, "dueno@test.com", "contraseña-ajena"), register(api, "libre@test.com")
    assert taken == (202, {"pending": True, "email": "dueno@test.com"})
    assert free == (202, {"pending": True, "email": "libre@test.com"})
    to, subject, text = outbox[0]
    assert to == "dueno@test.com" and "Ya tienes una cuenta" in subject and not LINK.search(text)
    assert [row.email for row in rows(PendingRegistration)] == ["libre@test.com"]
    assert login(api, "dueno@test.com", "contraseña-ajena")[0] == 401
    assert login(api, "dueno@test.com")[0] == 200


def test_who_gets_a_mail_they_did_not_ask_for_cannot_confirm_it(api, outbox):
    # Someone signs up with another person's address: that person can open the link, but
    # does not know the password, so no account is born with the stranger's
    register(api, "victima@test.com", "la-del-extraño")
    _, token = link(outbox[0])
    assert api.call("POST", "/api/auth/confirm", {"token": token, "password": "adivino"})[0] == 400
    # And she can still sign up herself; confirming one forgets the other
    register(api, "victima@test.com", PASSWORD)
    _, own = link(outbox[1])
    api.call("POST", "/api/auth/confirm", {"token": own, "password": PASSWORD}, expect=200)
    assert api.call("POST", "/api/auth/confirm", {"token": token, "password": "la-del-extraño"})[0] == 400
    assert login(api, "victima@test.com", "la-del-extraño")[0] == 401


def test_the_confirmation_expires_and_is_cleaned(api, outbox, capsys):
    register(api)
    _, token = link(outbox[0])
    with Session(engine) as session:
        row = session.exec(select(PendingRegistration)).one()
        assert timedelta(hours=47) < row.expires_at - utc_now_naive() <= timedelta(hours=48)
        row.expires_at = utc_now_naive() - timedelta(seconds=1)
        session.add(row)
        session.commit()
    assert api.call("POST", "/api/auth/confirm", {"token": token, "password": PASSWORD})[0] == 400
    assert login(api)[0] == 401
    from scripts import purge_accounts
    assert purge_accounts.main([]) == 0
    assert "1 unconfirmed sign-up(s) deleted" in capsys.readouterr().out
    assert rows(PendingRegistration) == []


def test_closing_registration_also_closes_confirming(api, outbox, monkeypatch):
    register(api)
    _, token = link(outbox[0])
    monkeypatch.setenv("ALLOW_REGISTRATION", "false")
    assert api.call("POST", "/api/auth/confirm", {"token": token, "password": PASSWORD})[0] == 403
    assert register(api, "otra@test.com")[0] == 403


def test_one_address_and_not_several(api, outbox):
    # It passes the form's check, and as a header it would send the mail to both
    for address in ("a@x.com,b@y.com", "<a@x.com", "a@x", "a@x.com;b"):
        assert register(api, address)[0] == 422, address
    assert outbox == [] and mailer.valid_address("ana.lopez+habitos@correo.example.com")


# ---------- Recovering the account ----------

def with_account(api, monkeypatch, email="yoshi@test.com"):
    monkeypatch.setenv("SMTP_HOST", "")
    api.login(email)
    monkeypatch.setenv("SMTP_HOST", SETTINGS["SMTP_HOST"])
    return api.token


def forgot(api, email):
    api.token = None
    return api.call("POST", "/api/auth/forgot-password", {"email": email})


def test_recovering_a_forgotten_password(api, outbox, monkeypatch):
    session = with_account(api, monkeypatch)
    # The same answer with or without an account, and only the owner gets a mail
    assert forgot(api, "yoshi@test.com") == forgot(api, "nadie@test.com") == (202, {"sent": True})
    assert [mail[0] for mail in outbox] == ["yoshi@test.com"]
    page, token = link(outbox[0])
    assert page == "reset"
    api.token = token
    assert api.call("GET", "/api/auth/me")[0] == 401, "the link is not a session"
    api.token = None
    assert api.call("POST", "/api/auth/reset-password", {"token": token, "new_password": "corta"})[0] == 422
    api.call("POST", "/api/auth/reset-password", {"token": token, "new_password": "nueva-456"}, expect=204)
    assert login(api, "yoshi@test.com")[0] == 401
    assert login(api, "yoshi@test.com", "nueva-456")[0] == 200
    api.token = session
    assert api.call("GET", "/api/auth/me")[0] == 401, "every session was closed"
    api.token = None
    status, body = api.call("POST", "/api/auth/reset-password", {"token": token, "new_password": "otra-789"})
    assert status == 400 and "ya no sirve" in body["detail"], "it works once"
    assert "password_reset" in kinds()


def test_a_session_is_not_a_recovery_link_and_links_expire(api, outbox, monkeypatch):
    session = with_account(api, monkeypatch)
    def reset(token):
        api.token = None
        return api.call("POST", "/api/auth/reset-password", {"token": token, "new_password": "nueva-456"})[0]
    assert reset(session) == 400 and reset("x") == 400
    monkeypatch.setattr(account_email, "RESET_MINUTES", -1)
    forgot(api, "yoshi@test.com")
    assert reset(link(outbox[0])[1]) == 400
    # Changing the password while logged in spends a link asked for before
    monkeypatch.setattr(account_email, "RESET_MINUTES", 60)
    forgot(api, "yoshi@test.com")
    api.token = session
    api.call("POST", "/api/auth/me/password", {"current_password": PASSWORD, "new_password": "cambiada-1"}, expect=200)
    assert reset(link(outbox[1])[1]) == 400


def test_the_mail_goes_to_the_saved_address(api, outbox, monkeypatch):
    with_account(api, monkeypatch, "Yoshi@test.com")
    forgot(api, " yoshi@TEST.com ")
    assert [mail[0] for mail in outbox] == ["Yoshi@test.com"]


def test_a_deactivated_account_gets_no_link(api, outbox, monkeypatch):
    with_account(api, monkeypatch)
    with Session(engine) as session:
        user = session.exec(select(User)).one()
        token = account_email.reset_token(user)
        user.is_active = False
        session.add(user)
        session.commit()
    assert forgot(api, "yoshi@test.com")[0] == 202 and outbox == []
    assert api.call("POST", "/api/auth/reset-password", {"token": token, "new_password": "nueva-456"})[0] == 400


# ---------- Limits ----------

def test_limits_do_not_tell_and_do_not_flood(api, outbox, monkeypatch):
    with_account(api, monkeypatch)
    ratelimit.reset_all()
    # By IP, 5 an hour, with or without an account
    for i in range(5):
        assert forgot(api, "yoshi@test.com" if i % 2 else f"nadie{i}@test.com")[0] == 202
    status, body = forgot(api, "yoshi@test.com")
    assert status == 429 and "demasiados correos" in body["detail"] and "reset_blocked" in kinds()
    # Signing up counts every try here: if only free addresses did, the limit would tell
    for _ in range(5):
        assert register(api, "yoshi@test.com")[0] == 202
    assert register(api, "libre@test.com")[0] == 429
    # One mailbox gets 3 an hour, whoever asks and whatever for
    assert [mail[0] for mail in outbox] == ["yoshi@test.com"] * 3


def test_a_failure_to_send_is_noted_and_answers_the_same(api, outbox, monkeypatch, caplog):
    with_account(api, monkeypatch)
    def broken(*args):
        raise OSError("yoshi@test.com refused")
    monkeypatch.setattr(mailer, "deliver", broken)
    assert forgot(api, "yoshi@test.com") == (202, {"sent": True})
    assert "mail_failed" in kinds()
    assert "Could not send a mail: OSError" in caplog.text and "yoshi@test.com" not in caplog.text


# ---------- What goes out, for real ----------

def test_a_real_mail_through_smtp(api, monkeypatch, capsys):
    stub = SmtpStub()
    for name, value in stub.env("http://localhost:8000/").items():
        monkeypatch.setenv(name, value)
    try:
        assert register(api)[0] == 202
        (recipients, message), = stub.messages
        assert recipients == ["nueva@test.com"] and message["To"] == "nueva@test.com"
        assert message["From"] == "Habit Tracker <no-reply@example.com>" and message["Date"] and message["Message-ID"]
        assert message["Auto-Submitted"] == "auto-generated"
        text = message.get_content()
        token = re.search(r"http://localhost:8000/#confirm=(\S+)", text).group(1)
        assert "contraseña que elegiste" in text and PASSWORD not in text
        api.call("POST", "/api/auth/confirm", {"token": token, "password": PASSWORD}, expect=200)
        # The script that checks the settings
        from scripts import send_test_mail
        assert send_test_mail.main([]) == 0 and len(stub.messages) == 1
        assert send_test_mail.main(["--to", "yo@test.com"]) == 0
        assert stub.messages[1][0] == ["yo@test.com"] and "Enviado" in capsys.readouterr().out
        monkeypatch.setenv("SMTP_HOST", "")
        assert send_test_mail.main([]) == 1 and "Falta SMTP_HOST" in capsys.readouterr().out
    finally:
        stub.close()


def test_the_privacy_notice_only_speaks_of_mail_when_there_is(client, monkeypatch):
    assert "recuperar tu contraseña" not in client.get("/privacidad").text
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    page = client.get("/privacidad").text
    assert "el servicio de correo de esta instalación, que recibe tu dirección" in page and "a\n        los dos días" in page
    monkeypatch.setenv("PRIVACY_MAIL", "Correo <X>")
    page = client.get("/privacidad").text
    assert "Correo &lt;X&gt;, que recibe tu dirección" in page and "<!--mail" not in page and "{{" not in page


def test_its_script_is_served(client):
    assert client.get("/auth-mail.js").status_code == 200 and "auth-mail.js" in client.get("/").text
