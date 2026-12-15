"""Offline unit tests, optional smoke only inside a fresh, isolated Linux network namespace."""
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

if "meter" not in sys.modules:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/jezsolar/traffic"))
import meter

IFACE = "testwan0"
TOKEN = "f" * 24


def prefix(net):
    ip = ipaddress.ip_network(net)
    return {"prefix": {"addr": str(ip.network_address), "len": ip.prefixlen}}


def fixture(rx=11, tx=23):
    base = dict(family="inet", table=meter.TABLE)
    listing = [{"metainfo": {}}, {"table": dict(family="inet", name=meter.TABLE, handle=9)}]
    for side, hook, device, peer, size in (("rx", "input", "iifname", "saddr", rx),
                                           ("tx", "output", "oifname", "daddr", tx)):
        chain = "js_v1_" + TOKEN + "_" + side
        listing.append({"chain": dict(base, name=chain, type="filter", hook=hook, prio=9, policy="accept")})
        listing.append({"counter": dict(base, name=side, bytes=size, packets=0)})
        for ip, op, rhs in (("ip", "!=", {"set": list(map(prefix, reversed(meter.EXCLUDE)))}),
                            ("ip6", "==", prefix("2000::/3"))):
            expr = [{"match": {"op": "==", "left": {"meta": {"key": device}}, "right": IFACE}},
                    {"match": {"op": op, "left": {"payload": {"protocol": ip, "field": peer}}, "right": rhs}},
                    {"counter": side}]
            listing.append({"rule": dict(base, chain=chain, expr=expr)})
    return listing


class Meter(unittest.TestCase):
    def setUp(self):
        self.commands, self.objects = [], None
        self.stub = patch.object(meter, "_run", side_effect=self.run_command)
        self.stub.start()
        self.addCleanup(self.stub.stop)

    def run_command(self, *cmd, body=None):
        self.commands.append((cmd, body))
        if "list" in cmd:
            return json.dumps({"nftables": self.objects or []})
        if cmd == ("nft", "-f", "-"):
            self.objects = fixture(0, 0)

    def test_empty(self):
        with self.assertRaises(RuntimeError):
            meter.sample(IFACE)
        with patch.object(meter, "_route") as route:
            meter.preflight(IFACE)
            route.assert_called_once_with(IFACE)
        self.assertTrue(all("list" in cmd or "--check" in cmd for cmd, _ in self.commands))
        self.assertIsNone(self.objects)

    def test_create_and_read(self):
        with patch.object(meter, "_route"):
            self.assertEqual(meter.sample(IFACE, create=True), (TOKEN, 0, 0))
        checked, applied = [body for cmd, body in self.commands if body]
        self.assertEqual(checked, applied)
        self.assertTrue(checked.startswith("create table inet jezsolar_meter\n"))
        self.assertNotRegex(checked, r"\b(reset|flush|delete|drop|reject|jump|queue|redirect|log)\b")
        self.assertIn("192.168.0.0/16", checked)
        self.assertIn("224.0.0.0/3", checked)
        self.assertIn('iifname "testwan0" ip saddr !=', checked)
        self.assertIn('oifname "testwan0" ip daddr !=', checked)
        self.assertNotIn("tun0", checked)
        self.assertNotEqual(meter._rules(IFACE), checked)
        self.commands.clear()
        self.objects = fixture()
        self.assertEqual(meter.sample(IFACE, create=True), (TOKEN, 11, 23))
        self.assertTrue(all("list" in cmd for cmd, _ in self.commands))
        meter.remove(IFACE)
        self.assertEqual(self.commands[-1][0], ("nft", "delete", "table", "inet", "handle", "9"))

    def test_refuse_conflicts(self):
        original = fixture()
        for changed in (original[:2], original[:-1], original + [original[-1]],
                        original + [{"chain": {"family": "inet", "table": meter.TABLE, "name": "other"}}],
                        json.loads(json.dumps(original).replace("iifname", "oifname")),
                        json.loads(json.dumps(original).replace("192.168.0.0", "172.24.0.0")),
                        json.loads(json.dumps(original).replace("accept", "drop"))):
            self.objects = changed
            for action in (lambda: meter.sample(IFACE, create=True), lambda: meter.remove(IFACE)):
                with self.assertRaises(RuntimeError):
                    action()
        self.assertTrue(all("list" in cmd for cmd, _ in self.commands))

    def test_reject_interface(self):
        with self.assertRaises(ValueError):
            meter.sample('bad"\n')
        self.assertFalse(self.commands)
        with patch.object(meter, "_run", return_value='[{"dev":"other"}]'), \
                patch.object(Path, "is_dir", return_value=True):
            with self.assertRaises(RuntimeError):
                meter.preflight(IFACE)


def namespace_smoke():
    # Only in a newly unshared namespace. Never bring up a real interface.
    if (os.stat("/proc/self/ns/net").st_ino == os.stat("/proc/1/ns/net").st_ino
            or {name for _, name in socket.if_nameindex()} != {"lo"}):
        raise RuntimeError("Run with sudo unshare --net in a new namespace")
    subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
    subprocess.run(["ip", "-6", "addr", "add", "2001:db8::2/128", "dev", "lo", "nodad"], check=True)
    # Both peer addresses exist only on this disposable loopback, no default route.
    for ip in ("192.168.99.50", "198.20.0.8"):
        subprocess.run(["ip", "-4", "addr", "add", ip + "/32", "dev", "lo"], check=True)
    with patch.object(meter, "_route"):
        meter.preflight("lo")
        try:
            first = meter.sample("lo", create=True)
            for family, ip, size in ((socket.AF_INET, "127.0.0.1", 0),
                                     (socket.AF_INET, "192.168.99.50", 0),
                                     (socket.AF_INET, "198.20.0.8", 32),
                                     (socket.AF_INET6, "2001:db8::2", 52)):
                with socket.socket(family, socket.SOCK_DGRAM) as udp:
                    udp.settimeout(1)
                    udp.bind((ip, 0))
                    udp.sendto(b"test", udp.getsockname())
                    if udp.recv(4) != b"test":
                        raise RuntimeError("Loopback test failed")
                reading = meter.sample("lo")
                if reading != (first[0], first[1]+size, first[2]+size):
                    raise RuntimeError(f"Expected {size} bytes per direction for {ip}, got {reading}")
                first = reading
        except Exception:
            subprocess.run(["nft", "-j", "list", "table", "inet", meter.TABLE])
            raise
        meter.remove("lo")
        if meter._read("lo") is not None:
            raise RuntimeError("Removal test failed")
    print("NFT NAMESPACE OK")


if __name__ == "__main__":
    if sys.argv[1:] == ["--namespace-smoke"]:
        namespace_smoke()
    else:
        unittest.main()
