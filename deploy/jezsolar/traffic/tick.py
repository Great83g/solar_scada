"""Called from a fixed, root-owned systemd unit. Only publish aggregate totals."""
from pathlib import Path
import json
import os
import sys
import tempfile
import time

import ledger
import meter

HOME = Path("/var/lib/jezsolar-traffic")


def collect(interface, folder=HOME, now=time.time):
    meter._route(interface)
    epoch, rx, tx = meter.sample(interface, create=True)
    at = int(now())
    db = folder / "ledger.sqlite3"
    ledger.record(db, at, epoch, rx, tx)
    data = ledger.report(db, at)
    with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as tmp:
        path = Path(tmp.name)
        try:
            json.dump(data, tmp, separators=(",", ":"))
            tmp.flush()
            os.fchmod(tmp.fileno(), 0o640)
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(path, folder / "summary.json")
        finally:
            path.unlink(missing_ok=True)
    return data


if __name__ == "__main__":
    collect(sys.argv[1])
