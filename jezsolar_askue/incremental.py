"""Directory metadata first. The local index is a hint, never a substitute for a receipt."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time

SHARE = Path('/mnt/jezsolaraskue')
STATE = Path('/var/lib/jezsolar-askue')
MAX_COUNT = 7
MAX_BYTES = 4 * 1024**2
ARCHIVE = re.compile(r'ASKUE_JezSolar(?:_\d{8})?_([0-9a-f]{16})\.xlsx', re.I)


class IndexErrorAskue(ValueError):
    pass


def load_index(path, folder):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    except (ValueError, RecursionError) as exc:
        raise IndexErrorAskue("Повреждён локальный индекс АСКУЭ") from exc
    if (not isinstance(data, dict) or data.get('version') != 1 or
            data.get('folder') != str(folder.absolute()) or not isinstance(data.get('files'), dict)):
        raise IndexErrorAskue("Не совпадает каталог или формат индекса АСКУЭ")
    for row in data['files'].values():
        if (not isinstance(row, list) or len(row) != 3 or
                not all(isinstance(v, int) for v in row[:2]) or
                not isinstance(row[2], str) or not re.fullmatch('[a-f0-9]{64}', row[2])):
            raise IndexErrorAskue("Ошибка записи локального индекса АСКУЭ")
    return data['files']


def save_index(path, folder, entries):
    data = dict(version=1, folder=str(folder.absolute()), files=entries)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, encoding='utf-8', delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, ensure_ascii=True)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _signature(info):
    return info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino


def _read(path, info, stats):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as src:
        start = os.fstat(src.fileno())
        if not stat.S_ISREG(start.st_mode) or _signature(start) != _signature(info):
            return None
        stats['read_files'] += 1
        body = src.read(info.st_size)
        stats['read_bytes'] += len(body)
        if (len(body) != info.st_size or _signature(os.fstat(src.fileno())) != _signature(info)
                or _signature(path.lstat()) != _signature(info)):
            return None
    return body


def _baseline(name, info, by_name):
    # Receipt has no historical size or mtime. Only an explicit seed accepts this assumption.
    matches = by_name.get(name, ())
    if len(matches) != 1:
        return None
    digest, received = matches[0]
    match = ARCHIVE.fullmatch(name)
    if match and not digest.startswith(match[1].lower()):
        return None
    if info.st_mtime_ns > int(received.timestamp() * 1_000_000_000):
        return None
    return digest


def collect(folder, state, receipts, receive, limit, *, preview=False, seed_existing=False,
            initial_load=False):
    """Caller holds the command's import.lock. No source writes, no database writes in preview/seed."""
    if sum((preview, seed_existing, initial_load)) > 1:
        raise IndexErrorAskue("Выберите один режим импорта")
    if folder == SHARE and not folder.is_mount():
        raise IndexErrorAskue("Папка АСКУЭ не смонтирована")
    if folder == SHARE and state is None:
        state = STATE
    index = state / 'files-v1.json' if state is not None else None
    entries = load_index(index, folder) if index else None
    by_name, known = {}, set()
    for name, digest, received in receipts:
        by_name.setdefault(name, []).append((digest, received))
        known.add(digest)
    if initial_load and (known or entries):
        raise IndexErrorAskue("Первичное заполнение возможно только на пустой базе АСКУЭ")
    if seed_existing and (index is None or entries is not None or not known):
        raise IndexErrorAskue("Нужны непустая база и отсутствие старого индекса")
    if index and entries is None and known and not (preview or seed_existing):
        raise IndexErrorAskue("Нет индекса. Выполните --preview и сверку перед --seed-existing")
    bootstrap = entries is None and (preview or seed_existing)
    entries = entries or {}
    stats = dict(files=0, cached=0, seed_hash=0, seed_name=0, candidates=0, candidate_bytes=0,
                 blocked=0, read_files=0, read_bytes=0, active=0, seen=0, duplicate=0,
                 conflict=0, rejected=0, pending=0, unreadable=0)
    jobs = []
    for path in sorted(folder.iterdir()):
        if path.name.startswith(('~$', '.')) or path.suffix.lower() != '.xlsx':
            continue
        stats['files'] += 1
        try:
            info = path.lstat()
        except OSError:
            stats['unreadable'] += 1
            continue
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            stats['unreadable'] += 1
            continue
        if time.time() - info.st_mtime < 30:
            stats['pending'] += 1
            continue
        stamp = [info.st_size, info.st_mtime_ns]
        saved = entries.get(path.name)
        if saved and saved[:2] == stamp and saved[2] in known:
            stats['cached'] += 1
            continue
        if bootstrap:
            digest = _baseline(path.name, info, by_name)
            if digest:
                entries[path.name] = [*stamp, digest]
                stats['seed_hash' if ARCHIVE.fullmatch(path.name) else 'seed_name'] += 1
                continue
        jobs.append((path, info))
        stats['candidate_bytes'] += info.st_size
    stats['candidates'] = len(jobs)
    if not initial_load and (len(jobs) > MAX_COUNT or stats['candidate_bytes'] > MAX_BYTES):
        stats['blocked'] = 1
    if preview:
        return stats
    if stats['blocked']:
        raise IndexErrorAskue(f"Защита от загрузки архива. Файлов {len(jobs)}, байт {stats['candidate_bytes']}. Ничего не прочитано.")
    if seed_existing:
        if not entries or stats['unreadable'] or stats['pending']:
            raise IndexErrorAskue("Нет совпадений, есть недоступные или ещё записываемые файлы. Индекс не создан.")
        save_index(index, folder, entries)
        return stats
    if index and not entries:
        save_index(index, folder, entries)
    for path, info in jobs:
        try:
            body = _read(path, info, stats)
        except OSError:
            stats['unreadable'] += 1
            continue
        if body is None:
            stats['pending'] += 1
            continue
        # receive() returns after its own atomic block. Leave a failed version uncached.
        status = receive(path.name, body)
        stats[status] += 1
        if index:
            entries[path.name] = [info.st_size, info.st_mtime_ns, hashlib.sha256(body).hexdigest()]
            save_index(index, folder, entries)
    return stats
