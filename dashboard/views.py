from django.shortcuts import render


def dashboard(request):
    context = {
        "station_name": "Демо СЭС",
        "station_status": "Работает",
        "power_mw": 4.62,
        "plan_mw": 4.80,
        "forecast_mw": 4.71,
        "plan_percent": 96.3,
        "energy_today_mwh": 21.84,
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
