"""Scanner automático de servidores e compartilhamentos na rede local (sem linha de comando)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import ipaddress
import json
import socket
import struct
import subprocess
import threading
from typing import Callable

from gi.repository import GLib

from .models import DiscoveredHost


SCAN_PORTS = [
    (445, "smb"),
    (22, "sftp"),
    (2049, "nfs"),
    (21, "ftp"),
]

IGNORED_IFACE_PREFIXES = ("lo", "docker", "br-", "veth", "virbr", "tun", "tap", "wg", "tailscale")


def get_local_subnets() -> tuple[list[ipaddress.IPv4Network], set[str]]:
    """Detecta as sub-redes IPv4 locais ativas e os próprios IPs da máquina."""
    networks: list[ipaddress.IPv4Network] = []
    own_ips: set[str] = set()

    try:
        res = subprocess.run(
            ["/usr/sbin/ip", "-j", "-4", "addr", "show", "up"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            ifaces = json.loads(res.stdout)
            for iface in ifaces:
                ifname = iface.get("ifname", "")
                if ifname.startswith(IGNORED_IFACE_PREFIXES):
                    continue
                for addr in iface.get("addr_info", []):
                    local_ip = addr.get("local")
                    prefixlen = addr.get("prefixlen", 24)
                    if not local_ip:
                        continue
                    ip_obj = ipaddress.IPv4Address(local_ip)
                    if ip_obj.is_loopback or ip_obj.is_link_local:
                        continue
                    own_ips.add(local_ip)
                    # Limita a varredura a /24 para ser instantânea mesmo em redes /16 corporativas
                    effective_prefix = max(int(prefixlen), 24)
                    net = ipaddress.IPv4Network(f"{local_ip}/{effective_prefix}", strict=False)
                    if net not in networks:
                        networks.append(net)
    except Exception:
        pass

    if not networks:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 1))
                local_ip = s.getsockname()[0]
                if local_ip and not local_ip.startswith("127."):
                    own_ips.add(local_ip)
                    networks.append(ipaddress.IPv4Network(f"{local_ip}/24", strict=False))
        except Exception:
            pass

    return networks, own_ips


def query_netbios_name(ip: str, timeout: float = 0.35) -> tuple[str, str]:
    """Consulta o nome do computador Windows/Samba e Workgroup via NetBIOS UDP 137."""
    # Pacote padrão NBSTAT wildcard '*' (CKAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA)
    packet = (
        b"\x82\x28\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00"
        b"\x20CKAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\x00"
        b"\x00\x21\x00\x01"
    )
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(packet, (ip, 137))
            data, _ = sock.recvfrom(1024)
        if len(data) < 57:
            return "", ""
        num_names = data[56]
        offset = 57
        hostname = ""
        workgroup = ""
        for _ in range(num_names):
            if offset + 18 > len(data):
                break
            raw_name = data[offset : offset + 15].decode("latin-1", errors="ignore").strip()
            suffix = data[offset + 15]
            flags = struct.unpack(">H", data[offset + 16 : offset + 18])[0]
            is_group = bool(flags & 0x8000)
            offset += 18
            if not raw_name:
                continue
            if not is_group and suffix in (0x20, 0x00) and not hostname:
                hostname = raw_name
            elif is_group and suffix == 0x00 and not workgroup:
                workgroup = raw_name
        return hostname, workgroup
    except Exception:
        return "", ""


def check_tcp_port(ip: str, port: int, timeout: float = 0.32) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            return sock.connect_ex((ip, port)) == 0
    except Exception:
        return False


def probe_single_host(ip: str, cancel_event: threading.Event) -> DiscoveredHost | None:
    if cancel_event.is_set():
        return None

    found_protocols: list[str] = []
    for port, proto in SCAN_PORTS:
        if cancel_event.is_set():
            return None
        if check_tcp_port(ip, port):
            found_protocols.append(proto)

    if not found_protocols:
        return None

    hostname = ""
    workgroup = ""
    if "smb" in found_protocols:
        hostname, workgroup = query_netbios_name(ip)

    if not hostname:
        try:
            rev_host, _, _ = socket.gethostbyaddr(ip)
            if rev_host and rev_host != ip:
                hostname = rev_host.split(".")[0]
        except Exception:
            pass

    return DiscoveredHost(
        host=hostname or ip,
        ip=ip,
        protocols=found_protocols,
        workgroup=workgroup,
    )


class NetworkScanner:
    """Executa varredura rápida da rede local em background com callbacks seguros no loop GTK."""

    def __init__(self) -> None:
        self._cancel_event = threading.Event()
        self._thread: threading.Thread | None = None

    def cancel(self) -> None:
        self._cancel_event.set()

    def scan_async(
        self,
        on_host_found: Callable[[DiscoveredHost], None],
        on_progress: Callable[[float, str], None],
        on_finished: Callable[[list[DiscoveredHost], str | None], None],
    ) -> None:
        self.cancel()
        self._cancel_event = threading.Event()
        cancel_ev = self._cancel_event

        def worker() -> None:
            networks, own_ips = get_local_subnets()
            if not networks:
                GLib.idle_add(
                    on_finished,
                    [],
                    "Nenhuma rede local ativa foi detectada. Verifique sua conexão Wi-Fi ou cabo.",
                )
                return

            target_ips: list[str] = []
            for net in networks:
                for host_ip in net.hosts():
                    s_ip = str(host_ip)
                    if s_ip not in own_ips:
                        target_ips.append(s_ip)

            total = len(target_ips)
            if total == 0:
                GLib.idle_add(on_finished, [], None)
                return

            net_names = ", ".join(str(n) for n in networks)
            GLib.idle_add(on_progress, 0.02, f"Procurando dispositivos em {net_names}...")

            discovered: list[DiscoveredHost] = []
            completed = 0

            with ThreadPoolExecutor(max_workers=64) as pool:
                futures = {pool.submit(probe_single_host, ip, cancel_ev): ip for ip in target_ips}
                for fut in as_completed(futures):
                    if cancel_ev.is_set():
                        break
                    completed += 1
                    if completed % 12 == 0 or completed == total:
                        frac = min(1.0, completed / total)
                        GLib.idle_add(
                            on_progress,
                            frac,
                            f"Verificando rede local ({completed}/{total} endereços)...",
                        )
                    try:
                        host_obj = fut.result()
                        if host_obj is not None:
                            discovered.append(host_obj)
                            GLib.idle_add(on_host_found, host_obj)
                    except Exception:
                        pass

            if not cancel_ev.is_set():
                discovered.sort(key=lambda h: (0 if "smb" in h.protocols else 1, h.display_title.lower()))
                GLib.idle_add(on_finished, discovered, None)

        self._thread = threading.Thread(target=worker, daemon=True)
        self._thread.start()
