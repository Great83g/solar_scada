"""Generate a private one-click dependency fix for the Noble amd64 station."""
import argparse
from ipaddress import IPv4Address
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile


def render(target):
    user, _, host = target.partition("@")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user):
        raise ValueError("Invalid SSH username")
    destination = f"{user}@{IPv4Address(host)}"
    template = Path(__file__).with_name("fix-cifs.cmd.in").read_text(encoding="ascii")
    return template.replace("SSH_DESTINATION", destination).replace("\n", "\r\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, help="user@IPv4 (known SSH host)")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    cmd = render(args.target)
    with ZipFile(args.out, "x", ZIP_DEFLATED) as package:
        package.writestr("04_FIX_CIFS.cmd", cmd)
