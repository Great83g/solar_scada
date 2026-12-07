"""Exercise the camera timer, Django admin and privacy with real JPEGs on temporary storage."""
import csv
import io
import sys
import tempfile
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from django.conf import settings
settings.configure(
    SECRET_KEY="test-only", USE_TZ=True, STATIC_URL="/static/", ALLOWED_HOSTS=["testserver"], ROOT_URLCONF=__name__,
    INSTALLED_APPS=["django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
                    "django.contrib.messages", "django.contrib.admin", "jezsolar_camera"],
    DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
    MIDDLEWARE=["django.contrib.sessions.middleware.SessionMiddleware", "django.contrib.auth.middleware.AuthenticationMiddleware",
                "django.contrib.messages.middleware.MessageMiddleware"],
    TEMPLATES=[{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True, "OPTIONS": {
        "context_processors": ["django.template.context_processors.request", "django.contrib.auth.context_processors.auth",
                               "django.contrib.messages.context_processors.messages"]}}],
)
import django
django.setup()
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client
from django.urls import include, path, reverse
from PIL import Image

from jezsolar_camera import views
from jezsolar_camera.capture import capture
from jezsolar_camera.models import CameraSchedule
from jezsolar_camera.schedule import due_slot, run_scheduled
from jezsolar_camera.storage import STATION

urlpatterns = [path("admin/", admin.site.urls), path("", include(([
    path("current/", views.current), path("manual/", views.manual),
    path("photo/<str:key>/<str:size>/", views.image, name="camera_image"),
], "dashboard")))]


def check_window():
    schedule = CameraSchedule.objects.get(pk=1)
    assert (schedule.mode, schedule.hour, schedule.minute, schedule.hourly_start, schedule.hourly_end) == (
        "daily", 6, 0, time(6), time(19))
    schedule.mode = "hourly"
    day = datetime(2026, 12, 7, tzinfo=STATION)

    def call_at(hour, minute):
        now = day.replace(hour=hour, minute=minute)
        with patch("jezsolar_camera.schedule.subprocess.run") as run:
            run_scheduled(now.astimezone(timezone.utc), schedule)
        return run.call_args.args[0] if run.called else []

    assert [hour for hour in range(24) if call_at(hour, 0)] == list(range(6, 19))
    assert call_at(6, 4)[-1] == day.replace(hour=19).isoformat()
    assert not call_at(6, 5)
    schedule.hourly_start, schedule.hourly_end = time(7, 15), time(18, 1)
    assert not call_at(7, 0) and call_at(18, 0) and not call_at(18, 1)
    schedule.hourly_start, schedule.hourly_end = time(22), time(6)
    assert call_at(23, 0)[-1] == (day + timedelta(days=1, hours=6)).isoformat()
    assert call_at(0, 0)[-1] == day.replace(hour=6).isoformat()
    assert not call_at(6, 0)
    schedule.hourly_end = schedule.hourly_start
    for hour in (0, 22):
        args = call_at(hour, 0)
        assert args and "--until" not in args
    schedule.hourly_start, schedule.hourly_end = time(6), time(19)
    schedule.mode, schedule.hour = "daily", 2
    assert call_at(2, 0) and not call_at(6, 0)
    schedule.mode = "off"
    assert not call_at(2, 0)


def check_form_layout(html):
    from shutil import which
    from urllib.parse import urlsplit
    from playwright.sync_api import sync_playwright

    assets = Path(admin.__file__).parent / "static" / "admin"
    def serve(route):
        path = urlsplit(route.request.url).path
        if path == "/camera-settings/":
            route.fulfill(body=html, content_type="text/html")
        elif path.startswith("/static/admin/") and (assets / path[14:]).is_file():
            route.fulfill(path=assets / path[14:])
        else:
            route.fulfill(status=404)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=which("google-chrome"))
        for width in (1920, 375):
            page = browser.new_page(viewport={"width": width, "height": 1000})
            page.route("http://scada.test/**", serve)
            page.goto("http://scada.test/camera-settings/")
            form = page.locator("#cameraschedule_form").bounding_box()
            archive = page.locator(".camera-dataset").bounding_box()
            button = page.locator(".camera-dataset input[type=submit]").bounding_box()
            assert archive["y"] >= form["y"] + form["height"] - 1
            assert 0 <= button["x"] and button["x"] + button["width"] <= width
            page.close()
        browser.close()


def check(root):
    raw = io.BytesIO()
    Image.new("RGB", (500, 240), "green").save(raw, "JPEG")
    jpeg = raw.getvalue()
    start = datetime(2026, 12, 7, 6, 0, tzinfo=STATION)

    def take(t, **kwargs):
        return capture(root, {}, now=lambda: t, fetch=lambda _: jpeg, **kwargs)

    assert due_slot(start, "daily", 6, 0) == start
    assert due_slot(start, "off", 6, 0) is None
    assert due_slot(start + timedelta(minutes=5), "hourly", 0, 0) is None
    midnight = start.replace(hour=0)
    assert due_slot(midnight, "hourly", 0, 59) == midnight - timedelta(minutes=1)
    old = take(start)
    assert take(start, slot=start) == old
    slot = start + timedelta(hours=1)
    routine = take(slot, slot=slot)
    assert take(slot + timedelta(minutes=1), slot=slot) == routine
    assert take(slot + timedelta(minutes=10), slot=slot) is None

    close = slot + timedelta(minutes=1)
    # The camera lock or the network may delay a scheduled exposure past closing.
    with patch("jezsolar_camera.capture.get_frame") as fetch:
        assert capture(root, {}, slot=slot, until=close, now=lambda: close, fetch=fetch) is None
        fetch.assert_not_called()
    late_slot = slot + timedelta(hours=1)
    close = late_slot + timedelta(minutes=1)
    stamps = iter([late_slot, close])
    assert capture(root, {}, slot=late_slot, until=close, now=stamps.__next__, fetch=lambda _: jpeg) is None
    assert not (root / "scheduled" / start.strftime("%Y/%m/%d") / late_slot.strftime("%H%M")).exists()

    first, second, staff = [get_user_model().objects.create_user(username=u, is_staff=u == "staff")
                            for u in ("first", "second", "staff")]
    a, b = Client(), Client()
    a.force_login(first)
    b.force_login(second)
    assert b.get("/current/").json()["photo"]["id"] == routine["id"]
    token = a.get("/current/").json()["next_key"]
    assert b.post("/manual/", {"key": token}).status_code == 400
    def worker(key):
        take(datetime.now(STATION), manual_key=key)
        return "OK"
    with patch.object(views.manual_client, "ask", side_effect=worker) as call:
        response = a.post("/manual/", {"key": token})
        assert response.status_code == 200
        own = response.json()["photo"]
        assert a.post("/manual/", {"key": token}).json()["photo"] == own and call.call_count == 1
        other = b.post("/manual/", {"key": b.get("/current/").json()["next_key"]}).json()["photo"]
    for client, mine, theirs in ((a, own, other), (b, other, own)):
        card = client.get("/current/").json()
        visible = {card[k]["id"] for k in ("photo", "other") if card[k]}
        assert mine["id"] in visible and theirs["id"] not in visible
    for size in ("full", "thumb"):
        assert b.get(own[size]).status_code == 404
        assert a.get(other[size]).status_code == 404
        img = a.get(own[size])
        assert img.status_code == 200 and "no-store" in img["Cache-Control"]
        img.close()
    legacy = take(datetime.now(STATION), manual_key=f"{datetime.now(STATION).date()}-manual-" + "1" * 32)
    assert b.get(f"/photo/{legacy['id']}/full/").status_code == 404
    anon = Client()
    assert anon.get(own["full"]).status_code == 302

    c = Client()
    c.force_login(staff)
    url = reverse("admin:jezsolar_camera_dataset")
    assert c.get(url, {"date": start.date()}).status_code == 403
    staff.is_superuser = True
    staff.save()
    edit = reverse("admin:jezsolar_camera_cameraschedule_change", args=[1])
    html = c.get(edit).content.decode()
    assert 'class="camera-dataset"' in html and "Скачать оригиналы" in html
    assert 'name="hourly_start"' in html and 'name="hourly_end"' in html
    if "--layout" in sys.argv:
        check_form_layout(html)
    fields = {"mode": "hourly", "hour": 6, "minute": 15, "hourly_start": "07:15", "hourly_end": "18:30", "_save": "1"}
    assert c.post(edit, fields).status_code == 302
    current = CameraSchedule.objects.get(pk=1)
    assert (current.minute, current.hourly_start, current.hourly_end) == (15, time(7, 15), time(18, 30))
    assert c.get(url, {"date": "bad"}).status_code == 400
    assert c.get(url, {"date": "2000-01-01"}).status_code == 404
    download = c.get(url, {"date": start.date()})
    with ZipFile(io.BytesIO(b"".join(download.streaming_content))) as archive:
        records = list(csv.DictReader(io.StringIO(archive.read("frames.csv").decode("utf-8-sig"))))
        assert {r["image"] for r in records} == {old["id"] + ".jpg", routine["id"] + ".jpg"}
        assert all(archive.read(r["image"]) == jpeg for r in records)
    download.close()


if __name__ == "__main__":
    call_command("migrate", verbosity=0)
    call_command("makemigrations", "jezsolar_camera", dry_run=True, check=True, verbosity=0)
    check_window()
    with tempfile.TemporaryDirectory() as tmp, patch("jezsolar_camera.views.ROOT", Path(tmp)), patch("jezsolar_camera.dataset.ROOT", Path(tmp)):
        check(Path(tmp))
    print("Camera settings, hourly slots, two private users and training ZIP: OK")
