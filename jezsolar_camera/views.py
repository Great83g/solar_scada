from datetime import datetime, timedelta
import json
from uuid import uuid4

from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe

from . import manual_client
from .storage import MANUAL_KEY, ROOT, STATION, frame_dir, latest


def new_key():
    return f"{datetime.now(STATION):%Y-%m-%d}-manual-{uuid4().hex}"


def describe(record):
    now = datetime.now(STATION)
    captured = datetime.fromisoformat(record["captured_at"]).astimezone(STATION)
    expected_day = now.date() if now.hour >= 6 else now.date() - timedelta(days=1)
    if record["kind"] == "manual":
        title = "Ручной снимок"
    elif record["kind"] == "test":
        title = "Проверочный снимок"
    elif captured.date() < expected_day:
        title = "Последний утренний снимок"
    else:
        title = "Утренний снимок"
    def url(size):
        return reverse("dashboard:camera_image", args=(record["id"], size))
    return {"id": record["id"], "kind": record["kind"], "thumb": url("thumb"), "full": url("full"),
            "caption": f"{title} · {captured:%d.%m.%Y %H:%M:%S} UTC+5"}


@login_required(login_url="admin:login")
@never_cache
@require_safe
def current(request):
    routine = latest(ROOT)
    manual = latest(ROOT, manual=True)
    records = [r for r in (routine, manual) if r]
    records.sort(key=lambda r: (r["kind"] != "test", datetime.fromisoformat(r["captured_at"])), reverse=True)
    return JsonResponse({"photo": describe(records[0]) if records else None,
                         "other": describe(records[1]) if len(records) == 2 and records[1]["kind"] != "test" else None,
                         "next_key": new_key()})


@login_required(login_url="admin:login")
@never_cache
@require_POST
@csrf_protect
def manual(request):
    key = request.POST.get("key", "")
    if not MANUAL_KEY.fullmatch(key):
        return JsonResponse({"error": "Обновите страницу и попробуйте ещё раз."}, status=400)
    try:
        result = manual_client.ask(key)
    except OSError:
        result = "UNAVAILABLE"
    if result == "BUSY":
        return JsonResponse({"error": "Камера делает другой снимок. Повторите через несколько секунд."}, status=409)
    if result == "EXPIRED":
        return JsonResponse({"error": "Начались новые сутки. Нажмите кнопку ещё раз.", "next_key": new_key()}, status=409)
    if result != "OK":
        return JsonResponse({"error": "Не удалось подтвердить снимок. Попробуйте ещё раз."}, status=503)
    record = json.loads((frame_dir(ROOT, key) / "meta.json").read_bytes())
    return JsonResponse({"photo": describe(record), "next_key": new_key()})


@login_required(login_url="admin:login")
@require_safe
def image(request, key, size):
    try:
        filename = {"full": "scada.jpg", "thumb": "thumb.jpg"}[size]
        stream = (frame_dir(ROOT, key) / filename).open("rb")
    except (FileNotFoundError, KeyError, ValueError):
        raise Http404
    response = FileResponse(stream, content_type="image/jpeg")
    response["Cache-Control"] = "private, max-age=3600"
    return response
