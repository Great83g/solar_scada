"""Select a recent scheduled exposure in station time, including across midnight."""
import subprocess
from datetime import datetime, timedelta

from .storage import STATION


def due_slot(now, mode, hour, minute):
    now = now.astimezone(STATION)
    if mode not in ("daily", "hourly"):
        return None
    slot = now.replace(hour=hour if mode == "daily" else now.hour, minute=minute, second=0, microsecond=0)
    if slot > now:
        slot -= timedelta(days=1) if mode == "daily" else timedelta(hours=1)
    if now - slot < timedelta(minutes=5):
        return slot
    return None


def run_scheduled(now, schedule):
    slot = due_slot(now, schedule.mode, schedule.hour, schedule.minute)
    if slot is None:
        return
    args = ["/usr/bin/python3", "-B", "-m", "jezsolar_camera.capture", "--slot", slot.isoformat()]
    if schedule.mode == "hourly" and schedule.hourly_start != schedule.hourly_end:
        # Anchor the window to its most recent opening before the scheduled slot.
        opening = datetime.combine(slot.date(), schedule.hourly_start, STATION)
        if slot < opening:
            opening -= timedelta(days=1)
        end_day = opening.date()
        if schedule.hourly_end < schedule.hourly_start:
            end_day += timedelta(days=1)
        closing = datetime.combine(end_day, schedule.hourly_end, STATION)
        if now >= closing:
            return
        args.extend(["--until", closing.isoformat()])
    subprocess.run(args, check=True)


def main():
    import django
    django.setup()
    from .models import CameraSchedule

    schedule = CameraSchedule.objects.get(pk=1)
    run_scheduled(datetime.now(STATION), schedule)


if __name__ == "__main__":
    main()
