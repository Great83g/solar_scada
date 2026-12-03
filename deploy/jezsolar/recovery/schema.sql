CREATE TABLE IF NOT EXISTS jezsolar_recovered_slots (
    slot_start timestamptz NOT NULL,
    unit_id smallint NOT NULL CHECK (unit_id BETWEEN 1 AND 6),
    active_power_kw numeric NOT NULL,
    daily_energy_kwh numeric NOT NULL,
    total_energy_kwh numeric NOT NULL,
    PRIMARY KEY (slot_start, unit_id)
);

CREATE OR REPLACE VIEW jezsolar_history_samples AS
SELECT slot_start, unit_id, observed_at, active_power_kw, daily_energy_kwh, total_energy_kwh, false AS recovered
FROM telemetry_jezsolar_pilot
UNION ALL
SELECT b.slot_start, b.unit_id, b.slot_start, b.active_power_kw, b.daily_energy_kwh, b.total_energy_kwh, true
FROM jezsolar_recovered_slots b
WHERE NOT EXISTS (
    SELECT 1 FROM telemetry_jezsolar_pilot p WHERE (p.slot_start, p.unit_id) = (b.slot_start, b.unit_id)
);
