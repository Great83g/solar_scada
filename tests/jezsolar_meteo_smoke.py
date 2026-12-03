"""Verify the Meteo-40 wire map, missing channels, and slot conflict handling."""
import os
import struct
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "jezsolar" / "meteo"))
from collector import CREATE_TABLE, channel_map, read_snapshot, save_snapshot


def fixture():
    channels = channel_map()
    occupied = set()
    words = [0xffff] * 43
    for address, label, unit, encoding in channels:
        assert encoding in ("float32", "uint16")
        size = 1 if encoding == "uint16" else 2
        positions = set(range(address, address + size))
        assert not occupied.intersection(positions), label
        occupied.update(positions)
    assert occupied == set(range(98, 141)) and len(channels) == 22
    def put(address, value):
        start = address - 98
        words[start:start + 2] = struct.unpack(">HH", struct.pack(">f", value))
    put(98, -176)
    put(100, 256.4)
    put(118, 2728)  # Preserve the logger's representation.
    put(122, float("nan"))
    put(124, -17.6)
    put(130, 0.0)
    words[-1] = 0
    client = Mock()
    response = client.read_input_registers.return_value
    response.isError.return_value = False
    response.registers = words
    rows = read_snapshot(client, channels)
    client.read_input_registers.assert_called_once_with(98, count=43, device_id=1)
    data = {row[0]: row[3:] for row in rows}
    assert abs(data[100][0] - 256.4) < .001
    assert data[102] == (None, "unmapped") and data[122] == (None, "unavailable")
    assert data[98] == (-176, "reported") and abs(data[124][0] + 17.6) < .001
    assert data[118] == (2728, "reported") and data[130] == data[140] == (0, "reported")
    response.registers = words[:10]
    try:
        read_snapshot(client, channels)
    except ValueError:
        pass
    else:
        raise AssertionError("short Modbus reply was accepted")
    return rows


def test_storage(rows, cursor):
    cursor.execute(CREATE_TABLE.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMPORARY TABLE"))
    now = datetime(2026, 12, 3, 5, 0, 4, tzinfo=timezone.utc)
    slot, counts = save_snapshot(cursor, now, rows)
    assert counts == (6, 22), counts
    changed = [(*row[:3], 0.0, "reported") if row[0] in (100, 102) else row for row in rows]
    assert save_snapshot(cursor, now + timedelta(seconds=3), changed) == (slot, (7, 22))
    assert save_snapshot(cursor, now + timedelta(seconds=5), rows) == (slot, (7, 22))
    cursor.execute("SELECT reported_value FROM telemetry_jezsolar_meteo WHERE input_register = 100")
    assert abs(cursor.fetchone()[0] - 256.4) < .001
    assert save_snapshot(cursor, now + timedelta(minutes=10), rows)[1] == (6, 22)
    cursor.execute("SELECT count(*) FROM telemetry_jezsolar_meteo")
    assert cursor.fetchone()[0] == 44


if __name__ == "__main__":
    rows = fixture()
    if "--postgres" in sys.argv:
        import psycopg
        with psycopg.connect(dbname=os.environ.get("PGDATABASE", "solar_scada")) as conn, conn.cursor() as cur:
            test_storage(rows, cur)
    print("Meteo-40 smoke test passed")
