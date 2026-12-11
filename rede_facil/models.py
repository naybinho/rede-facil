"""Modelos de dados e utilitários de conversão de endereços de rede."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from urllib.parse import quote, unquote, urlsplit
import uuid


PROTOCOLS = [
    {
        "id": "smb",
        "label": "Windows / Samba / NAS (SMB)",
        "description": "Pastas compartilhadas do Windows, servidores Samba e storages NAS",
        "default_port": 445,
        "icon": "network-workgroup-symbolic",
        "needs_share": True,
        "supports_domain": True,
        "supports_anonymous": True,
        "path_placeholder": "Ex: Documentos ou Publico/Financeiro",
    },
    {
        "id": "sftp",
        "label": "Linux / Servidor SSH (SFTP)",
        "description": "Acesso seguro a pastas de outro computador Linux ou servidor via SSH",
        "default_port": 22,
        "icon": "network-server-symbolic",
        "needs_share": False,
        "supports_domain": False,
        "supports_anonymous": False,
        "path_placeholder": "Ex: /home/usuario ou /var/www",
    },
    {
        "id": "davs",
        "label": "Nextcloud / WebDAV Seguro (HTTPS)",
        "description": "Nuvens privadas como Nextcloud, OwnCloud e servidores WebDAV com SSL",
        "default_port": 443,
        "icon": "weather-overcast-symbolic",
        "needs_share": False,
        "supports_domain": False,
        "supports_anonymous": True,
        "path_placeholder": "Ex: /remote.php/dav/files/usuario/",
    },
    {
        "id": "dav",
        "label": "WebDAV Local (HTTP)",
        "description": "Servidores WebDAV na rede local sem criptografia HTTPS",
        "default_port": 80,
        "icon": "folder-remote-symbolic",
        "needs_share": False,
        "supports_domain": False,
        "supports_anonymous": True,
        "path_placeholder": "Ex: /webdav ou /arquivos",
    },
    {
        "id": "ftp",
        "label": "Servidor FTP",
        "description": "Servidores de arquivos tradicionais via protocolo FTP",
        "default_port": 21,
        "icon": "folder-download-symbolic",
        "needs_share": False,
        "supports_domain": False,
        "supports_anonymous": True,
        "path_placeholder": "Ex: /pub ou deixe em branco para a raiz",
    },
    {
        "id": "ftps",
        "label": "Servidor FTPS (FTP Seguro)",
        "description": "Servidores FTP com criptografia TLS/SSL",
        "default_port": 21,
        "icon": "channel-secure-symbolic",
        "needs_share": False,
        "supports_domain": False,
        "supports_anonymous": False,
        "path_placeholder": "Ex: /arquivos",
    },
    {
        "id": "nfs",
        "label": "Servidor NFS (Linux / Unix)",
        "description": "Exportações nativas NFS de servidores Linux e storages NAS",
        "default_port": 2049,
        "icon": "drive-harddisk-system-symbolic",
        "needs_share": True,
        "supports_domain": False,
        "supports_anonymous": True,
        "path_placeholder": "Ex: /mnt/dados ou /export/publico",
    },
]

PROTOCOL_MAP = {p["id"]: p for p in PROTOCOLS}


def get_protocol_info(proto_id: str) -> dict:
    return PROTOCOL_MAP.get(proto_id, PROTOCOL_MAP["smb"])


def sanitize_folder_name(name: str) -> str:
    """Remove caracteres inválidos para nome de pasta local."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name.strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return cleaned or "Pasta de Rede"


@dataclass
class ShareConfig:
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    protocol: str = "smb"
    host: str = ""
    port: int = 0  # 0 = usar porta padrão do protocolo
    remote_path: str = ""
    username: str = ""
    domain: str = "WORKGROUP"
    anonymous: bool = False
    auto_connect: bool = True
    add_bookmark: bool = False
    create_local_shortcut: bool = True

    def build_uri(self) -> str:
        """Constrói a URI compatível com GIO/GVFS a partir dos campos."""
        proto = self.protocol.lower().strip()
        info = get_protocol_info(proto)
        default_port = info["default_port"]

        host_clean = self.host.strip()
        if ":" in host_clean and not host_clean.startswith("["):
            # IPv6 literal
            host_clean = f"[{host_clean}]"

        port_part = ""
        if self.port and int(self.port) > 0 and int(self.port) != default_port:
            port_part = f":{int(self.port)}"

        user_part = ""
        if not self.anonymous and self.username.strip():
            encoded_user = quote(self.username.strip(), safe="")
            if proto == "smb" and self.domain.strip() and self.domain.strip().upper() != "WORKGROUP":
                encoded_dom = quote(self.domain.strip(), safe="")
                user_part = f"{encoded_dom};{encoded_user}@"
            else:
                user_part = f"{encoded_user}@"

        raw_path = self.remote_path.strip().replace("\\", "/")
        raw_path = raw_path.lstrip("/")
        if raw_path:
            segments = [quote(seg, safe="") for seg in raw_path.split("/") if seg]
            path_part = "/" + "/".join(segments)
        else:
            path_part = "/"

        return f"{proto}://{user_part}{host_clean}{port_part}{path_part}"

    def display_address(self) -> str:
        """Retorna um endereço legível para mostrar na lista."""
        raw_path = self.remote_path.strip().replace("\\", "/").strip("/")
        if self.protocol == "smb":
            if raw_path:
                return f"\\\\{self.host}\\{raw_path.replace('/', '\\')}"
            return f"\\\\{self.host}"
        path_suffix = f"/{raw_path}" if raw_path else "/"
        return f"{self.protocol}://{self.host}{path_suffix}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> ShareConfig:
        valid_keys = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        return cls(**filtered)


@dataclass
class DiscoveredHost:
    host: str
    ip: str
    protocols: list[str] = field(default_factory=list)
    workgroup: str = ""

    @property
    def display_title(self) -> str:
        if self.host and self.host != self.ip:
            return f"{self.host} ({self.ip})"
        return self.ip

    @property
    def subtitle(self) -> str:
        labels = []
        for p in self.protocols:
            if p == "smb":
                labels.append("Windows / Samba")
            elif p == "sftp":
                labels.append("SSH / SFTP")
            elif p == "nfs":
                labels.append("NFS")
            elif p == "ftp":
                labels.append("FTP")
            else:
                labels.append(p.upper())
        wg = f" • Grupo: {self.workgroup}" if self.workgroup else ""
        return ", ".join(labels) + wg


def parse_any_network_path(text: str) -> dict | None:
    """Interpreta caminhos estilo Windows (\\\\ip\\pasta), NFS (ip:/pasta) ou URIs completas."""
    s = text.strip()
    if not s:
        return None

    # Formato Windows UNC: \\servidor\compartilhamento, \servidor\pasta ou //servidor/compartilhamento (sem esquema)
    if s.startswith("\\") or (s.startswith("//") and "://" not in s):
        trimmed = s.lstrip("\\/").replace("\\", "/")
        parts = [p for p in trimmed.split("/") if p]
        if not parts:
            return None
        host = parts[0]
        remote_path = "/".join(parts[1:]) if len(parts) > 1 else ""
        suggested_name = parts[-1] if len(parts) > 1 else host
        return {
            "protocol": "smb",
            "host": host,
            "port": 0,
            "remote_path": remote_path,
            "username": "",
            "domain": "WORKGROUP",
            "suggested_name": suggested_name,
        }

    # Formato URI: smb://, sftp://, ssh://, ftp://, ftps://, dav://, davs://, http(s):// (WebDAV), nfs://
    if "://" in s:
        parsed = urlsplit(s)
        scheme = parsed.scheme.lower()
        scheme_map = {
            "smb": "smb",
            "cifs": "smb",
            "sftp": "sftp",
            "ssh": "sftp",
            "ftp": "ftp",
            "ftps": "ftps",
            "dav": "dav",
            "webdav": "dav",
            "davs": "davs",
            "webdavs": "davs",
            "http": "dav",
            "https": "davs",
            "nfs": "nfs",
        }
        if scheme not in scheme_map:
            return None

        proto = scheme_map[scheme]
        host = parsed.hostname or ""
        if not host:
            return None

        try:
            port = parsed.port or 0
        except ValueError:
            port = 0

        username = ""
        domain = "WORKGROUP"
        if parsed.username:
            raw_user = unquote(parsed.username)
            if ";" in raw_user and proto == "smb":
                domain, username = raw_user.split(";", 1)
            else:
                username = raw_user

        remote_path = unquote(parsed.path or "").strip("/")
        last_segment = remote_path.split("/")[-1] if remote_path else host
        return {
            "protocol": proto,
            "host": host,
            "port": port,
            "remote_path": remote_path,
            "username": username,
            "domain": domain,
            "suggested_name": last_segment or host,
        }

    # Formato NFS clássico: servidor:/caminho/exportado
    nfs_match = re.match(r"^([a-zA-Z0-9._-]+):(/.*)$", s)
    if nfs_match:
        host = nfs_match.group(1)
        remote_path = nfs_match.group(2).strip("/")
        last_seg = remote_path.split("/")[-1] if remote_path else host
        return {
            "protocol": "nfs",
            "host": host,
            "port": 0,
            "remote_path": remote_path,
            "username": "",
            "domain": "WORKGROUP",
            "suggested_name": last_seg or host,
        }

    return None
