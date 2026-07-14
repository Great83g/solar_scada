from django.http import JsonResponse
from django.urls import path


def health(request):
    return JsonResponse(
        {
            "status": "ok",
            "service": "solar_scada",
        }
    )


urlpatterns = [
    path("health/", health, name="health"),
]
