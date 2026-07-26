"""kasa-wifi-migration-tool — move Kasa devices to a new WiFi network, no factory reset.

Run:  kasa-wifi            (after `pip install .`)
UI:   http://localhost:8484

The server is stateless about your network: destination SSID and password are asked
for in the UI and cached in the browser (localStorage). Each device is asked which
SSID it is currently on, so status needs no configuration. The only file written is
~/.kasa-wifi/known_devices.json — a cache of device IPs seen on other subnets, which
also feeds the automatic post-move verification sweep.

Optional env:
  DISCOVERY_TARGET — discovery broadcast address (default 255.255.255.255)
  KASA_USERNAME / KASA_PASSWORD — TP-Link cloud credentials, only needed for
    newer devices using KLAP auth
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import socket
from collections import Counter
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from kasa import Credentials, Device, Discover
from pydantic import BaseModel

log = logging.getLogger("kasa-wifi")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

DISCOVERY_TARGET = os.environ.get("DISCOVERY_TARGET", "255.255.255.255")

# device-IP cache lives in the user's home folder so it survives no matter
# where the app is launched from; older versions wrote it to the working dir
STATE_DIR = Path.home() / ".kasa-wifi"
STATE_FILE = STATE_DIR / "known_devices.json"
LEGACY_FILES = (Path.cwd() / "known_devices.json", Path.cwd() / "known_iot.json")

# TP-Link account credentials, needed only for newer KLAP/Tapo devices.
# Seeded from env, updatable at runtime via POST /api/credentials.
_credentials: Credentials | None = None
if os.environ.get("KASA_USERNAME"):
    _credentials = Credentials(os.environ["KASA_USERNAME"], os.environ.get("KASA_PASSWORD", ""))

app = FastAPI(title="kasa-wifi-migration-tool")

# ip -> connected Device handle, reused across requests
_devices: dict[str, Device] = {}

# modules that answer get_stainfo, by device generation (plugs/dimmers vs bulbs/strips)
_STAINFO_MODULES = ("netif", "smartlife.iot.common.softaponboarding")


def _local_ip() -> str | None:
    """The IP this machine uses for outbound traffic — identifies the origin network."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return None
    finally:
        s.close()


def _load_known() -> set[str]:
    ips: set[str] = set()
    for f in (STATE_FILE, *LEGACY_FILES):
        try:
            if f.exists():
                ips |= set(json.loads(f.read_text()))
        except Exception:
            continue
    return ips


def _save_known(ips: set[str]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(sorted(ips)))


def _foreign_subnets() -> list[ipaddress.IPv4Network]:
    """The /24s (other than this machine's) where devices have been seen before.
    These are swept automatically to verify moves — no subnet configuration needed."""
    host_ip = _local_ip()
    host_net = None
    if host_ip:
        host_net = ipaddress.ip_network(f"{host_ip}/24", strict=False)
    nets = []
    for ip in _load_known():
        try:
            net = ipaddress.ip_network(f"{ip}/24", strict=False)
        except ValueError:
            continue
        if net != host_net and net not in nets:
            nets.append(net)
    return nets[:4]  # safety cap


async def _sta_ssid(dev: Device) -> str | None:
    """Ask the device which SSID it is connected to right now."""
    # legacy Kasa protocol: station info modules
    for module in _STAINFO_MODULES:
        try:
            info = await dev._query_helper(module, "get_stainfo")
            ssid = (info or {}).get("ssid")
            if ssid:
                return ssid
        except Exception:
            continue
    # newer Tapo/Kasa (smart protocol): device info carries the SSID base64-encoded
    try:
        raw = (dev.sys_info or {}).get("ssid")
        if raw:
            import base64
            return base64.b64decode(raw).decode("utf-8", "replace") or None
    except Exception:
        pass
    return None


def _display_alias(dev: Device) -> str | None:
    """Multi-function devices (fan+light switches, power strips) often have no
    name on the parent — the names live on the child endpoints."""
    if dev.alias:
        return dev.alias
    try:
        names = [c.alias for c in dev.children if c.alias]
        if names:
            return " / ".join(names)
    except Exception:
        pass
    return None


def _serialize(dev: Device, ssid: str | None) -> dict:
    return {
        "alias": _display_alias(dev),
        "model": dev.model,
        "host": dev.host,
        "mac": dev.mac,
        "device_type": str(dev.device_type.value if hasattr(dev.device_type, "value") else dev.device_type),
        "is_on": dev.is_on,
        "rssi": dev.rssi,
        "ssid": ssid,
        "protocol": type(dev).__name__,
    }


async def _updated(dev: Device) -> Device | None:
    try:
        await dev.update()
        return dev
    except Exception as exc:
        log.warning("update failed for %s: %s", dev.host, exc)
        try:
            await dev.disconnect()
        except Exception:
            pass
        return None


async def _probe(ip: str, timeout: int = 3) -> Device | None:
    try:
        dev = await Discover.discover_single(ip, discovery_timeout=timeout, credentials=_credentials)
        if dev is None:
            return None
        return await _updated(dev)
    except Exception:
        return None


async def _serialize_all(devs: list[Device]) -> list[dict]:
    ssids = await asyncio.gather(*(_sta_ssid(d) for d in devs))
    return [_serialize(d, s) for d, s in zip(devs, ssids)]


@app.get("/api/devices")
async def list_devices():
    """Broadcast-discover the local network plus unicast-probe known device IPs."""
    found = await Discover.discover(
        target=DISCOVERY_TARGET, discovery_timeout=5, credentials=_credentials
    )
    updated = await asyncio.gather(*(_updated(d) for d in found.values()))
    devices = {d.host: d for d in updated if d is not None}

    known = _load_known() - set(devices)
    if known:
        probed = await asyncio.gather(*(_probe(ip) for ip in known))
        devices.update({d.host: d for d in probed if d is not None})

    _devices.clear()
    _devices.update(devices)
    result = sorted(await _serialize_all(list(devices.values())), key=lambda d: d["alias"] or "")

    host_ip = _local_ip()
    # origin network name: what the devices on this subnet say they're connected to
    origin_ssid = None
    if host_ip:
        prefix = host_ip.rsplit(".", 1)[0] + "."
        local_ssids = [d["ssid"] for d in result if d["ssid"] and d["host"].startswith(prefix)]
        if local_ssids:
            origin_ssid = Counter(local_ssids).most_common(1)[0][0]

    log.info("discovery: %d device(s)", len(result))
    return {"devices": result, "host_ip": host_ip, "host_ssid": origin_ssid}


async def _get_device(ip: str) -> Device:
    dev = _devices.get(ip)
    if dev is None:
        dev = await _probe(ip)
        if dev is None:
            raise HTTPException(404, f"No Kasa device reachable at {ip} — rescan first")
        _devices[ip] = dev
    return dev


@app.get("/api/wifi-networks")
async def wifi_networks():
    """All SSIDs in the air, as seen by the first device that answers a scan.

    Kasa radios are 2.4 GHz-only, so every network returned is joinable by them.
    """
    if not _devices:
        await list_devices()
    for dev in list(_devices.values()):
        try:
            networks = await dev.wifi_scan()
        except Exception:
            continue
        seen: dict[str, dict] = {}
        for n in networks:
            item = n.__dict__ if hasattr(n, "__dict__") else dict(n)
            ssid = item.get("ssid") or ""
            if ssid and (ssid not in seen or (item.get("rssi") or -999) > (seen[ssid].get("rssi") or -999)):
                seen[ssid] = {"ssid": ssid, "rssi": item.get("rssi"), "signal_level": item.get("signal_level")}
        return {
            "networks": sorted(seen.values(), key=lambda n: n.get("rssi") or -999, reverse=True),
            "scanned_by": dev.alias,
        }
    raise HTTPException(502, "No device answered a wifi scan — rescan the network first")


class CredentialsRequest(BaseModel):
    username: str | None = None
    password: str | None = None


@app.get("/api/credentials")
async def get_credentials():
    """Whether a TP-Link account is configured. The secret itself is never returned."""
    return {"configured": _credentials is not None}


@app.post("/api/credentials")
async def set_credentials(req: CredentialsRequest):
    """Set (or clear, with empty fields) the TP-Link account used for KLAP/Tapo devices."""
    global _credentials
    if req.username and req.password:
        _credentials = Credentials(req.username, req.password)
        log.info("TP-Link account configured for %s", req.username)
    else:
        _credentials = None
        log.info("TP-Link account cleared")
    _devices.clear()  # drop cached connections so the next scan uses the new login
    return {"configured": _credentials is not None}


class JoinRequest(BaseModel):
    ssid: str
    password: str


@app.post("/api/devices/{ip}/wifi-join")
async def wifi_join(ip: str, req: JoinRequest):
    """THE one endpoint that changes device state: tell a device to join a network."""
    dev = await _get_device(ip)
    log.info("wifi join: %s (%s) -> %s", dev.alias, ip, req.ssid)
    try:
        # keytype default is WPA2-PSK on both the legacy and newer protocols
        result = await dev.wifi_join(req.ssid, req.password)
    except Exception as exc:
        # Many models reboot their wifi immediately and drop the connection
        # before replying — that is expected, not a failure.
        log.info("wifi join sent, connection dropped (%s): %s", type(exc).__name__, exc)
        result = {"note": "command sent; device dropped connection while switching"}
    _devices.pop(ip, None)
    return {"sent": True, "device_response": result}


@app.post("/api/verify")
async def verify(mac: str | None = None):
    """Find a moved device: sweep every subnet where devices have been seen before."""
    nets = _foreign_subnets()
    if not nets:
        return {"devices": [], "matched": None, "no_subnets": True}

    sem = asyncio.Semaphore(64)

    async def probe(ip: str) -> Device | None:
        async with sem:
            return await _probe(ip, timeout=2)

    hosts = [str(h) for net in nets for h in net.hosts()]
    found = [d for d in await asyncio.gather(*(probe(ip) for ip in hosts)) if d is not None]
    _save_known(_load_known() | {d.host for d in found})
    _devices.update({d.host: d for d in found})
    devices = await _serialize_all(found)
    matched = next((d for d in devices if mac and d["mac"] and d["mac"].lower() == mac.lower()), None)
    log.info("verify sweep of %s: %d device(s) found", [str(n) for n in nets], len(devices))
    return {"devices": devices, "matched": matched, "no_subnets": False}


@app.get("/")
async def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


def main() -> None:
    """Console entry point: `kasa-wifi [port]` — serves the UI on localhost."""
    import sys as _sys
    import threading
    import webbrowser

    import uvicorn

    port = int(_sys.argv[1]) if len(_sys.argv) > 1 else int(os.environ.get("PORT", "8484"))
    url = f"http://localhost:{port}"
    print(f"kasa-wifi-migration-tool — {url}")
    if not os.environ.get("KASA_WIFI_NO_BROWSER"):
        threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
