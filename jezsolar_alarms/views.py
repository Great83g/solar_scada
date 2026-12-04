from datetime import datetime, timedelta
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST
from dashboard.live import UNITS
from .models import Incident, Monitor, Notice


def can_ack(user):
    return user.is_superuser or user.has_perm("jezsolar_alarms.acknowledge_incident")


def summary():
    now = timezone.now()
    state = Monitor.objects.filter(pk=1).first()
    active = list(Incident.objects.filter(closed=None).order_by("opened", "id"))
    stale = not state or not state.checked or now - state.checked > timedelta(minutes=4)
    unavailable = []
    for uid, name in UNITS.items():
        entry = state.native.get(str(uid)) if state else None
        if not entry:
            unavailable.append((name, "ещё не проверен"))
        elif entry["error"]:
            unavailable.append((name, entry["error"]))
        elif now - datetime.fromisoformat(entry["at"]) > timedelta(minutes=4):
            unavailable.append((name, "нет свежего опроса"))
    return {"state": state, "active": active, "major": any(e.level == "major" for e in active),
            "stale": stale, "unavailable": unavailable, "covered": len(UNITS)-len(unavailable)}


@login_required(login_url="admin:login")
@never_cache
@require_GET
def banner(request):
    return render(request, "jezsolar_alarms/summary.html", summary())


@login_required(login_url="admin:login")
@never_cache
@require_GET
def journal(request):
    data = summary()
    history = Incident.objects.exclude(closed=None).order_by("-closed", "-id")
    data.update(history=Paginator(history, 30).get_page(request.GET.get("page")),
                can_ack=can_ack(request.user), pending=Notice.objects.filter(sent=None).count())
    return render(request, "jezsolar_alarms/journal.html", data)


@login_required(login_url="admin:login")
@require_POST
@csrf_protect
def acknowledge(request, pk):
    if not can_ack(request.user):
        return HttpResponseForbidden("Нужно право «Принять аварию JezSolar».")
    item = get_object_or_404(Incident, pk=pk)
    Incident.objects.filter(pk=item.pk, closed=None, acknowledged=None).update(
        acknowledged=timezone.now(), operator=request.user.get_username())
    return redirect("dashboard:alarm_journal")
