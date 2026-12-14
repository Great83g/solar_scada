# Solar SCADA — карта проекта

Дата: 14.12.2026
Сервер: Academ-ai
Портал: https://tgs-solar.kz

## Расположение компонентов

Основной Git:
/opt/solar_scada/app

Рабочая SCADA:
/opt/solar_scada/jezsolar/current

Публичный портал:
/opt/solar_scada/jezsolar-web/current

Релиз с AI:
/opt/solar_scada/jezsolar-web/ai-assistant-v1

AI Assistant:
/home/academ/solar_ai_preview.py

Qwen:
/home/academ/serve_qwen_gradio_pdf.py

## Порты

8003 — основная SCADA
8004 — тестовый AI Assistant
7860 — Qwen / Academ AI Lab
18443 — публичный портал TLS

## Службы

jezsolar-dashboard.service
jezsolar-public-web.service
solar-ai-assistant.service
qwen.service
jezsolar-recovery.service

## AI Assistant

Маршрут: /solar-ai/ask/
Авторизация: существующая сессия портала и CSRF.
Функции: план, факт, выработка, текущая мощность,
голосовой ввод и озвучивание.

## Откат публичного портала

Предыдущий релиз записан в:
/home/academ/jezsolar_web_before_ai.txt

## Известные проблемы

jezsolar-recovery.service:
ModuleNotFoundError: dashboard.forecast_plan

## Правила разработки

Не редактировать боевой релиз напрямую.
Новые функции готовить в отдельных релизах.
Все изменения фиксировать в Git.
Не добавлять пароли, ключи и базы данных.
Не изменять настройки SmartLogger.
