from django.shortcuts import render


def dashboard(request):
    context = {
        "station_name": "Демо СЭС",
        "station_status": "Работает",
        "power_mw": 1.16,
        "plan_mw": 1.20,
        "forecast_mw": 1.18,
        "plan_percent": 96.3,
        "energy_today_mwh": 5.46,
        "ghi": 932,
        "poa": 981,
        "air_temperature": 34.8,
        "wind_speed": 3.1,
        "inverters_online": 6,
        "inverters_total": 6,
        "logger_status": "На связи",
        "ess_status": "Ожидание",
        "ess_soc": 64,
        "ess_power_kw": 0,
    }

    return render(request, "dashboard/index.html", context)
