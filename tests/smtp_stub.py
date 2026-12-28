"""A tiny SMTP server for the tests (smtpd left the standard library in 3.12): it accepts
every mail and keeps it, so what is checked is what really went out through smtplib."""
import socket
import threading
from email import message_from_bytes, policy


class SmtpStub:
    def __init__(self):
        self.messages = []       # (recipients, EmailMessage)
        self._socket = socket.create_server(("127.0.0.1", 0))
        self.port = self._socket.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def env(self, app_url):
        return {"SMTP_HOST": "127.0.0.1", "SMTP_PORT": str(self.port), "SMTP_SECURITY": "none", "SMTP_USER": "",
                "SMTP_PASSWORD": "", "MAIL_FROM": "Habit Tracker <no-reply@example.com>", "APP_URL": app_url}

    def close(self):
        self._socket.close()

    def _serve(self):
        while True:
            try:
                connection, _ = self._socket.accept()
            except OSError:
                return
            threading.Thread(target=self._talk, args=(connection,), daemon=True).start()

    def _talk(self, connection):
        with connection, connection.makefile("rb") as lines:
            def say(text):
                connection.sendall(text.encode() + b"\r\n")
            say("220 stub")
            recipients = []
            for line in lines:
                command = line.decode().strip()
                verb = command.upper()
                if verb.startswith("RCPT TO:"):
                    recipients.append(command[8:].strip().strip("<>"))
                    say("250 ok")
                elif verb == "DATA":
                    say("354 go on")
                    body = b""
                    for part in lines:
                        if part == b".\r\n":
                            break
                        body += part[1:] if part.startswith(b"..") else part
                    self.messages.append((recipients, message_from_bytes(body, policy=policy.default)))
                    recipients = []
                    say("250 kept")
                elif verb == "QUIT":
                    say("221 bye")
                    return
                else:
                    say("250 ok")
