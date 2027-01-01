#!/usr/bin/python3
"""Read-only MF800 dashboard for Linux. Standard library only.

Serves the hotspot and USB networks, never the mobile network. It does not
return the IMEI, ICCID or Wi-Fi password.
"""
import ipaddress
import json
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WEB = Path("/usr/share/mf800/web")
WWAN, WIFI, LANS = "wwan0qmi0", "wlan0", ("wlan0", "usb0")
LISTEN = ("192.168.4.1", "192.168.5.1", "127.0.0.1")
ALLOWED = [ipaddress.ip_network(n) for n in ("192.168.4.0/24", "192.168.5.0/24", "127.0.0.0/8")]
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/css/style.css": ("css/style.css", "text/css; charset=utf-8"),
    "/js/dashboard.js": ("js/dashboard.js", "text/javascript; charset=utf-8"),
    "/assets/bootstrap.min.css": ("assets/bootstrap.min.css", "text/css; charset=utf-8"),
    "/assets/chart.umd.min.js": ("assets/chart.umd.min.js", "text/javascript; charset=utf-8"),
}


def run(*cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def read(path):
    try:
        return Path(path).read_text(errors="replace").strip("\0\n ")
    except OSError:
        return ""


def clean(v):
    return None if v in (None, "", "--", "unknown") else v


def dig(data, *keys):
    for k in keys:
        data = data.get(k) if isinstance(data, dict) else None
    return clean(data)


def mmcli(*args):
    try:
        return json.loads(run("mmcli", "-m", "any", *args, "-J") or "{}")
    except ValueError:
        return {}


def counters():
    base = f"/sys/class/net/{WWAN}/statistics/"
    rx, tx = read(base + "rx_bytes"), read(base + "tx_bytes")
    return (int(rx), int(tx)) if rx.isdigit() and tx.isdigit() else None


class Source:
    def __init__(self):
        self._lock = threading.Lock()
        self._cache = {}
        self._rates = (None, None)

    def cached(self, key, ttl, load):
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[0] < ttl:
                return hit[1]
            value = load()
            self._cache[key] = (time.monotonic(), value)
            return value

    def sample_forever(self):
        last, when = counters(), time.monotonic()
        while True:
            time.sleep(2)
            now, t = counters(), time.monotonic()
            if last and now and now[0] >= last[0] and now[1] >= last[1]:
                self._rates = tuple(round((n - o) / 1024 / (t - when), 1) for n, o in zip(now, last))
            else:
                self._rates = (None, None)
            last, when = now, t

    def speed(self):
        return {"download": self._rates[0], "upload": self._rates[1], "unit": "kb/s",
                "devices": len(self.devices())}

    def status(self):
        return self.cached("status", 5, self._status)

    def _status(self):
        modem = mmcli()
        signal = dig(mmcli("--signal-get"), "modem", "signal", "lte", "rsrp")
        if modem and signal is None:  # also covers a modem that restarted
            run("mmcli", "-m", "any", "--signal-setup=10")
        ip, dns, connected = None, [], False
        for line in run("nmcli", "-t", "-f", "GENERAL.STATE,IP4.ADDRESS,IP4.DNS",
                        "device", "show", WWAN).splitlines():
            key, _, value = line.partition(":")
            if key == "GENERAL.STATE":
                connected = value.startswith("100")
            elif key.startswith("IP4.ADDRESS") and not ip:
                ip = value.split("/")[0]
            elif key.startswith("IP4.DNS"):
                dns.append(value)
        try:
            signal = round(float(signal)) if signal else None
        except ValueError:
            signal = None
        sim = dig(modem, "modem", "generic", "sim")
        return {"online": connected and bool(ip), "mobileData": connected,
                "operator": dig(modem, "modem", "3gpp", "operator-name"),
                "signal": signal, "ip": ip, "dns": dns,
                "sim": "Detected" if sim else "Not detected" if modem else None}

    def info(self):
        return self.cached("info", 20, self._info)

    def _info(self):
        up = int(float((read("/proc/uptime") or "0").split()[0]))
        release = dict(l.split("=", 1) for l in read("/etc/os-release").splitlines() if "=" in l)
        ssid = run("nmcli", "-g", "802-11-wireless.ssid", "connection", "show", "hotspot")
        return {"ssid": clean(ssid.strip()), "model": "MF800",
                "mac": clean(read(f"/sys/class/net/{WIFI}/address")),
                "uptime": f"{up // 3600}:{up // 60 % 60:02}:{up % 60:02}",
                "software": clean(release.get("PRETTY_NAME", "").strip('"')),
                "hardware": clean(read("/proc/device-tree/model"))}

    def network(self):
        return self.cached("network", 10, self._network)

    def _network(self):
        apn = run("nmcli", "-g", "gsm.apn", "connection", "show", "lte").strip()
        c = counters()
        return {"apn": {"name": clean(run("nmcli", "-g", "connection.id", "connection", "show", "lte").strip()),
                        "apn": clean(apn)},
                "usage": {"download": c and c[0], "upload": c and c[1], "total": c and sum(c)}}

    def devices(self):
        return self.cached("devices", 5, self._devices)

    def _devices(self):
        out = []
        for line in read("/proc/net/arp").splitlines()[1:]:
            f = line.split()
            if len(f) >= 6 and f[5] in LANS and int(f[2], 16) & 2:
                out.append({"ip": f[0], "mac": f[3], "blocked": None})
        return out


SOURCE = Source()
ROUTES = {f"/api/router/{n}": getattr(SOURCE, n) for n in ("speed", "status", "info", "network", "devices")}


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "MF800", ""
    timeout = 15

    def do_GET(self):
        client = ipaddress.ip_address(self.client_address[0])
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        path = self.path.split("?", 1)[0]
        if not any(client in n for n in ALLOWED) or host not in LISTEN + ("localhost",):
            return self.reply(403, b"Forbidden", "text/plain")
        if path in ROUTES:
            try:
                return self.reply(200, json.dumps(ROUTES[path]()).encode(), "application/json")
            except Exception as e:  # keep serving; the page shows the failure
                body = json.dumps({"error": "failed", "detail": type(e).__name__}).encode()
                return self.reply(500, body, "application/json")
        if path in FILES:
            name, kind = FILES[path]
            return self.reply(200, (WEB / name).read_bytes(), kind)
        self.reply(404, b"Not found", "text/plain")

    def reply(self, code, body, kind):
        self.send_response(code)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))),
                     ("Cache-Control", "no-cache"), ("X-Content-Type-Options", "nosniff"),
                     ("Content-Security-Policy", "default-src 'self'; img-src data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # Lets the service start before the hotspot or USB address exists.
        self.socket.setsockopt(socket.IPPROTO_IP, getattr(socket, "IP_FREEBIND", 15), 1)
        super().server_bind()


def main(port=80):
    threading.Thread(target=SOURCE.sample_forever, daemon=True).start()
    servers = [Server((ip, port), Handler) for ip in LISTEN]
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    servers[0].serve_forever()


if __name__ == "__main__":
    main()
