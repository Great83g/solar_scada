"""One request on the private local socket passed to this service by systemd."""
import json
import logging
import os
import sys
from pathlib import Path

from .capture import ExpiredRequest, capture
from .storage import MANUAL_KEY, ROOT


def respond(command, credentials, *, root=ROOT, take=capture):
    if command == "PING":
        return "READY"
    if not MANUAL_KEY.fullmatch(command):
        return "INVALID"
    try:
        take(root, credentials, manual_key=command)
    except BlockingIOError:
        return "BUSY"
    except ExpiredRequest:
        return "EXPIRED"
    except Exception:
        logging.exception("Не удалось получить ручной снимок")
        return "FAILED"
    return "OK"


if __name__ == "__main__":
    secret = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "camera.json"
    credentials = json.loads(secret.read_bytes())
    command = sys.stdin.buffer.readline(128).decode("ascii").strip()
    print(respond(command, credentials), flush=True)
