from pathlib import Path

from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.validators import validate_domain_name
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import invitations
from .qr import png_data


@never_cache
@require_POST
def issue_qr(request, pk):
    if not request.user.is_superuser:
        raise PermissionDenied
    employee = get_object_or_404(get_user_model(), pk=pk, is_active=True)
    host = getattr(settings, "JEZSOLAR_INVITE_HOST", None) or Path("/etc/jezsolar-web/station-name").read_text().strip()
    validate_domain_name(host)
    token, current = invitations.issue(employee, request.POST.get("replace"))
    context = {**admin.site.each_context(request), "employee": employee, "current": current,
               "title": "Подключить телефон", "minutes": invitations.TTL_MINUTES}
    if token:
        # The fragment stays on the employee's phone and out of proxy request logs.
        url = f"https://{host}/login/?connect=1#{employee.pk}.{token}"
        context.update(invite=url, qr=png_data(url))
    response = render(request, "jezsolar_access/invitation.html", context)
    response["Referrer-Policy"] = "same-origin"
    return response
