"""Erzeugt den Passwort-Hash für den Login in die App (APP_PASSWORD_HASH in .env)."""
import getpass

from werkzeug.security import generate_password_hash

pw = getpass.getpass("Neues App-Passwort: ")
if pw != getpass.getpass("Wiederholen: "):
    raise SystemExit("Passwörter stimmen nicht überein.")
if len(pw) < 8:
    raise SystemExit("Bitte mindestens 8 Zeichen.")
print("\nIn .env eintragen:\n")
print(f"APP_PASSWORD_HASH={generate_password_hash(pw)}")
