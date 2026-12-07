import argparse
import fcntl
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .storage import MANUAL_KEY, ROOT, STATION, frame_dir, latest

SNAPSHOT = os.environ.get("JEZSOLAR_CAMERA_SNAPSHOT_URL")
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
LIMIT = 24 * 1024 * 1024


def get_frame(credentials, url=SNAPSHOT):
    url = url or credentials.get("snapshot_url")
    if not url:
        raise ValueError("Configure the camera snapshot URL")
    user, password = credentials["user"], credentials["password"]
    if not user or ":" in user or not password or any(ord(c) < 32 for c in user + password):
        raise ValueError("Проверьте логин и пароль камеры")
    auth = (user + ":" + password).replace("\\", "\\\\").replace('"', '\\"')
    # Credentials go to curl on stdin, never in the command line or the journal.
    with tempfile.TemporaryFile() as photo:
        args = ["curl", "--disable", "--silent", "--show-error", "--digest", "--noproxy", "*",
                "--connect-timeout", "5", "--max-time", "25", "--max-filesize", str(LIMIT),
                "--config", "-", "--output", f"/proc/self/fd/{photo.fileno()}",
                "--write-out", "%{http_code}", url]
        result = subprocess.run(args, input=f'user = "{auth}"\n'.encode(),
                                stdout=subprocess.PIPE, pass_fds=(photo.fileno(),))
        if result.stdout in (b"401", b"403"):
            raise PermissionError("Камера отклонила вход или запретила получение JPEG")
        if result.returncode or result.stdout != b"200":
            raise RuntimeError(f"Камера: HTTP {result.stdout.decode(errors='replace')}, curl {result.returncode}")
        photo.seek(0)
        raw = photo.read(LIMIT + 1)
    if len(raw) > LIMIT or not raw.startswith(b"\xff\xd8"):
        raise ValueError("Камера вернула другой формат или слишком большой файл")
    return raw


def make_images(folder, raw, stamp, kind):
    with Image.open(io.BytesIO(raw)) as photo:
        if photo.format != "JPEG" or photo.width * photo.height > 40_000_000:
            raise ValueError("Некорректный размер или формат снимка")
        photo.load()
        width, height = photo.size
        size = max(12, min(58, width // 44))
        font = ImageFont.truetype(FONT, size)
        prefix = {"scheduled": "По расписанию", "manual": "Ручной", "morning": "Утренний", "test": "Проверочный"}[kind]
        label = f"JezSolar   {prefix}   {stamp:%d.%m.%Y  %H:%M:%S}   UTC+5"
        pad = max(4, size // 2)
        while size > 6 and font.getbbox(label)[2] + 2 * pad > width:
            size -= 1
            font = ImageFont.truetype(FONT, size)
        band = size * 2
        card = Image.new("RGB", (width, height + band), "#193d31")
        card.paste(photo, (0, 0))
        ImageDraw.Draw(card).text((pad, height + band // 2), label, font=font,
                                  fill="white", anchor="lm")
        card.save(folder / "scada.jpg", quality=92)
        card.thumbnail((800, 520), Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS)
        card.save(folder / "thumb.jpg", quality=85)
    (folder / "original.jpg").write_bytes(raw)
    return width, height


def publish(root, record):
    manual = record["kind"] == "manual"
    previous = latest(root, manual=manual)
    if previous and (previous["kind"] in ("morning", "scheduled") and record["kind"] == "test"
                     or previous["captured_at"] >= record["captured_at"]):
        return
    with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False, prefix=".latest-") as tmp:
        json.dump(record, tmp)
    os.replace(tmp.name, root / ("latest-manual.json" if manual else "latest.json"))


class ExpiredRequest(ValueError):
    pass


def capture(root, credentials, *, test=False, manual_key=None, slot=None, until=None, fetch=get_frame, now=None):
    if until is not None and (slot is None or until.tzinfo is None):
        raise ValueError("Время окончания требует запланированный снимок и часовой пояс")
    if slot is not None:
        if slot.tzinfo is None or slot.second or slot.microsecond or manual_key or test:
            raise ValueError("Неверный интервал съёмки")
        slot = slot.astimezone(STATION)
    if manual_key is not None and (test or not MANUAL_KEY.fullmatch(manual_key)):
        raise ValueError("Недопустимый запрос съёмки")
    kind = "manual" if manual_key else ("test" if test else "morning")
    if slot is not None:
        kind = "scheduled"
    now = now or (lambda: datetime.now(STATION))
    with (root / ".lock").open("a") as lock:
        flags = fcntl.LOCK_EX | (fcntl.LOCK_NB if manual_key else 0)
        fcntl.flock(lock, flags)
        start = now().astimezone(STATION)
        if until is not None and start >= until:
            return
        day = start.date().isoformat()
        if kind == "morning" and (start.hour != 6 or start.minute > 10):
            print("Вне утреннего окна 06:00–06:10 UTC+5")
            return
        key = manual_key or day + ("-test-" + start.strftime("%H%M%S%f") if test else "-morning")
        if slot is not None:
            if not 0 <= (start - slot).total_seconds() < 300:
                return
            key = slot.strftime("%Y-%m-%d-slot-%H%M")
            morning = frame_dir(root, slot.strftime("%Y-%m-%d-morning"))
            if (slot.hour, slot.minute) == (6, 0) and (morning / "meta.json").is_file():
                return json.loads((morning / "meta.json").read_bytes())
        target = frame_dir(root, key)
        if target.is_dir():
            record = json.loads((target / "meta.json").read_bytes())
            publish(root, record)
            return record
        if manual_key and manual_key[:10] != day:
            raise ExpiredRequest("Начались новые сутки")
        raw = fetch(credentials)
        stamp = now().astimezone(STATION)
        if until is not None and stamp >= until:
            return
        if kind == "morning" and (stamp.date() != start.date() or stamp.hour != 6 or stamp.minute > 10):
            raise RuntimeError("Время получения снимка за пределами утреннего окна")
        if slot is not None and not 0 <= (stamp - slot).total_seconds() < 300:
            raise ExpiredRequest("Срок съёмки по расписанию истёк")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".capture-") as tmp:
            staged = Path(tmp) / "frame"
            staged.mkdir()
            width, height = make_images(staged, raw, stamp, kind)
            record = dict(id=key, kind=kind, station="JezSolar", channel=101,
                          captured_at=stamp.isoformat(timespec="microseconds") if manual_key else stamp.isoformat(timespec="seconds"),
                          captured_utc=stamp.astimezone(timezone.utc).isoformat(timespec="seconds"),
                          scheduled_at=start.replace(hour=6, minute=0, second=0, microsecond=0).isoformat() if kind == "morning" else None,
                          original="original.jpg", width=width, height=height,
                          sha256=hashlib.sha256(raw).hexdigest())
            if slot is not None:
                record["scheduled_at"] = slot.isoformat()
            (staged / "meta.json").write_text(json.dumps(record, indent=2) + "\n")
            staged.rename(target)
        publish(root, record)
        print(f"{kind} {record['captured_at']} {target}", file=sys.stderr)
        return record


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--slot", type=datetime.fromisoformat)
    p.add_argument("--until", type=datetime.fromisoformat)
    p.add_argument("--test", action="store_true")
    p.add_argument("--credentials-stdin", action="store_true")
    args = p.parse_args()
    os.umask(0o077)
    if args.credentials_stdin:
        credentials = json.load(sys.stdin)
    else:
        credentials = json.loads((Path(os.environ["CREDENTIALS_DIRECTORY"]) / "camera.json").read_bytes())
    try:
        capture(ROOT, credentials, test=args.test, slot=args.slot, until=args.until)
    except PermissionError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(77)


if __name__ == "__main__":
    main()
