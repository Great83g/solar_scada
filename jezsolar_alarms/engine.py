from datetime import timedelta, timezone
from django.db import connection, transaction
from dashboard.live import UNITS
from .huawei import active_bits
from .models import Incident, Monitor, Notice

STATION = timezone(timedelta(hours=5))
TEN = timedelta(minutes=10)
PRIMARY = "major"


def local(stamp):
    return stamp.astimezone(STATION).strftime("%d.%m.%Y %H:%M:%S")


def ready_slot(now):
    # The deployed collector may take up to 180 seconds to commit all six replies.
    t = now - timedelta(minutes=3)
    return t.replace(minute=t.minute // 10 * 10, second=0, microsecond=0)


def readings(slot):
    with connection.cursor() as cur:
        cur.execute("""SELECT slot_start, unit_id, active_power_kw, observed_at
                       FROM telemetry_jezsolar_pilot WHERE slot_start BETWEEN %s AND %s
                       AND observed_at >= slot_start AND observed_at < slot_start + interval '10 minutes'""",
                    [slot - TEN, slot])
        rows = cur.fetchall()
    previous, latest = {}, {}
    for start, unit, power, observed in rows:
        if unit in UNITS and power is not None:
            (latest if start == slot else previous)[unit] = power
    return previous, latest


class Events:
    def __init__(self, now, notify):
        self.now = now
        self.notify = notify
        self.opened = {i.key: i for i in Incident.objects.filter(closed=None)}

    def notice(self, event, recovery):
        if not self.notify or event.level != PRIMARY:
            return
        if recovery and not Notice.objects.filter(incident=event, recovery=False).exists():
            return
        text = "Событие закрыто" if recovery else "Требует внимания"
        msg = f"JezSolar · {text}\n{event.device} · {event.title}\n{local(self.now)} UTC+5"
        if not recovery:
            msg += "\nНачало: " + local(event.opened) + " UTC+5\n" + event.details
        Notice.objects.get_or_create(incident=event, recovery=recovery,
                                     defaults={"message": msg, "next_try": self.now})

    def report(self, key, unit, title, details, level=PRIMARY, since=None):
        if key in self.opened:
            return
        event = Incident.objects.create(key=key, device=UNITS.get(unit, "Станция"), unit=unit, level=level,
                                        title=title, details=details, opened=since or self.now)
        self.opened[key] = event
        self.notice(event, False)

    def clear(self, key):
        event = self.opened.pop(key, None)
        if event:
            event.closed = self.now
            event.save(update_fields=["closed"])
            self.notice(event, True)


def last_seen(unit, through):
    with connection.cursor() as cur:
        cur.execute("""SELECT observed_at FROM telemetry_jezsolar_pilot
                       WHERE unit_id=%s AND slot_start <= %s ORDER BY slot_start DESC LIMIT 1""",
                    [unit, through])
        row = cur.fetchone()
    return local(row[0]) if row else "нет в архиве"


def low(peers, unit):
    return unit in peers and peers[unit] <= 1 and sum(
        other != unit and kw >= 10 for other, kw in peers.items()) >= 3


def power_check(events, slot, prev, latest):
    if not latest:
        if not prev:
            events.report("station:data", None, "Нет телеметрии по всем инверторам",
                          "За два опроса нет показаний. Проверьте сбор SCADA и связь со SmartLogger.",
                          since=slot-TEN)
        return
    events.clear("station:data")
    for unit in UNITS:
        comm, zero = f"data:{unit}", f"zero:{unit}"
        if unit not in latest:
            if prev and unit not in prev:
                events.report(comm, unit, "Нет свежих показаний",
                              f"Соседние инверторы отвечают. Последнее показание: {last_seen(unit, slot)}.",
                              since=slot-TEN)
            continue
        events.clear(comm)
        if latest[unit] >= 2:
            events.clear(zero)
        elif low(prev, unit) and low(latest, unit):
            peers = ", ".join(f"{name} {latest[uid]:.1f}" for uid, name in UNITS.items()
                              if uid != unit and uid in latest)
            events.report(zero, unit, "Нет выработки при работающих соседях",
                          f"Два замера подряд. Мощность {latest[unit]:.1f} кВт. Соседи, кВт: {peers}.",
                          since=slot-TEN)


@transaction.atomic
def evaluate(now, native, telegram=False):
    monitor, _ = Monitor.objects.select_for_update().get_or_create(pk=1)
    if monitor.checked and now <= monitor.checked:
        return
    events = Events(now, telegram)
    slot = ready_slot(now)
    if not monitor.slot or slot > monitor.slot:
        power_check(events, slot, *readings(slot))
        monitor.slot = slot
    # A skipped hardware poll leaves previous coverage and active alarms intact.
    if native is not None:
        for unit, (words, reason) in native.items():
            monitor.native[str(unit)] = {"at": now.isoformat(), "error": reason}
            if words is None:
                continue
            prefix = f"hw:{unit}:"
            active = set()
            for bit, level, title in active_bits(words):
                key = prefix + bit
                active.add(key)
                events.report(key, unit, title, f"Сообщение инвертора · регистр и бит {bit}.", level)
            for key in list(events.opened):
                if key.startswith(prefix) and key not in active:
                    events.clear(key)
    if telegram and not monitor.telegram:
        # On first connection, tell the duty operator about incidents still open after this poll.
        for event in events.opened.values():
            events.notice(event, False)
    monitor.checked = now
    monitor.telegram = telegram
    monitor.save(update_fields=["slot", "checked", "native", "telegram"])
