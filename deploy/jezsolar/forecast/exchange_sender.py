"""Drain the station's fact and photo queues, recovering interrupted deliveries."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import uuid


def ssh_command(state):
    target = (state / "target").read_text().strip()
    return ["ssh", "-T", "-i", str(state / "delivery_key"), "-o", "IdentitiesOnly=yes",
           "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
           "-o", f"UserKnownHostsFile={state / 'known_hosts'}", "-o", "ConnectTimeout=10",
           "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=2",
           "-o", "ControlMaster=auto", "-o", "ControlPersist=20", "-o", f"ControlPath={state / 'delivery-%C'}",
           "--", target]


def upload(state, topic, name, size, digest, stream):
    ssh = ssh_command(state) + [f"put {topic} {name.encode('utf8').hex()} {size} {digest}"]
    result = subprocess.run(ssh, stdin=stream, stdout=subprocess.PIPE, check=True)
    if result.stdout.strip().decode("ascii") != digest:
        raise ValueError("Получатель не подтвердил контрольную сумму")


def deliver(state, path, topic, sent, send):
    hasher = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            hasher.update(chunk)
        size = file.tell()
        file.seek(0)
        send(state, topic, path.name, size, hasher.hexdigest(), file)
    dated = sent / datetime.now(timezone.utc).strftime("%Y-%m")
    dated.mkdir(mode=0o700, exist_ok=True)
    # The producer may intentionally requeue an identical filename. Keep a distinct local receipt.
    destination = dated / path.parent.name
    destination.mkdir(mode=0o700, exist_ok=True)
    os.replace(path, destination / path.name)
    path.parent.rmdir()


def drain(root, state, send=upload):
    problems = []
    with (root / "send.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for topic in ("fact", "photos"):
            pending = root / "pending" / topic
            outbox = root / "outbox" / topic
            sent = root / "sent" / topic
            jobs = sorted(pending.glob("*/*"))
            for src in sorted(outbox.iterdir()):
                if src.name.startswith(".") or src.name.endswith((".tmp", ".part")):
                    continue
                if src.is_symlink() or not src.is_file():
                    continue
                job = pending / uuid.uuid4().hex
                job.mkdir(mode=0o700)
                try:
                    src.rename(job / src.name)
                except FileNotFoundError:
                    job.rmdir()
                    continue
                jobs.append(job / src.name)
            for path in jobs:
                try:
                    deliver(state, path, topic, sent, send)
                except subprocess.CalledProcessError as exc:
                    if exc.returncode == 255:
                        raise
                    problems.append(str(path.name))
                except (OSError, ValueError) as exc:
                    problems.append(f"{path.name}: {exc}")
    if problems:
        raise RuntimeError("Ожидают повторной передачи: " + ", ".join(problems[:5]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    state = Path("/var/lib/jezsolar-plan")
    if args.probe:
        import tempfile
        data = os.urandom(128)
        with tempfile.TemporaryFile() as file:
            file.write(data)
            file.seek(0)
            upload(state, "test", "check", len(data), hashlib.sha256(data).hexdigest(), file)
        check = subprocess.run(ssh_command(state) + ["get-check"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, check=True)
        if len(check.stdout) != 128:
            raise ValueError("Проверочный файл InTech не получен")
        with tempfile.TemporaryFile(dir="/var/lib/jezsolar-exchange/plans") as local:
            local.write(check.stdout)
            local.seek(0)
            if local.read() != check.stdout:
                raise ValueError("Ошибка записи проверочного файла на SCADA")
        print("Проверено по VPN: SCADA → InTech и InTech → SCADA.")
    else:
        drain(Path("/var/lib/jezsolar-exchange"), state)
