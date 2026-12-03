# Сбор показаний Ammonit Meteo-40 на JezSolar

В веб-интерфейсе метеостанции откройте **Communication → SCADA → Edit Modbus register map**. В таблице **Input Registers** заполните **Live** по [карте каналов](channels.csv). Адреса идут по порядку строк от 98 до 140 с шагом 2. У Global Irradiance адрес 100. Для первых 21 канала выберите float (IEEE754 32-bit), фактор 1, старший байт и старшее слово первыми. Switches занимает один регистр ushort. Сохраните форму. Галочки на странице Data → Live выбирают ряды графика.

Служба читает всю карту одним запросом FC04 с Academ-ai (192.168.40.67) на Meteo-40 (192.168.40.40, TCP 502, Unit ID 1). В рабочей копии соответствующей версии выполните:

```bash
sudo bash deploy/jezsolar/meteo/install.sh
```

Проверить последние показания и следующее время опроса можно в PuTTY:

```bash
sudo journalctl -u jezsolar-meteo.service -n 27 --no-pager
systemctl list-timers jezsolar-meteo.timer --no-pager
```

Таймер собирает текущие показания каждые 10 минут. В таблице PostgreSQL `telemetry_jezsolar_meteo` поле `slot_start` задаёт десятиминутку, `observed_at` — время чтения сервером. Каждая строка хранит адрес, исходное имя, единицу, значение и качество. Каналы RAW и Other Evaluation сохраняются по отдельности в том виде, как их отдала станция. Качество `reported` означает, что станция отдала конечное число. Для физических расчётов единицы и калибровку конкретного канала следует сверять с настройками датчика. `unmapped` означает пустой адрес, `unavailable` — отсутствующее показание. При отсутствии связи в журнале появляется ошибка и в истории остаётся пропуск. Повторный опрос внутри текущей десятиминутки может заполнить ранее отсутствующие значения.

Запрос для проверки последнего интервала в базе:

```sql
SELECT slot_start, observed_at, input_register, measurement, reported_value, unit, quality
FROM telemetry_jezsolar_meteo
WHERE slot_start = (SELECT max(slot_start) FROM telemetry_jezsolar_meteo)
ORDER BY input_register;
```
