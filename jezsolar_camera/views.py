from datetime import datetime
import json
from uuid import uuid4

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.http import FileResponse, Http404, JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe

from . import manual_client
from .models import ManualPhoto
from .storage import MANUAL_KEY, ROOT, STATION, frame_dir, latest


def new_key(user):
    key = f"{datetime.now(STATION):%Y-%m-%d}-manual-{uuid4().hex}"
    return signing.dumps([str(user.pk), key], salt="jezsolar.camera.manual")


def read_key(token, user):
    owner, key = signing.loads(token, salt="jezsolar.camera.manual", max_age=86400)
    if owner != str(user.pk) or not MANUAL_KEY.fullmatch(key):
        raise signing.BadSignature
    return key


def describe(record):
    captured = datetime.fromisoformat(record["captured_at"]).astimezone(STATION)
    if record["kind"] == "manual":
        title = "Мой снимок"
    elif record["kind"] == "test":
        title = "Проверочный снимок"
    elif record["kind"] == "scheduled":
        title = "Снимок по расписанию"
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
    manual = None
    key = (ManualPhoto.objects.filter(owner=request.user, captured_at__isnull=False)
           .order_by("-captured_at").values_list("key", flat=True).first())
    if key:
        try:
            manual = json.loads((frame_dir(ROOT, key) / "meta.json").read_bytes())
        except FileNotFoundError:
            pass
    records = [r for r in (routine, manual) if r]
    records.sort(key=lambda r: (r["kind"] != "test", datetime.fromisoformat(r["captured_at"])), reverse=True)
    return JsonResponse({"photo": describe(records[0]) if records else None,
                         "other": describe(records[1]) if len(records) == 2 and records[1]["kind"] != "test" else None,
                         "next_key": new_key(request.user)})


@login_required(login_url="admin:login")
@never_cache
@require_POST
@csrf_protect
def manual(request):
    try:
        key = read_key(request.POST.get("key", ""), request.user)
    except signing.BadSignature:
        return JsonResponse({"error": "Запрос снимка устарел. Нажмите ещё раз.",
                             "next_key": new_key(request.user)}, status=400)
    meta = frame_dir(ROOT, key) / "meta.json"
    if meta.is_file() and not ManualPhoto.objects.filter(pk=key, owner=request.user).exists():
        raise Http404
    photo, _ = ManualPhoto.objects.get_or_create(pk=key, defaults={"owner": request.user})
    if photo.owner_id != request.user.pk:
        raise Http404
    try:
        result = "OK" if meta.is_file() else manual_client.ask(key)
    except OSError:
        result = "UNAVAILABLE"
    if result == "BUSY":
        return JsonResponse({"error": "Камера делает другой снимок. Повторите через несколько секунд."}, status=409)
    if result == "EXPIRED":
        return JsonResponse({"error": "Начались новые сутки. Нажмите кнопку ещё раз.", "next_key": new_key(request.user)}, status=409)
    if result != "OK":
        return JsonResponse({"error": "Не удалось подтвердить снимок. Попробуйте ещё раз."}, status=503)
    record = json.loads(meta.read_bytes())
    if photo.captured_at is None:
        photo.captured_at = datetime.fromisoformat(record["captured_at"])
        photo.save(update_fields=["captured_at"])
    return JsonResponse({"photo": describe(record), "next_key": new_key(request.user)})


@login_required(login_url="admin:login")
@never_cache
@require_safe
def image(request, key, size):
    if MANUAL_KEY.fullmatch(key):
        if not ManualPhoto.objects.filter(pk=key, owner=request.user, captured_at__isnull=False).exists():
            raise Http404
    try:
        filename = {"full": "scada.jpg", "thumb": "thumb.jpg"}[size]
        stream = (frame_dir(ROOT, key) / filename).open("rb")
    except (FileNotFoundError, KeyError, ValueError):
        raise Http404
    return FileResponse(stream, content_type="image/jpeg")
