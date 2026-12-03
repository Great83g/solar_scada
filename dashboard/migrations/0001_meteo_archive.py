from django.db import migrations

SCHEMA = """
CREATE TABLE jezsolar_meteo_import (
    sha256 char(64) PRIMARY KEY, filename text NOT NULL, metadata jsonb NOT NULL,
    rows integer NOT NULL, imported_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE jezsolar_meteo_archive (
    device text NOT NULL, channel text NOT NULL, slot timestamptz NOT NULL,
    kind text NOT NULL, interval_seconds integer NOT NULL, aggregation text NOT NULL,
    unit text NOT NULL, value numeric, quality text NOT NULL,
    source char(64) NOT NULL REFERENCES jezsolar_meteo_import(sha256),
    PRIMARY KEY (device, channel, slot, kind, interval_seconds, aggregation)
);
CREATE INDEX jezsolar_meteo_archive_slot ON jezsolar_meteo_archive(slot);
"""


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [migrations.RunSQL(SCHEMA, "DROP TABLE jezsolar_meteo_archive, jezsolar_meteo_import;")]
