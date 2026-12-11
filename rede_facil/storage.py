"""Armazenamento de configurações e senhas criptografadas no Chaveiro do Sistema."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

import gi

gi.require_version("Secret", "1")
from gi.repository import GLib, Secret

from .models import ShareConfig


SECRET_SCHEMA = Secret.Schema.new(
    "io.github.redefacil.RedeFacil.Credentials",
    Secret.SchemaFlags.NONE,
    {
        "share_id": Secret.SchemaAttributeType.STRING,
    },
)


def get_config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    cfg_dir = base / "rede-facil"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir


class StorageManager:
    def __init__(self) -> None:
        self.config_dir = get_config_dir()
        self.config_file = self.config_dir / "shares.json"
        self.fallback_vault = self.config_dir / ".vault.json"
        self.shares: list[ShareConfig] = []
        self.settings: dict[str, Any] = {
            "local_mount_dir": str(Path.home() / "Pastas de Rede"),
            "autostart_enabled": True,
            "open_after_connect": False,
        }
        self.load()

    def load(self) -> None:
        if not self.config_file.exists():
            return
        try:
            raw = json.loads(self.config_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                saved_settings = raw.get("settings", {})
                if isinstance(saved_settings, dict):
                    self.settings.update(saved_settings)
                raw_shares = raw.get("shares", [])
                if isinstance(raw_shares, list):
                    loaded = [ShareConfig.from_dict(item) for item in raw_shares if isinstance(item, dict)]
                    # Deduplica entradas com mesmo protocolo + servidor + pasta
                    dedup_map: dict[tuple[str, str, str], ShareConfig] = {}
                    for item in loaded:
                        key = (
                            item.protocol.strip().lower(),
                            item.host.strip().lower(),
                            item.remote_path.strip().replace("\\", "/").strip("/").lower(),
                        )
                        dedup_map[key] = item
                    self.shares = list(dedup_map.values())

                # Migração automática v1.3.0: desativa favoritos estáticos redundantes que duplicavam a barra lateral do Nautilus
                if not self.settings.get("migrated_no_dup_bookmarks_v130"):
                    for s in self.shares:
                        s.add_bookmark = False
                    self.settings["migrated_no_dup_bookmarks_v130"] = True
                    self.save()
        except Exception:
            self.shares = []

    def save(self) -> None:
        payload = {
            "version": 1,
            "settings": self.settings,
            "shares": [s.to_dict() for s in self.shares],
        }
        tmp_path = self.config_file.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp_path, 0o600)
        tmp_path.replace(self.config_file)

    def upsert_share(self, share: ShareConfig, password: str | None = None) -> None:
        replaced = False
        for idx, existing in enumerate(self.shares):
            if existing.id == share.id:
                self.shares[idx] = share
                replaced = True
                break
        if not replaced:
            self.shares.append(share)
        self.save()

        if share.anonymous:
            self.delete_password(share.id)
        elif password is not None:
            if password:
                self.save_password(share.id, share.name or share.host, password)
            else:
                self.delete_password(share.id)

    def remove_share(self, share_id: str) -> None:
        self.shares = [s for s in self.shares if s.id != share_id]
        self.save()
        self.delete_password(share_id)

    def get_share(self, share_id: str) -> ShareConfig | None:
        for s in self.shares:
            if s.id == share_id:
                return s
        return None

    # --- Gerenciamento seguro de senhas via GNOME Keyring (libsecret) ---

    def save_password(self, share_id: str, label: str, password: str) -> None:
        try:
            ok = Secret.password_store_sync(
                SECRET_SCHEMA,
                {"share_id": share_id},
                Secret.COLLECTION_DEFAULT,
                f"Rede Fácil — {label}",
                password,
                None,
            )
            if ok:
                self._delete_fallback_password(share_id)
                return
        except GLib.Error:
            pass
        self._save_fallback_password(share_id, password)

    def get_password(self, share_id: str) -> str:
        try:
            pw = Secret.password_lookup_sync(
                SECRET_SCHEMA,
                {"share_id": share_id},
                None,
            )
            if pw:
                return pw
        except GLib.Error:
            pass
        return self._get_fallback_password(share_id)

    def delete_password(self, share_id: str) -> None:
        try:
            Secret.password_clear_sync(
                SECRET_SCHEMA,
                {"share_id": share_id},
                None,
            )
        except GLib.Error:
            pass
        self._delete_fallback_password(share_id)

    # Fallback local com permissão 0600 caso o serviço de chaveiro D-Bus não esteja ativo
    def _load_fallback_dict(self) -> dict[str, str]:
        if not self.fallback_vault.exists():
            return {}
        try:
            return json.loads(self.fallback_vault.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _write_fallback_dict(self, data: dict[str, str]) -> None:
        if not data:
            if self.fallback_vault.exists():
                self.fallback_vault.unlink(missing_ok=True)
            return
        self.fallback_vault.write_text(json.dumps(data), encoding="utf-8")
        os.chmod(self.fallback_vault, 0o600)

    def _save_fallback_password(self, share_id: str, password: str) -> None:
        data = self._load_fallback_dict()
        data[share_id] = base64.b64encode(password.encode("utf-8")).decode("ascii")
        self._write_fallback_dict(data)

    def _get_fallback_password(self, share_id: str) -> str:
        data = self._load_fallback_dict()
        enc = data.get(share_id, "")
        if not enc:
            return ""
        try:
            return base64.b64decode(enc.encode("ascii")).decode("utf-8")
        except Exception:
            return ""

    def _delete_fallback_password(self, share_id: str) -> None:
        data = self._load_fallback_dict()
        if share_id in data:
            del data[share_id]
            self._write_fallback_dict(data)
