import json
import os
import re
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from django.utils import timezone
from .models import Monitor, Notice


class DeliveryError(Exception):
    def __init__(self, message, wait=0):
        super().__init__(message)
        self.wait = wait


def credentials():
    token = os.environ.get("JEZSOLAR_BOT_TOKEN", "")
    chat = os.environ.get("JEZSOLAR_CHAT_ID", "")
    if re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) and re.fullmatch(r"-?[0-9]+", chat):
        return token, chat
    return None


def api(token, method, params):
    request = Request(f"https://api.telegram.org/bot{token}/{method}",
                      json.dumps(params).encode(), {"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=5) as reply:
            doc = json.load(reply)
        if doc.get("ok"):
            return doc.get("result")
        raise DeliveryError("Telegram отклонил запрос")
    except HTTPError as exc:
        try:
            wait = int(json.loads(exc.read(8192)).get("parameters", {}).get("retry_after", 0))
        except (ValueError, TypeError):
            wait = 0
        raise DeliveryError(f"Telegram HTTP {exc.code}", wait) from None
    except (URLError, OSError, ValueError):
        raise DeliveryError("Нет ответа Telegram") from None


def deliver(config, max_messages=3):
    for _ in range(max_messages):
        now = timezone.now()
        row = Notice.objects.filter(sent=None).order_by("id").first()
        if row is None or row.next_try > now:
            return
        token, chat = config
        try:
            api(token, "sendMessage", {"chat_id": chat, "text": row.message})
        except DeliveryError as error:
            row.attempts += 1
            delay = max(error.wait, min(3600, 60 * 2 ** min(row.attempts-1, 6)))
            row.next_try = now + timedelta(seconds=delay)
            row.save(update_fields=["next_try", "attempts"])
            Monitor.objects.filter(pk=1).update(delivery_error=str(error))
            return
        row.sent = now
        row.save(update_fields=["sent"])
        Monitor.objects.filter(pk=1).update(delivery_error="")
