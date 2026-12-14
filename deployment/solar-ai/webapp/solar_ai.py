import copy, json, re, urllib.request as u, urllib.error, threading
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from decimal import Decimal
from django.http import JsonResponse, QueryDict
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache
from dashboard import live, forecast
Q='http://127.0.0.1:7860/gradio_api/call/generate_answer'
class NoRedirect(u.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None
opener=u.build_opener(u.ProxyHandler({}),NoRedirect())
lock=threading.Lock()
def read_view(request, view, params):
    r=copy.copy(request)
    r.method='GET'
    r.GET=QueryDict('',mutable=True)
    r.GET.update(params)
    response=view(r)
    if response.status_code != 200: raise ValueError('SCADA response')
    return json.loads(response.content)
def get_data(request,params): return read_view(request,live.data,params)
def model(prompt):
 req=u.Request(Q,data=json.dumps({'data':[prompt,None,'Text only',64,8000]}).encode(),headers={'Content-Type':'application/json'})
 with opener.open(req,timeout=15) as r: eid=json.load(r)['event_id']
 if not re.fullmatch('[a-f0-9]{32}',eid): raise ValueError('event')
 with opener.open(Q+'/'+eid,timeout=60) as r:
  event=''
  for line in r:
   s=line.decode().strip()
   if s.startswith('event:'): event=s[6:].strip()
   if s.startswith('data:') and event=='complete': return json.loads(s[5:])[0]
   if event=='error': break
 raise ValueError('model')
def answer(request,question):
    today=datetime.now(ZoneInfo("Asia/Almaty")).date()
    current=get_data(request,{"date":today.isoformat(),"interval":"60"})
    q=question.lower().replace("ё","е")

    if "мощност" in q and "сейчас" in q:
        if current.get("stale") or current.get("power") is None:
            return "Актуальная мощность недоступна."
        return f'Текущая мощность: {current["power"]} кВт.'

    prompt=f"""Сегодня {today.isoformat()}.
Определи даты запроса пользователя.
Верни только JSON с ключами start и end,
формат YYYY-MM-DD. Для одного дня даты одинаковые.
Если год не указан, используй текущий год.
Запрос: {question}"""

    if "вчера" in q and "сегодня" not in q:
        first=last=today-timedelta(days=1)
    elif "завтра" in q and "сегодня" not in q:
        first=last=today+timedelta(days=1)
    elif "сегодня" in q and "вчера" not in q:
        first=last=today
    elif "этот месяц" in q:
        first,last=today.replace(day=1),today
    else:
        months = {
            "января":1, "февраля":2, "марта":3,
            "апреля":4, "мая":5, "июня":6,
            "июля":7, "августа":8, "сентября":9,
            "октября":10, "ноября":11, "декабря":12
        }
        m = re.search(
            r"\b(\d{1,2})\s+(" + "|".join(months) +
            r")(?:\s+(\d{4}))?\b", q
        )
        if m and len(re.findall(r"\d+", q)) == (2 if m.group(3) else 1) and not any(w in q for w in ("сравни", "период", " по ")):
            try:
                dt = date(int(m.group(3) or today.year),
                          months[m.group(2)], int(m.group(1)))
            except ValueError:
                return "Некорректная дата."
            raw = json.dumps({
                "start":dt.isoformat(),
                "end":dt.isoformat()
            })
        else:
            raw = model(prompt)
        match = re.search(r"\{[^{}]*\}", raw)
        if not match:
            return "Уточните дату или период."
        try:
            obj=json.loads(match.group())
            first=date.fromisoformat(obj["start"])
            last=date.fromisoformat(obj["end"])
        except (ValueError,KeyError,TypeError):
            return "Не удалось определить дату."

    if first>last or (last-first).days>366:
        return "Укажите корректный период."

    want_plan=any(w in q for w in
        ("план","прогноз","отклонен","выполнен"))
    want_fact=not want_plan or any(w in q for w in
        ("факт","выработ","отклонен","выполнен"))

    source="plan"
    if "общий прогноз" in q:
        source="issued"
    elif "финальн" in q:
        source="final"

    lines=[f"JezSolar: {first:%d.%m.%Y} — {last:%d.%m.%Y}"]
    fact=plan=None
    complete=False

    if want_fact and first<=today:
        end=min(last,today)
        d=get_data(request,{"from":first.isoformat(),
            "to":end.isoformat(),"interval":"60"})
        if d.get("date_from")!=first.isoformat() or d.get("date_to")!=end.isoformat():
            return "SCADA вернула другой период."
        v=d.get("history_energy_kwh")
        if v is not None:
            fact=Decimal(str(v))
            lines.append(f"Факт: {fact:.2f} кВт·ч.")
        else:
            lines.append("Фактических данных нет.")
        h=d.get("energy_hours")
        e=d.get("energy_expected_hours")
        complete=h==e and e is not None and last<today
        lines.append(f"Подтверждено часов: {h} из {e}.")
    elif want_fact:
        lines.append("Факта за будущие даты пока нет.")

    if want_plan:
        if (last-first).days>30:
            return "Для прогноза выберите период до 31 дня."
        values=[]
        missing=0
        hours=0
        for i in range((last-first).days+1):
            day=first+timedelta(days=i)
            d=read_view(request, forecast.overview, {"date":day.isoformat(),"source":source,"summary":"1"})
            if d.get("day")!=day.isoformat():
                return "API прогноза вернул другую дату."
            if d.get("total_kwh") is None:
                missing+=1
            else:
                values.append(Decimal(str(d["total_kwh"])))
                hours+=int(d.get("hours",0))
        if values:
            plan=sum(values)
            lines.append(f"План ({source}): {plan:.2f} кВт·ч.")
            lines.append(f"Часов прогноза: {hours}.")
        if missing:
            lines.append(f"Нет прогноза за {missing} дн.")
        if fact is not None and plan is not None:
            if complete and not missing:
                delta=fact-plan
                lines.append(f"Отклонение: {delta:+.2f} кВт·ч.")
                if plan>0:
                    lines.append(f"Выполнение плана: {fact/plan*100:.2f}%.")
            else:
                lines.append("Итоговое сравнение пока невозможно: период неполный.")
    return " ".join(lines)

@never_cache
@require_POST
@csrf_protect
def ask(request):
    if not request.user.is_authenticated or not request.session.get('public_device'):
        return JsonResponse({'answer':'Войдите в портал.'},status=403)
    try:
        if len(request.body)>4096: raise ValueError()
        q=json.loads(request.body)['question']
        if not isinstance(q,str) or not 0<len(q.strip())<=300: raise ValueError()
    except (ValueError,KeyError,TypeError):
        return JsonResponse({'answer':'Некорректный вопрос.'},status=400)
    if not lock.acquire(False): return JsonResponse({'answer':'Помощник занят.'},status=429)
    try: return JsonResponse({'answer':answer(request,q)},json_dumps_params={'ensure_ascii':False})
    except Exception: return JsonResponse({'answer':'Не удалось получить данные SCADA или Qwen.'},status=503)
    finally: lock.release()
