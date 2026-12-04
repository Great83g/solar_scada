import os
from pathlib import Path
import tempfile


def publish(directory, mode, content):
    """Expose only complete snapshots, keeping the most recent of each export type."""
    if mode not in {"final", "plan-full", "plan-recent"}:
        raise ValueError("Неизвестный тип плана")
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".writing-", delete=False) as temp:
        name = Path(temp.name)
    try:
        with name.open("wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(name, directory / f"{mode}.json")
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        name.unlink(missing_ok=True)
