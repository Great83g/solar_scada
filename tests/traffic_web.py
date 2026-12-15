"""Render the meter from an offline SQLite series, including mobile and anonymous access."""
import json
import os
from pathlib import Path
from shutil import which
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import django
from django.conf import settings
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import include, path, resolve, reverse
from playwright.sync_api import sync_playwright

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / 'deploy/jezsolar/traffic'))
sys.path.insert(0, str(base))
import tick

settings.configure(
    SECRET_KEY='test', ROOT_URLCONF=__name__, ALLOWED_HOSTS=['testserver'],
    INSTALLED_APPS=['django.contrib.auth', 'django.contrib.contenttypes', 'dashboard', 'operator_plan',
                    'jezsolar_alarms', 'jezsolar_camera', 'jezsolar_askue'],
    TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'APP_DIRS': True,
                'OPTIONS': {'context_processors': ['django.template.context_processors.request']}}],
)
django.setup()
from dashboard import traffic
urlpatterns = [
    path('', include('dashboard.urls')),
    path('admin/', include(([path('login/', lambda r: HttpResponse(), name='login')], 'admin'))),
]


def check(folder):
    now = int(traffic.datetime(2026, 12, 15, 11, 28, tzinfo=traffic.TZ).timestamp())
    assert reverse('dashboard:traffic') == '/traffic/'
    req = RequestFactory().get('/traffic/')
    req.resolver_match = resolve(req.path)
    assert req.resolver_match.func is traffic.overview
    req.user = SimpleNamespace(is_authenticated=False)
    assert traffic.overview(req).status_code == 302
    req.user = SimpleNamespace(is_authenticated=True)
    with patch.object(traffic, 'SUMMARY', folder/'summary.json'), patch.object(traffic.time, 'time', return_value=now):
        assert 'Замеров пока нет' in traffic.overview(req).content.decode()
        for offset, rx, tx in [(60, 11, 35), (0, 11+60_000_000, 35+12_000_000)]:
            with patch.object(tick.meter, '_route'), patch.object(tick.meter, 'sample', return_value=('fake', rx, tx)):
                data = tick.collect('test', folder, now=lambda: now-offset)
        assert os.stat(traffic.SUMMARY).st_mode & 0o777 == 0o640
        assert json.loads(traffic.SUMMARY.read_bytes()) == data
        ctx = traffic.context(data, now)
        assert ctx['today']['total'] == '72,00 МБ' and ctx['today']['tx'] == '12,00 МБ'
        assert not ctx['yesterday']['known'] and ctx['month_partial'] and ctx['budget']=='1,61 ГБ'
        assert ctx['hours'][11]['known'] and not ctx['hours'][12]['known']
        assert not ctx['stale'] and traffic.context(data, now+181)['stale']
        response = traffic.overview(req)
        assert 'no-store' in response['Cache-Control']
        data['days']['2026-12-14']=[51_000_000_000, 0]
        assert traffic.context(data, now)['over'] and traffic.context(data, now)['bar']==100
        traffic.SUMMARY.write_text('{')
        assert 'Замеров пока нет' in traffic.overview(req).content.decode()
    return response.content.decode()


def layout(html):
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=which('google-chrome'))
        page = browser.new_page()
        requests = []
        page.on('request', lambda req: requests.append(req.url))
        page.route('**/*', lambda route: route.abort())
        page.set_content(html)
        assert page.locator('a[href="/traffic/"]').count() == 1
        assert page.locator('.hour').count()==24 and page.locator('tbody tr').count()==31
        for width in (1440, 768, 360):
            page.set_viewport_size({'width':width, 'height':850})
            assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth'), width
            page.locator('.hour').nth(11).focus()
            assert page.locator('.hour').nth(11).locator('.tip').is_visible()
            assert page.locator('.hour').nth(11).locator('.tip').bounding_box()['x'] >= 0
        assert not [u for u in requests if u.startswith(('http:', 'https:'))]
        browser.close()
    print('PAGE OK, widths 1440/768/360, no network requests')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder:
        layout(check(Path(folder)))
