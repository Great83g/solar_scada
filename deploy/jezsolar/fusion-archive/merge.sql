-- Local time in all input timestamps has an explicit +05:00 offset.
SET LOCAL lock_timeout = '20s';
SELECT pg_advisory_xact_lock(646879111);
SELECT pg_advisory_xact_lock(646879112);

CREATE TEMP TABLE f_devices (unit_id smallint PRIMARY KEY, label text UNIQUE, serial text UNIQUE) ON COMMIT DROP;
INSERT INTO f_devices VALUES
 (2,'COM1-12','ES2260136510'),(1,'COM1-13','ES2260135977'),(3,'COM1-14','ES2260136024'),
 (5,'COM2-12','ES2260136089'),(4,'COM2-13','ES2260136027'),(6,'COM2-14','ES2260136104');

CREATE TEMP TABLE f_fields ON COMMIT DROP AS
SELECT label, (ord-1)::int AS idx
FROM public.telemetry_jezsolar_archive_files f,
     LATERAL jsonb_array_elements_text(f.headers) WITH ORDINALITY AS e(label,ord)
WHERE dataset='all_inverters_5min.csv'
  AND label IN ('inverter_sn','logger_sn','Pac(kW)','Eac(kWh)','Eac Total(kWh)');
ALTER TABLE f_fields ADD PRIMARY KEY (label);
DO $guard$
BEGIN
 IF current_database()<>'solar_scada' OR (SELECT count(*) FROM f_fields)<>5 THEN
   RAISE EXCEPTION 'Ожидалась база solar_scada с архивом SmartLogger и пятью известными полями';
 END IF;
 IF EXISTS (SELECT FROM f_input i LEFT JOIN f_devices d ON (d.label,d.serial)=(i.device,i.sn)
            WHERE d.label IS NULL OR i.logger_sn<>'102266571836') THEN
   RAISE EXCEPTION 'Серийные номера пакета не совпали с оборудованием JezSolar';
 END IF;
 IF EXISTS (
    SELECT FROM f_devices d WHERE NOT EXISTS (
      SELECT FROM public.telemetry_jezsolar_archive_rows r
      WHERE r.dataset='all_inverters_5min.csv' AND r.device_key=d.label
        AND r.cells->>(SELECT idx FROM f_fields WHERE label='inverter_sn')=d.serial
        AND r.cells->>(SELECT idx FROM f_fields WHERE label='logger_sn')='102266571836'
    )
 ) THEN RAISE EXCEPTION 'В архиве станции не подтверждены все шесть инверторов'; END IF;
END $guard$;

CREATE TABLE IF NOT EXISTS public.jezsolar_fusion_5min (
 observed_at timestamptz NOT NULL, inverter_sn text NOT NULL, device_key text NOT NULL,
 logger_sn text NOT NULL, active_power_kw numeric NOT NULL, daily_energy_kwh numeric NOT NULL,
 total_energy_kwh numeric NOT NULL, PRIMARY KEY (observed_at,inverter_sn)
);
-- Distinct logger readings at one time may conflict with each other. Any such key is skipped.
CREATE TEMP TABLE f_match ON COMMIT DROP AS
SELECT i.stamp,i.sn,
       bool_and((r.cells->>(SELECT idx FROM f_fields WHERE label='inverter_sn')) IS NOT DISTINCT FROM i.sn
        AND (r.cells->>(SELECT idx FROM f_fields WHERE label='logger_sn')) IS NOT DISTINCT FROM i.logger_sn
        AND v.p IS NOT DISTINCT FROM i.p AND v.d IS NOT DISTINCT FROM i.d AND v.e IS NOT DISTINCT FROM i.e) AS agrees
FROM f_input i JOIN public.telemetry_jezsolar_archive_rows r
 ON r.dataset='all_inverters_5min.csv' AND r.device_key=i.device AND r.observed_at=i.stamp
CROSS JOIN LATERAL (SELECT
  r.cells->>(SELECT idx FROM f_fields WHERE label='Pac(kW)') AS p,
  r.cells->>(SELECT idx FROM f_fields WHERE label='Eac(kWh)') AS d,
  r.cells->>(SELECT idx FROM f_fields WHERE label='Eac Total(kWh)') AS e) s
CROSS JOIN LATERAL (SELECT
 CASE WHEN s.p ~ '^[+-]?[0-9]+([.][0-9]+)?$' THEN s.p::numeric END AS p,
 CASE WHEN s.d ~ '^[+-]?[0-9]+([.][0-9]+)?$' THEN s.d::numeric END AS d,
 CASE WHEN s.e ~ '^[+-]?[0-9]+([.][0-9]+)?$' THEN s.e::numeric END AS e) v
GROUP BY i.stamp,i.sn;
ALTER TABLE f_match ADD PRIMARY KEY(stamp,sn);
ANALYZE f_match;

CREATE TEMP TABLE f_conflicts ON COMMIT DROP AS
 SELECT stamp,sn,'SmartLogger'::text AS source FROM f_match WHERE NOT agrees
 UNION ALL
 SELECT i.stamp,i.sn,'FusionSolar' FROM f_input i JOIN public.jezsolar_fusion_5min f
 ON (f.observed_at,f.inverter_sn)=(i.stamp,i.sn)
 WHERE (f.device_key,f.logger_sn,f.active_power_kw,f.daily_energy_kwh,f.total_energy_kwh)
       IS DISTINCT FROM (i.device,i.logger_sn,i.p,i.d,i.e);
CREATE INDEX ON f_conflicts(stamp,sn);
ANALYZE f_conflicts;

CREATE TEMP TABLE f_good ON COMMIT DROP AS
 SELECT i.*,u.unit_id FROM f_input i JOIN f_devices u ON u.serial=i.sn
 WHERE NOT EXISTS(SELECT FROM f_conflicts c WHERE (c.stamp,c.sn)=(i.stamp,i.sn));
ALTER TABLE f_good ADD PRIMARY KEY (stamp,sn);
ANALYZE f_good;

CREATE TEMP TABLE f_result (metric text PRIMARY KEY,n bigint) ON COMMIT DROP;
WITH added AS (
 INSERT INTO public.jezsolar_fusion_5min
 (observed_at,inverter_sn,device_key,logger_sn,active_power_kw,daily_energy_kwh,total_energy_kwh)
 SELECT g.stamp,g.sn,g.device,g.logger_sn,g.p,g.d,g.e FROM f_good g
 WHERE NOT EXISTS (SELECT FROM f_match m WHERE (m.stamp,m.sn)=(g.stamp,g.sn))
 ON CONFLICT (observed_at,inverter_sn) DO NOTHING RETURNING 1
) INSERT INTO f_result SELECT 'Новых пятиминутных записей',count(*) FROM added;

-- Power is the arithmetic mean of two native samples. Both counters belong to the first sample.
-- The dashboard merges sources by interval. A complete native station row takes precedence.
CREATE TEMP TABLE f_pairs ON COMMIT DROP AS
 SELECT a.stamp,a.unit_id,(a.p+b.p)/2 AS p,a.d,a.e FROM f_good a JOIN f_good b
 ON b.sn=a.sn AND b.stamp=a.stamp+interval '5 minutes'
 WHERE extract(minute FROM a.stamp)::int % 10=0;
ANALYZE f_pairs;
WITH added AS (
 INSERT INTO public.jezsolar_recovered_slots
 (slot_start,unit_id,active_power_kw,daily_energy_kwh,total_energy_kwh)
 SELECT a.stamp,a.unit_id,a.p,a.d,a.e FROM f_pairs a
 WHERE NOT EXISTS (SELECT FROM public.jezsolar_history_samples h WHERE (h.slot_start,h.unit_id)=(a.stamp,a.unit_id))
 AND NOT EXISTS (SELECT FROM public.telemetry_jezsolar_archive_rows r WHERE r.dataset='station_10min.csv'
                 AND r.station_kw IS NOT NULL AND r.observed_at=a.stamp)
 ON CONFLICT (slot_start,unit_id) DO NOTHING RETURNING 1
) INSERT INTO f_result SELECT 'Новых десятиминутных интервалов инверторов для графика',count(*) FROM added;
INSERT INTO f_result SELECT 'Совпало пятиминуток с архивом SmartLogger',count(*) FROM f_match WHERE agrees;
INSERT INTO f_result SELECT 'Пятиминутных ключей с расхождениями (пропущены)',count(DISTINCT (stamp,sn)) FROM f_conflicts;
