#!/usr/bin/env python3
import json, urllib.request as u, urllib.parse, urllib.error, re, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from http.cookies import SimpleCookie
from decimal import Decimal
Q='http://127.0.0.1:7860/gradio_api/call/generate_answer'
lock=threading.Lock()
HTML='''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Solar AI Assistant</title><style>body{font:17px system-ui;background:#edf3f8;color:#18334a;margin:0}main{max-width:800px;margin:40px auto;background:white;padding:28px;border-radius:20px}button,input{font:inherit;padding:12px;border:1px solid #ccd8e4;border-radius:10px}button{background:#1769aa;color:white;cursor:pointer}input{width:65%}pre{white-space:pre-wrap;font:inherit;background:#f2f6fa;padding:20px;border-radius:12px}small{color:#52677a}</style><main><h1>Solar AI Assistant</h1><small>JezSolar · тестовый режим · Qwen</small><p>Спросите о выработке станции за любую дату.</p><button onclick="ask('Какая выработка вчера?')">Вчера</button> <button onclick="ask('Какая выработка сегодня?')">Сегодня</button> <button onclick="ask('Выработка за этот месяц')">Месяц</button><p><input id="q" placeholder="Ваш вопрос" maxlength="300"><button onclick="ask(q.value)">Отправить</button> <button onclick="mic()">🎙</button></p><pre id="out">Готов к запросу.</pre><button onclick="speak()">Озвучить</button><p><small>Микрофон и озвучивание используют возможности браузера; распознавание может выполняться внешним сервисом. Для доступа войдите в SCADA на 127.0.0.1.</small></p></main><script>const q=document.getElementById('q'),out=document.getElementById('out');let busy=false;async function ask(s){if(busy||!s.trim())return;busy=true;q.value=s;out.textContent='Получаю данные…';try{let r=await fetch('/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question:s})});let j=await r.json();out.textContent=j.answer}catch(e){out.textContent='Ошибка связи'}finally{busy=false}}function speak(){let a=new SpeechSynthesisUtterance(out.textContent.replace(/(\d+(?:[.,]\d+)?)\s*кВт[·⋅*]ч/gi,(_,n)=>'примерно '+Math.round(Number(n.replace(',','.')))+' киловатт-часов').replace(/кВт/gi,'киловатт'));a.lang='ru-RU';speechSynthesis.speak(a)}function mic(){let R=window.SpeechRecognition||window.webkitSpeechRecognition;if(!R){out.textContent='Распознавание речи не поддерживается браузером';return}let r=new R();r.lang='ru-RU';r.onresult=e=>ask(e.results[0][0].transcript);r.onerror=e=>out.textContent='Микрофон: '+e.error;r.start()}q.onkeydown=e=>{if(e.key==='Enter')ask(q.value)}</script>'''
class NoRedirect(u.HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs): return None
opener=u.build_opener(u.ProxyHandler({}),NoRedirect())
def get_data(cookie,params):
 req=u.Request('http://127.0.0.1:8003/data/?'+urllib.parse.urlencode(params),headers={'Cookie':cookie,'Accept':'application/json'})
 with opener.open(req,timeout=12) as r: return json.load(r)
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
def answer(cookie,question):
    today=datetime.now(ZoneInfo("Asia/Almaty")).date()
    current=get_data(cookie,{"date":today.isoformat(),"interval":"60"})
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
        d=get_data(cookie,{"from":first.isoformat(),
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
            params=urllib.parse.urlencode({
                "date":day.isoformat(),
                "source":source,"summary":"1"})
            req=u.Request("http://127.0.0.1:8003/forecast/?"+params,
                headers={"Cookie":cookie,"Accept":"application/json"})
            with opener.open(req,timeout=12) as r:
                d=json.load(r)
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

class Handler(BaseHTTPRequestHandler):
 def send(self,status,body,typ='application/json'):
  b=body.encode(); self.send_response(status);self.send_header('Content-Type',typ+'; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
 def result(self,status,msg): self.send(status,json.dumps({'answer':msg},ensure_ascii=False))
 def valid(self): return self.headers.get('Host') in ('127.0.0.1:18004','127.0.0.1:8004','localhost:8004','localhost:18004')
 def do_GET(self):
  if not self.valid() or urllib.parse.urlsplit(self.path).path!='/': self.send(404,'{}');return
  self.send(200,HTML,'text/html')
 def do_POST(self):
  if not self.valid() or self.path!='/ask' or self.headers.get('Origin')!='http://'+self.headers.get('Host',''): self.result(403,'Запрос запрещён');return
  try:
   n=int(self.headers.get('Content-Length','0')); assert 0<n<=4096
   question=json.loads(self.rfile.read(n))['question']; assert isinstance(question,str) and 0<len(question)<=300
   c=SimpleCookie();c.load(self.headers.get('Cookie','')); session=c.get('jezsolar_scada_session'); assert session
  except Exception: self.result(400,'Войдите в SCADA или проверьте запрос.');return
  if not lock.acquire(False): self.result(429,'Помощник занят. Повторите позже.');return
  try: self.result(200,answer('jezsolar_scada_session='+session.coded_value,question))
  except urllib.error.HTTPError as e: self.result(503,'Войдите в SCADA на 127.0.0.1 или проверьте доступность API.')
  except Exception: self.result(503,'Не удалось получить ответ. Проверьте Qwen и SCADA.')
  finally: lock.release()
if __name__=='__main__': ThreadingHTTPServer(('127.0.0.1',8004),Handler).serve_forever()
