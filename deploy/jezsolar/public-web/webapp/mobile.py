"""Public installation assets for the operator PWA. Station data uses the usual authenticated views."""
from pathlib import Path

from django.http import FileResponse
from django.urls import path
from django.views.decorators.http import require_GET

ASSET_DIR = Path(__file__).parent / "mobile_assets"
HEAD = (
    '<link rel="manifest" href="/manifest.webmanifest">'
    '<link rel="apple-touch-icon" sizes="180x180" href="/app-icon-180.png?v=tgs">'
    '<meta name="theme-color" content="#385f9a">'
    '<meta name="apple-mobile-web-app-title" content="JezSolar">'
    '<link rel="stylesheet" href="/mobile/app.css">'
    '<script src="/mobile/app.js" defer></script>'
).encode("ascii")

MANIFEST = {
    "id": "/", "start_url": "/", "scope": "/", "display": "standalone", "lang": "ru",
    "name": "JezSolar · SCADA", "short_name": "JezSolar",
    "background_color": "#f4f7fb", "theme_color": "#385f9a",
    "icons": [
        *({"src": f"/app-icon-{n}.png?v=tgs", "type": "image/png", "sizes": f"{n}x{n}", "purpose": "any"}
          for n in (192, 512)),
        {"src": "/mobile/maskable.png", "type": "image/png", "sizes": "512x512", "purpose": "maskable"},
    ],
}

FILES = {
    "sw.js": ("sw.js", "text/javascript"),
    "mobile/app.js": ("app.js", "text/javascript"),
    "mobile/app.css": ("app.css", "text/css"),
    "mobile/maskable.png": ("maskable.png", "image/png"),
}
PUBLIC_PATHS = {"/" + route for route in FILES}


@require_GET
def asset(request, filename, mime):
    response = FileResponse((ASSET_DIR / filename).open("rb"), content_type=mime)
    response["Cache-Control"] = "no-cache"
    return response


urlpatterns = [path(route, asset, {"filename": filename, "mime": mime})
               for route, (filename, mime) in FILES.items()]
