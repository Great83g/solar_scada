"""Validate a TLS mail connection before atomically saving root-only credentials."""
from email.headerregistry import Address
import getpass
import json
import os
from pathlib import Path
import tempfile
from transport import connect


def configure():
    if os.geteuid() != 0:
        raise SystemExit("Для настройки почты требуется sudo.")
    config = {"host": input("SMTP-сервер: ").strip()}
    mode = input("Защита соединения (starttls или ssl) [starttls]: ").strip().lower() or "starttls"
    if mode not in {"ssl", "starttls"} or not config["host"]:
        raise ValueError("Проверьте имя сервера и режим TLS.")
    config["mode"] = mode
    port = 465 if mode == "ssl" else 587
    config["port"] = int(input(f"Порт [{port}]: ").strip() or port)
    config["sender"] = input("Адрес отправителя: ").strip()
    addr = Address(addr_spec=config["sender"])
    if not addr.domain or not addr.username or addr.addr_spec != config["sender"]:
        raise ValueError("Укажите один почтовый адрес отправителя.")
    config["user"] = input("Логин SMTP (пусто для корпоративного реле без логина): ").strip()
    config["password"] = getpass.getpass("Пароль приложения SMTP: ") if config["user"] else ""
    smtp = connect(config)
    smtp.quit()
    folder = Path("/etc/jezsolar-reports")
    folder.mkdir(exist_ok=True, mode=0o711)
    folder.chmod(0o711)
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as f:
        json.dump(config, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, folder / "smtp.json")
    print("SMTP OK · соединение проверено, настройки сохранены.")
