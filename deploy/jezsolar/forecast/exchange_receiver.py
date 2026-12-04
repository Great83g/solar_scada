"""Forced SSH command on InTech for immutable files supplied by the station."""
import hashlib
import os
from pathlib import Path
import re
import sys
import tempfile


def receive(base, command, stream):
    fields = command.split(" ")
    if len(fields) != 5 or fields[0] != "put":
        raise ValueError("Ожидается команда передачи файла")
    _, topic, encoded, length, checksum = fields
    if topic not in {"fact", "photos", "test"} or not re.fullmatch("[0-9a-f]{64}", checksum):
        raise ValueError("Неверная папка или контрольная сумма")
    if not re.fullmatch(r"(?:[0-9a-f]{2}){1,255}", encoded) or not re.fullmatch(r"[0-9]{1,18}", length):
        raise ValueError("Неверное имя или размер файла")
    name = bytes.fromhex(encoded).decode("utf8")
    if name.startswith(".") or "/" in name or "\\" in name or not name.isprintable():
        raise ValueError("Требуется имя обычного файла")
    folder = base if topic == "test" else base / topic
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError("Каталог обмена недоступен")
    wanted = int(length)
    digest = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=folder, prefix=".receiving-") as temp:
        remaining = wanted
        while remaining:
            block = stream.read(min(remaining, 1024 * 1024))
            if not block:
                raise ValueError("Передача оборвалась")
            digest.update(block)
            temp.write(block)
            remaining -= len(block)
        if stream.read(1) or digest.hexdigest() != checksum:
            raise ValueError("Размер или контрольная сумма не совпали")
        temp.flush()
        os.fsync(temp.fileno())
        if topic != "test":
            dest = folder / name
            try:
                os.link(temp.name, dest)
            except FileExistsError:
                if not dest.is_file() or dest.is_symlink() or dest.stat().st_size != wanted:
                    raise ValueError("Имя файла уже занято")
                old = hashlib.sha256()
                with dest.open("rb") as stored:
                    for block in iter(lambda: stored.read(1024 * 1024), b""):
                        old.update(block)
                if old.hexdigest() != checksum:
                    raise ValueError("С таким именем уже доставлен другой файл")
            directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    return checksum


if __name__ == "__main__":
    try:
        base = Path.home() / "jezsolar-exchange"
        command = os.environ.get("SSH_ORIGINAL_COMMAND", "")
        if command == "get-check":
            with tempfile.TemporaryFile(dir=base / "plans") as sample:
                sample.write(os.urandom(128))
                sample.seek(0)
                sys.stdout.buffer.write(sample.read())
        elif command in {"get final", "get plan-full", "get plan-recent"}:
            import shutil
            filename = base / "plans" / (command.split()[1] + ".json")
            with os.fdopen(os.open(filename, os.O_RDONLY | os.O_NOFOLLOW), "rb") as src:
                shutil.copyfileobj(src, sys.stdout.buffer)
        else:
            print(receive(base, command, sys.stdin.buffer), flush=True)
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
