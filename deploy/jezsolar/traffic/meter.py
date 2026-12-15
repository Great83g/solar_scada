"""Host IP byte counters. No packet capture, forwarding, interface or firewall policy changes."""
import ipaddress
import json
from pathlib import Path
import re
import secrets
import subprocess

TABLE = "jezsolar_meter"
# Private, shared, link-local, documentation, benchmark, multicast and reserved ranges.
EXCLUDE = ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
           "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
           "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24",
           "224.0.0.0/3")
DIRECTIONS = {"rx": ("input", "iifname", "saddr"), "tx": ("output", "oifname", "daddr")}


def _run(*args, body=None):
    p = subprocess.run(args, input=body, capture_output=True, text=True, timeout=10,
                       env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"})
    if p.returncode:
        raise RuntimeError(f"{args[0]}: {p.stderr.strip()[:500]}")
    return p.stdout


def _name(interface):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}", interface):
        raise ValueError("Неверное имя сетевого интерфейса")


def _route(interface):
    _name(interface)
    routes = json.loads(_run("ip", "-j", "-4", "route", "show", "default"))
    if (not (Path("/sys/class/net") / interface / "device").is_dir()
            or not routes or {r.get("dev") for r in routes} != {interface}):
        raise RuntimeError("Проверьте физический интерфейс и основной маршрут IPv4")


def _rules(interface):
    _name(interface)
    epoch = secrets.token_hex(12)
    # create (exclusive) and add all objects in one atomic transaction.
    lines = [f"create table inet {TABLE}"]
    for side, (hook, device, peer) in DIRECTIONS.items():
        chain = f"js_v1_{epoch}_{side}"
        lines.append(f"add counter inet {TABLE} {side}")
        lines.append(f"add chain inet {TABLE} {chain} {{ type filter hook {hook} priority 9; policy accept; }}")
        prefix = f'add rule inet {TABLE} {chain} {device} "{interface}"'
        lines.append(f'{prefix} ip {peer} != {{ {", ".join(EXCLUDE)} }} counter name "{side}"')
        lines.append(f'{prefix} ip6 {peer} 2000::/3 counter name "{side}"')
    return "\n".join(lines) + "\n"


def _objects(*what):
    return json.loads(_run("nft", "-j", "-n", "-a", "list", *what))["nftables"]


def _require(ok):
    if not ok:
        raise RuntimeError(f"Неизвестная структура inet {TABLE}. Изменения запрещены.")


def _prefix(item):
    p = item["prefix"]
    return str(ipaddress.ip_network(f"{p['addr']}/{p['len']}"))


def _decode(interface, objects):
    groups = {"table": [], "chain": [], "counter": [], "rule": []}
    for obj in objects:
        if "metainfo" in obj:
            continue
        (kind, item), = obj.items()
        _require(kind in groups and item["family"] == "inet")
        _require(item["name" if kind == "table" else "table"] == TABLE)
        groups[kind].append(item)
    table, = groups["table"]
    _require(isinstance(table["handle"], int) and table["handle"] > 0 and not table.get("flags"))
    epoch, chains, totals, rules = None, {}, {}, set()
    for chain in groups["chain"]:
        match = re.fullmatch(r"js_v1_([0-9a-f]{24})_(rx|tx)", chain["name"])
        _require(match is not None and (epoch is None or match[1] == epoch))
        epoch, side = match.groups()
        _require((chain["type"], chain["hook"], chain["prio"], chain["policy"]) ==
                 ("filter", DIRECTIONS[side][0], 9, "accept"))
        chains[chain["name"]] = side
    for counter in groups["counter"]:
        size = counter["bytes"]
        _require(type(size) is int and size >= 0 and counter["name"] not in totals)
        totals[counter["name"]] = size
    _require(len(chains) == 2 and totals.keys() == DIRECTIONS.keys())
    for rule in groups["rule"]:
        side = chains[rule["chain"]]
        _, device, peer = DIRECTIONS[side]
        iface, addr, target = rule["expr"]
        _require(iface == {"match": {"op": "==", "left": {"meta": {"key": device}}, "right": interface}})
        _require(target in ({"counter": side}, {"counter": {"name": side}}))
        term = addr["match"]
        payload = term["left"]["payload"]
        protocol = payload["protocol"]
        _require(payload["field"] == peer and (side, protocol) not in rules)
        if protocol == "ip":
            _require(term["op"] == "!=" and {_prefix(x) for x in term["right"]["set"]} == set(EXCLUDE))
        else:
            _require(protocol == "ip6" and term["op"] == "==" and _prefix(term["right"]) == "2000::/3")
        rules.add((side, protocol))
    _require(len(rules) == 4)
    return table["handle"], epoch, totals["rx"], totals["tx"]


def _read(interface):
    if not any(t.get("family") == "inet" and t.get("name") == TABLE
               for t in (o.get("table", {}) for o in _objects("tables"))):
        return None
    try:
        return _decode(interface, _objects("table", "inet", TABLE))
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise RuntimeError(f"Не удалось сверить inet {TABLE}. Таблица сохранена.") from exc


def preflight(interface):
    """Read-only check. Existing tables must already be ours."""
    _route(interface)
    if _read(interface) is None:
        _run("nft", "--check", "-f", "-", body=_rules(interface))


def sample(interface, create=False):
    """Read cumulative counters, optionally install after a reboot. Never zero a counter."""
    _name(interface)
    current = _read(interface)
    if current is None and create:
        _route(interface)
        rules = _rules(interface)
        _run("nft", "--check", "-f", "-", body=rules)
        _run("nft", "-f", "-", body=rules)
        current = _read(interface)
    if current is None:
        raise RuntimeError("Счётчик ещё не создан")
    return current[1:]


def remove(interface):
    """Removal by verified kernel handle avoids deleting a replacement with the same name."""
    _name(interface)
    current = _read(interface)
    if current is not None:
        _run("nft", "delete", "table", "inet", "handle", str(current[0]))
