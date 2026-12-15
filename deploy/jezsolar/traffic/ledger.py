"""Local ledger of the station server's IP bytes. No modem data or network I/O."""
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo


ZONE = ZoneInfo('Asia/Qyzylorda')
PLAN_BYTES = 50_000_000_000
STALE_SECONDS = 180
APP_ID = 0x4A535431  # JST1


def _local(at):
    if type(at) is not int or at < 0:
        raise ValueError('Некорректное время замера')
    return datetime.fromtimestamp(at, ZONE)


def _open(path, write=False):
    path = Path(path).absolute()
    if path.is_symlink():
        raise ValueError('Недопустимая ссылка на базу счётчика')
    if not write and not path.is_file():
        raise FileNotFoundError(path)
    uri = path.as_uri() + ('?mode=rwc' if write else '?mode=ro')
    return sqlite3.connect(uri, uri=True, isolation_level=None, timeout=3)


def _start(db, write=False):
    db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
    app, = db.execute('PRAGMA application_id').fetchone()
    if db.execute('PRAGMA journal_mode').fetchone()[0] != 'delete':
        raise ValueError('Неожиданный режим журнала счётчика')
    if write and app == 0 and not db.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone():
        db.execute(f'PRAGMA application_id={APP_ID}')
        # Raw kernel counters are unsigned 64-bit. SQLite INTEGER is signed.
        db.execute('''CREATE TABLE state (
            id INTEGER PRIMARY KEY CHECK(id=1), first INTEGER, last INTEGER,
            epoch TEXT, rx TEXT, tx TEXT)''')
        db.execute('''CREATE TABLE hourly (
            slot TEXT PRIMARY KEY, rx INTEGER CHECK(typeof(rx)='integer'),
            tx INTEGER CHECK(typeof(tx)='integer'))''')
        db.execute('CREATE TABLE gaps (start_day TEXT, end_day TEXT)')
        return None
    if app != APP_ID:
        raise ValueError('Неизвестный формат базы счётчика')
    row = db.execute('SELECT first,last,epoch,rx,tx FROM state WHERE id=1').fetchone()
    if row is None:
        raise ValueError('Отсутствует начальное показание счётчика')
    return row


def _parts(start, end, rx, tx):
    """Split [start,end) proportionally. Cumulative integer rounding conserves bytes."""
    cursor = start
    used_rx = used_tx = 0
    while cursor < end:
        local = _local(cursor)
        cursor = min(end, cursor + 3600 - local.minute * 60 - local.second)
        new_rx = rx * (cursor - start) // (end - start)
        new_tx = tx * (cursor - start) // (end - start)
        yield local.strftime('%Y-%m-%dT%H'), new_rx - used_rx, new_tx - used_tx
        used_rx, used_tx = new_rx, new_tx


def record(path, at, epoch, rx, tx):
    """Commit the checkpoint, gap and increments together, serialized across invocations."""
    _local(at)
    if not isinstance(epoch, str) or not epoch.strip():
        raise ValueError('Не указан идентификатор счётчика')
    if any(type(v) is not int or not 0 <= v < 2**64 for v in (rx, tx)):
        raise ValueError('Некорректные значения счётчика')
    with closing(_open(path, write=True)) as db, db:
        previous = _start(db, write=True)
        if previous is None:
            db.execute('INSERT INTO state VALUES (1,?,?,?,?,?)', (at, at, epoch, str(rx), str(tx)))
            return
        _, last, old_epoch, a, b = previous
        if at < last:
            raise ValueError('Время сервера раньше последнего замера')
        if at == last:
            return  # Next sample still sees any bytes accumulated in this second.
        dx, dy = rx - int(a), tx - int(b)
        reset = epoch != old_epoch or min(dx, dy) < 0
        if reset or at - last > STALE_SECONDS:
            db.execute('INSERT INTO gaps VALUES (?,?)',
                       (_local(last).date().isoformat(), _local(at - 1).date().isoformat()))
        # A reset gives no trustworthy delta. With intact counters a late sample
        # preserves the total but its distribution across hours is estimated.
        if not reset:
            db.executemany('''INSERT INTO hourly VALUES (?,?,?)
                ON CONFLICT(slot) DO UPDATE SET rx=rx+excluded.rx, tx=tx+excluded.tx''',
                           _parts(last, at, dx, dy))
        db.execute('UPDATE state SET last=?,epoch=?,rx=?,tx=? WHERE id=1',
                   (at, epoch, str(rx), str(tx)))


def report(path, at):
    """Consistent read-only snapshot. Missing dates and hours remain absent."""
    today = _local(at).date()
    left = today - timedelta(days=30)
    day = today.isoformat()
    days, hours, gap_days = {}, {}, set()
    with closing(_open(path)) as db, db:
        first, last, *_ = _start(db)
        gaps, = db.execute('SELECT count(*) FROM gaps').fetchone()
        for start, end in db.execute('SELECT start_day,end_day FROM gaps WHERE end_day>=? AND start_day<=?',
                                     (left.isoformat(), day)):
            for i in range(31):
                key = (left + timedelta(days=i)).isoformat()
                if start <= key <= end:
                    gap_days.add(key)
        for slot, rx, tx in db.execute('SELECT slot,rx,tx FROM hourly WHERE slot>=? AND slot<=? ORDER BY slot',
                                       (left.isoformat(), day + 'T23')):
            key = slot[:10]
            pair = days.setdefault(key, [0, 0])
            pair[0] += rx
            pair[1] += tx
            if key == day:
                hours[slot] = [rx, tx]
    return dict(first=first, last=last, gaps=gaps, gap_days=sorted(gap_days), days=days,
                hours=hours, stale=not 0 <= at - last <= STALE_SECONDS, plan_bytes=PLAN_BYTES)
