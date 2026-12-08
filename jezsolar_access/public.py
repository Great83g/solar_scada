"""Public invitation flow on the existing rate-limited /login/ endpoint."""
from contextlib import closing
import re
from urllib.parse import quote, urlencode

from django.contrib.auth import authenticate, get_user_model, login
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare
from django.utils.deprecation import MiddlewareMixin
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from . import invitations


SESSION_KEY = "jezsolar_phone_setup"


def page(request, **context):
    response = render(request, "jezsolar_access/connect.html", context)
    response["Referrer-Policy"] = "no-referrer"
    return response


def lookup(ticket):
    parsed = re.fullmatch(r"([1-9][0-9]{0,17})\.([A-Za-z0-9_-]{43})", ticket)
    if not parsed:
        return None
    user = get_user_model()._default_manager.filter(pk=int(parsed[1]), is_active=True).first()
    if user:
        with closing(invitations.connect()) as db:
            if invitations.valid(db, user, parsed[2]):
                return user
    return None


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def connect_phone(request):
    resume = request.method == "GET" and request.GET.get("step") == "code"
    if request.method == "GET" and not resume:
        return page(request)
    completing = resume or request.POST.get("stage") == "code"
    proof = request.session.get(SESSION_KEY, {}) if completing else {}
    ticket = proof.get("ticket", "") if completing else request.POST.get("ticket", "")
    user = lookup(ticket)
    if user is None:
        return page(request, invalid=True)
    if not completing:
        verified = authenticate(request, username=user.get_username(), password=request.POST.get("password", ""))
        if not verified or verified.pk != user.pk:
            return page(request, ticket=ticket, error="Проверьте пароль JezSolar.")
        request.session.cycle_key()
        proof = {"ticket": ticket, "backend": verified.backend, "auth_hash": verified.get_session_auth_hash(),
                 "secret": invitations.new_secret()}
        request.session[SESSION_KEY] = proof
        return redirect("/login/?connect=1&step=code")
    elif not constant_time_compare(user.get_session_auth_hash(), proof["auth_hash"]):
        request.session.pop(SESSION_KEY, None)
        return page(request, invalid=True)
    elif not resume:
        from webapp import otp
        step = otp.match(proof["secret"], request.POST.get("code", "").strip())
        if step is not None:
            version = invitations.confirm(user, ticket.split(".", 1)[1], proof["secret"], step)
            request.session.pop(SESSION_KEY, None)
            if version is None:
                return page(request, invalid=True)
            login(request, user, backend=proof["backend"])
            request.session["public_device"] = version
            return redirect("/")
    secret = proof["secret"]
    account = quote(user.get_username(), safe="")
    uri = f"otpauth://totp/JezSolar:{account}?" + urlencode({"secret": secret, "issuer": "JezSolar",
                                                              "algorithm": "SHA1", "digits": 6, "period": 30})
    return page(request, username=user.get_username(), uri=uri, secret=secret,
                error="Введите текущий код из записи JezSolar." if completing and not resume else "")


class InvitationMiddleware(MiddlewareMixin):
    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.resolver_match.view_name == "public_login" and request.GET.get("connect") == "1":
            return connect_phone(request)
        return None
