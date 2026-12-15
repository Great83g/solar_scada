"""Optional conditional snapshots. Also installed beside the forced InTech command.

Never pass a patch/delta to save_rows: missing hours in a complete span mean
withdrawal. The only short response here refers to an entire cached snapshot.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

PLANS = frozenset(("final", "plan-recent", "plan-full"))
MODES = PLANS | {"issued", "irradiance-archive"}
UNCHANGED = b"JEZSOLAR-UNCHANGED-V1"


def fingerprint(mode, payload):
    if mode not in MODES or not isinstance(payload, dict):
        raise ValueError("Неверный вид снимка InTech")
    data = payload
    if mode in PLANS:
        # The export clock is not a business change. Keep the interval, scope,
        # excluded dates, numbers and order of all rows in the fingerprint.
        data = {k: v for k, v in payload.items() if k != "exported_at"}
    encoded = json.dumps([mode, data], sort_keys=True, separators=(",", ":"),
                         allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def parse_request(command):
    match = re.fullmatch(r"if-changed (-|[a-f0-9]{64}) ([a-z-]+)", command)
    if not match:
        raise ValueError("Неверная команда проверки снимка InTech")
    previous, action = match.groups()
    mode = action.removeprefix("refresh-")
    if mode not in MODES or (action != mode and mode not in PLANS):
        raise ValueError("Неверный вид снимка InTech")
    return previous, action


def _write(path, body):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".snapshot-", delete=False) as f:
            temporary = Path(f.name)
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _cached(state, mode, published):
    local = state / ("snapshot-" + mode + ".json")
    candidate = local
    if not local.exists() and published is not None and mode in PLANS:
        candidate = published / (mode + ".json")
    try:
        if candidate.is_symlink():
            raise ValueError("Некорректный путь к снимку InTech")
        body = candidate.read_bytes()
    except FileNotFoundError:
        return local, None, "-"
    # Fail on corrupt files instead of silently downloading an archive.
    return local, body, fingerprint(mode, json.loads(body))


@contextmanager
def fetch_snapshot(command, state, mode, *, enabled, linked=False, published=None):
    """Caller holds the normal per-job lock; persist only after validation/save."""
    if mode not in MODES or (linked and mode not in PLANS):
        raise ValueError("Неверный запрос к InTech")
    action = ("refresh-" if linked else "") + mode
    if enabled:
        local, cached, previous = _cached(state, mode, published)
        action = f"if-changed {previous} {action}"
    request = list(command)
    request[-1] = action
    result = subprocess.run(request, stdout=subprocess.PIPE, check=True,
                            timeout=900 if mode in PLANS else 150)
    body = result.stdout
    reused = enabled and body.strip() == UNCHANGED
    transferred = len(body)
    if reused:
        if cached is None:
            raise ValueError("У сервера нет доступной локальной копии снимка")
        body = cached
    elif linked:
        digest = body.strip()
        if not re.fullmatch(rb"[0-9a-f]{64}", digest):
            raise ValueError("Нет контрольной суммы выгрузки InTech")
        request = list(request)
        request[request.index("-i") + 1] = str(state / "delivery_key")
        request[-1] = "get " + mode
        body = subprocess.run(request, stdout=subprocess.PIPE, check=True, timeout=900).stdout
        transferred += len(body)
        if hashlib.sha256(body).hexdigest().encode() != digest:
            raise ValueError("Контрольная сумма выгрузки InTech изменилась при доставке")
    if enabled and not reused:
        fingerprint(mode, json.loads(body))
    yield body, reused, transferred
    if enabled and (not reused or not local.exists()):
        _write(local, body)
