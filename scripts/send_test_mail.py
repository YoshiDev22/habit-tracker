"""
Checks the mail settings of backend/.env (BACKLOG 26) by sending one test mail to the
address you give. The app's own mails (confirming an address, recovering an account) go
out the same way, so if this arrives, those do.

    .venv/bin/python scripts/send_test_mail.py --to you@example.com

Without --to it only says what is missing. It never prints the password.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

from backend import mailer  # noqa: E402

ENV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", ".env")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Send a test mail with the settings of backend/.env.")
    parser.add_argument("--to", help="where to send it; without it, only the settings are checked")
    args = parser.parse_args(argv)

    load_dotenv(ENV_PATH)
    problems = mailer.problems()
    if problems:
        print("El correo no está listo, así que la app funciona sin él:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("La configuración está completa.")
    if not args.to:
        return 0
    try:
        mailer.deliver(args.to, "Prueba de Habit Tracker",
                       "Hola:\n\nSi lees esto, Habit Tracker ya puede enviar correos.\n\n"
                       f"Los enlaces abrirán {mailer.app_link('').rstrip('#')}\n")
    except Exception as error:
        print(f"No se pudo enviar: {type(error).__name__}: {error}")
        return 1
    print("Enviado. Revisa que llegue, y que no caiga en correo no deseado.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
