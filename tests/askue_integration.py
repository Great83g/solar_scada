"""Read only the private sample passed on the command line. Use a disposable local database."""
import csv
from datetime import datetime, timedelta
from decimal import Decimal
from io import StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import django
from django.conf import settings

pg = os.getenv("ASKUE_TEST_PORT")
db = dict(ENGINE='django.db.backends.sqlite3',NAME=':memory:')
if pg:
    import psycopg
    name = 'askue_test_'+uuid4().hex
    with psycopg.connect(host="127.0.0.1",port=int(pg),dbname="postgres",autocommit=True) as c:
        c.execute("CREATE DATABASE "+name)
    db = dict(ENGINE='django.db.backends.postgresql',HOST='127.0.0.1',PORT=int(pg),NAME=name)
settings.configure(SECRET_KEY="test", ALLOWED_HOSTS=['testserver'], USE_TZ=True, INSTALLED_APPS=["django.contrib.contenttypes","django.contrib.auth","operator_plan","jezsolar_askue"],
                   DEFAULT_AUTO_FIELD="django.db.models.BigAutoField", LANGUAGE_CODE="ru",
                   DATABASES={"default":db},ROOT_URLCONF=__name__,
                   TEMPLATES=[{"BACKEND":"django.template.backends.django.DjangoTemplates","APP_DIRS":True,
                               "DIRS":[Path(__file__).resolve().parents[1]/'dashboard/templates']}])
django.setup()
from django.core.management import call_command
from django.db import connection
from django.urls import include, path
from django.test import RequestFactory
from jezsolar_askue import ingest, reader, views
from jezsolar_askue.models import Receipt, MeterHour
from operator_plan.models import PlanHour

choices = ('home','forecast','meteo','alarm_journal','askue')
urlpatterns = [path('', include(([path(n+'/',views.overview,name=n) for n in choices],'dashboard'))),
               path('admin/',include(([path('login/',views.overview,name='login')],'admin')))]


def exercise(sample):
    call_command('migrate',verbosity=0)
    call_command('makemigrations','jezsolar_askue',check=True,dry_run=True,verbosity=0)
    body=sample.read_bytes()
    raw=reader.cells_of(body)
    day, data=reader.parse(body)
    assert len(data)==24 and data[0][0].hour==4 and data[-1][0].hour==3
    assert data[8][0].hour==12 and data[8][1]['8'][2]==raw['N10']
    for key, bad in [('A2','Шиели'),('A7','UTC+6'),('N10',''),('F9','0'),('F7','1'),('E10','1')]:
        try:
            reader.validate({**raw,key:bad})
        except reader.InvalidReport:
            pass
        else:
            raise AssertionError(key)
    with TemporaryDirectory() as tmp:
        folder=Path(tmp)
        for fname in ['t.xlsx','copy.xlsx','~$office.xlsx','ignored.xls']:
            f=folder/fname; f.write_bytes(body); os.utime(f,(1,1))
        (folder/'writing.xlsx').write_bytes(body[:500])
        stats=ingest.scan(folder)
        assert (stats['active'],stats['seen'],stats['pending'])==(1,1,1)
        assert ingest.scan(folder)['active']==0 and MeterHour.objects.count()==24
        assert ingest.receive('other.xlsx',b'broken')=='rejected'
        with patch.object(ingest,'parse',return_value=(day,data)):
            assert ingest.receive('resaved.xlsx',b'resaved')=='duplicate'
        ts=data[0][0]
        vals=json.loads(os.getenv('ASKUE_PREVIEW_LOGGER','[0,0,0,0,1,2,3,4,5,6,7,8,9,10,0,0,0,0,0,0]'))
        if pg:
            with connection.cursor() as cur:
                cur.execute("""CREATE TEMP TABLE telemetry_jezsolar_pilot
                                (slot_start timestamptz, unit_id int, observed_at timestamptz,total_energy_kwh numeric)""")
                for i in range(len(vals)+1 if os.getenv('ASKUE_PREVIEW_LOGGER') else 25):
                    hour=ts+timedelta(hours=i)
                    for j in range(1,7):
                        cur.execute('INSERT INTO telemetry_jezsolar_pilot VALUES(%s,%s,%s,%s)',
                                    (hour,j,hour,sum(map(lambda n:Decimal(str(n)), vals[:i])) if j==1 else 0))
        else:
            patch.object(views.live,'available_tables',return_value=(False,False)).start()
        plans=json.loads(os.getenv('ASKUE_PREVIEW_PLAN','{"9":90,"10":200}'))
        for h,p in plans.items():
            PlanHour.objects.create(source='plan',hour=ts.replace(hour=int(h)),power_kw=p,energy_kwh=p)
        def page(auth=True,**params):
            req=RequestFactory().get('/askue/',{'date':str(day),**params})
            req.user=SimpleNamespace(is_authenticated=auth)
            return views.overview(req)
        with patch.object(views.timezone,'now',return_value=ts+timedelta(hours=30)):
            report=page()
            assert report.status_code==200 and page(mode='bad').status_code==400
            assert page(False).status_code==302
            assert '20 из 24 ч' in page(mode='local').content.decode()
            rows=list(csv.reader(StringIO(page(download='csv').content.decode('utf-8-sig')),delimiter=';'))
            assert len(rows)==25 and rows[9][0][11:]=='12:00'
            assert sum(Decimal(r[3].replace(',','.')) for r in rows[1:])==Decimal(raw['E10'])
            if pg:
                assert Decimal(rows[9][7].replace(',','.'))==Decimal(str(vals[8]))
            if os.getenv('ASKUE_PREVIEW_PATH'):
                Path(os.environ['ASKUE_PREVIEW_PATH']).write_bytes(report.content)
            print('24 verified. Noon row:',rows[9][:10])
        nextday=day+timedelta(days=1)
        after=reader.validate({**raw,'C4':nextday.strftime('%d.%m.%Y')})
        with patch.object(ingest,'parse',return_value=after):
            assert ingest.receive('next.xlsx',b'next')=='active'
        assert '24 из 24 ч' in page(mode='local',date=str(nextday)).content.decode()
        change={**raw,'F10':'1','F8':str(int(raw['F8'])-1),'E8':str(int(raw['F8'])-1),'E10':str(int(raw['E10'])+1)}
        with patch.object(ingest,'parse',return_value=reader.validate(change)):
            assert ingest.receive('revised.xlsx',b'new')=='conflict'
        assert MeterHour.objects.filter(report__status='active',start=ts).get().exported==0
        ingest.approve(Receipt.objects.get(status='conflict').pk)
        assert MeterHour.objects.filter(report__status='active',start=ts).get().exported==1
        assert Receipt.objects.filter(status='replaced').count()==1
        print('PASS',connection.vendor,'source checks, duplicate, revised, adjacent dates, login, comparison, CSV')


if __name__ == '__main__':
    try:
        exercise(Path(sys.argv[1]))
    finally:
        connection.close()
        if pg:
            with psycopg.connect(host="127.0.0.1",port=int(pg),dbname="postgres",autocommit=True) as c:
                c.execute("DROP DATABASE "+name)
