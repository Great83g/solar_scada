"""Select a recent scheduled exposure in station time, including across midnight."""
from datetime import timedelta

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


def main():
    import subprocess
    from datetime import datetime

    import django
    django.setup()
    from .models import CameraSchedule

    schedule = CameraSchedule.objects.get(pk=1)
    slot = due_slot(datetime.now(STATION), schedule.mode, schedule.hour, schedule.minute)
    if slot:
        subprocess.run(["/usr/bin/python3", "-B", "-m", "jezsolar_camera.capture",
                        "--slot", slot.isoformat()], check=True)


if __name__ == "__main__":
    main()
