"""Desinstalador 100% gráfico do Rede Fácil (limpeza de atalhos, chaveiro e pacote .deb via Polkit)."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import threading
from typing import Callable

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from . import APP_ID
from .mounter import sync_autostart_entry, sync_gtk_bookmark, sync_local_shortcut
from .storage import StorageManager


def is_deb_package_installed() -> bool:
    """Verifica se o pacote .deb 'rede-facil' está instalado no sistema."""
    try:
        res = subprocess.run(
            ["/usr/bin/dpkg-query", "-W", "-f=${Status}", "rede-facil"],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        return res.returncode == 0 and "install ok installed" in res.stdout
    except Exception:
        return Path("/usr/bin/rede-facil").exists()


def cleanup_user_data(storage: StorageManager, remove_configs: bool) -> None:
    """Remove atalhos do menu do usuário, autostart e (opcionalmente) pastas mapeadas e senhas."""
    # Sempre remove entradas de autostart e atalhos locais do Menu Iniciar do usuário
    sync_autostart_entry(False)

    user_desktop = Path.home() / ".local" / "share" / "applications" / f"{APP_ID}.desktop"
    user_icon = Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
    user_desktop.unlink(missing_ok=True)
    user_icon.unlink(missing_ok=True)

    if not remove_configs:
        return

    base_dir = storage.settings.get("local_mount_dir", str(Path.home() / "Pastas de Rede"))

    for share in list(storage.shares):
        # Desmonta volumes ativos de forma silenciosa se possível
        try:
            gfile = Gio.File.new_for_uri(share.build_uri())
            mount = gfile.find_enclosing_mount(None)
            if mount is not None:
                mount.unmount_with_operation(
                    Gio.MountUnmountFlags.NONE,
                    Gio.MountOperation.new(),
                    None,
                    None,
                )
        except GLib.Error:
            pass

        sync_local_shortcut(share, base_dir, mounted=False)
        sync_gtk_bookmark(share, enable=False)
        storage.delete_password(share.id)

    # Remove a pasta base ~/Pastas de Rede apenas se estiver vazia (nunca apaga arquivos reais)
    base_path = Path(base_dir).expanduser()
    if base_path.is_dir():
        try:
            # Limpa eventuais links simbólicos quebrados restantes
            for child in base_path.iterdir():
                if child.is_symlink() and not child.exists():
                    child.unlink(missing_ok=True)
            if not any(base_path.iterdir()):
                base_path.rmdir()
        except OSError:
            pass

    # Remove diretório de configuração ~/.config/rede-facil
    if storage.config_dir.exists():
        shutil.rmtree(storage.config_dir, ignore_errors=True)


def run_uninstall_async(
    storage: StorageManager,
    remove_configs: bool,
    on_done: Callable[[bool, str], None],
) -> None:
    """Executa a desinstalação completa em background usando janela gráfica de senha (pkexec) se necessário."""
    deb_installed = is_deb_package_installed()

    def worker() -> None:
        if deb_installed:
            pkexec_bin = shutil.which("pkexec") or "/usr/bin/pkexec"
            dpkg_bin = shutil.which("dpkg") or "/usr/bin/dpkg"
            try:
                res = subprocess.run(
                    [pkexec_bin, dpkg_bin, "--purge", "rede-facil"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            except Exception as exc:
                GLib.idle_add(
                    on_done,
                    False,
                    f"Erro ao iniciar o desinstalador do sistema: {exc}",
                )
                return

            if res.returncode != 0:
                if res.returncode in (126, 127):
                    GLib.idle_add(
                        on_done,
                        False,
                        "A desinstalação foi cancelada porque a autenticação de administrador não foi concluída.",
                    )
                else:
                    err_detail = (res.stderr or res.stdout or "").strip()
                    GLib.idle_add(
                        on_done,
                        False,
                        f"Não foi possível remover o pacote do sistema: {err_detail or res.returncode}",
                    )
                return

        # Só limpa os dados do usuário depois que a remoção do pacote (se instalado) foi confirmada
        try:
            cleanup_user_data(storage, remove_configs=remove_configs)
        except Exception:
            pass

        GLib.idle_add(
            on_done,
            True,
            "O Rede Fácil foi desinstalado completamente do seu computador.",
        )

    threading.Thread(target=worker, daemon=True).start()
