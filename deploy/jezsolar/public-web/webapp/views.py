from pathlib import Path
from django.conf import settings
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import redirect_to_login
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import redirect, render
from django.utils.html import format_html
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from . import otp

ASSETS = {f"/app-icon-{n}.png" for n in (180,192,512)}
HEAD = b'<link rel="manifest" href="/manifest.webmanifest"><link rel="apple-touch-icon" href="/app-icon-180.png"><meta name="theme-color" content="#285641">'


class PublicGate:
    def __init__(self, get_response):
        self.next = get_response

    def __call__(self, request):
        request.get_host()
        if request.path_info not in {"/login/", "/manifest.webmanifest", *ASSETS}:
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path(), "/login/")
            current = otp.version(settings.OTP_FILE, request.user.pk)
            if current is None or request.session.get("public_device") != current:
                logout(request)
                return redirect_to_login(request.get_full_path(), "/login/")
        response = self.next(request)
        if not response.streaming and response.get("Content-Type", "").startswith("text/html"):
            body = response.content
            if b"</head>" in body:
                body = body.replace(b"</head>", HEAD+b"</head>",1)
                if request.user.is_authenticated and b"</nav>" in body:
                    form = format_html('<form action="/logout/" method="post"><input type="hidden" name="csrfmiddlewaretoken" value="{}"><button type="submit">Выйти</button></form>', get_token(request))
                    body=body.replace(b"</nav>", str(form).encode()+b"</nav>",1)
                response.content = body
                response["Content-Length"] = len(body)
        if request.path_info not in ASSETS and request.path_info != "/manifest.webmanifest":
            response["Cache-Control"] = "private, no-store"
        return response


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def signin(request):
    destination = request.POST.get("next") or request.GET.get("next") or "/"
    if not url_has_allowed_host_and_scheme(destination, {request.get_host()}, require_https=True):
        destination = "/"
    if request.method == "POST":
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            revision = otp.redeem(settings.OTP_FILE, user.pk, request.POST.get("otp",""))
            if revision:
                login(request,user)
                request.session["public_device"] = revision
                return redirect(destination)
    return render(request,"jezweb/login.html",{"next":destination,"error":request.method=="POST"})


@require_POST
@csrf_protect
def signout(request):
    logout(request)
    return redirect("/login/")


@require_GET
def manifest(request):
    return JsonResponse({"id":"/","start_url":"/","scope":"/","display":"standalone","lang":"ru",
                         "name":"JezSolar · SCADA","short_name":"JezSolar","background_color":"#f6f7f4",
                         "theme_color":"#285641","icons":[{"src":f"/app-icon-{n}.png","type":"image/png",
                         "sizes":f"{n}x{n}","purpose":"any"} for n in (192,512)]},
                        content_type="application/manifest+json")


@require_GET
def icon(request, size):
    if size not in (180,192,512):
        raise Http404
    return FileResponse((Path(__file__).parent/"icons"/f"{size}.png").open("rb"),content_type="image/png")
