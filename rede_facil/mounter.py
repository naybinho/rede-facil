"""Motor de montagem GIO/GVFS, atalhos locais, favoritos do gerenciador de arquivos e autostart."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
from typing import Callable
from urllib.parse import unquote, urlsplit

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from . import APP_ID, APP_NAME
from .models import ShareConfig, sanitize_folder_name


def translate_gio_error(err: GLib.Error) -> str:
    """Converte erros técnicos do GIO/GVFS em mensagens claras em português."""
    msg = (err.message or "").strip()
    low = msg.lower()
    code = err.code

    if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.PERMISSION_DENIED) or "permission denied" in low or "access denied" in low or "logon failure" in low or "authentication" in low:
        return "Acesso negado pelo servidor. Verifique o usuário, a senha e o domínio."
    if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.FAILED_HANDLED):
        return "Operação cancelada ou credenciais recusadas pelo servidor."
    if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.HOST_NOT_FOUND) or "name or service not known" in low or "no route to host" in low:
        return "Servidor não encontrado na rede. Verifique o endereço IP ou nome do computador."
    if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NETWORK_UNREACHABLE) or err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.HOST_UNREACHABLE):
        return "A rede ou o servidor está inacessível no momento."
    if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CONNECTION_REFUSED) or "connection refused" in low:
        return "Conexão recusada pelo servidor. Verifique se o compartilhamento está ativado e a porta está correta."
    if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT) or "timed out" in low:
        return "O servidor demorou muito para responder (tempo esgotado)."
    if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_FOUND) or "no such file" in low:
        return "A pasta compartilhada informada não foi encontrada neste servidor."
    if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_SUPPORTED):
        return "Protocolo não suportado na sessão atual (verifique o pacote gvfs-backends)."

    return f"Não foi possível conectar ({code}): {msg}"


def is_share_mounted(share: ShareConfig) -> bool:
    uri = share.build_uri()
    gfile = Gio.File.new_for_uri(uri)
    try:
        mount = gfile.find_enclosing_mount(None)
        return mount is not None
    except GLib.Error:
        return False


def get_share_local_path(share: ShareConfig) -> str | None:
    """Retorna o caminho local FUSE (/run/user/$UID/gvfs/...) quando montado."""
    uri = share.build_uri()
    gfile = Gio.File.new_for_uri(uri)
    local_path = gfile.get_path()
    if local_path and os.path.exists(local_path):
        return local_path

    # Fallback: inspeciona a raiz do mount caso o subcaminho ainda não tenha sido resolvido
    try:
        mount = gfile.find_enclosing_mount(None)
        if mount:
            root = mount.get_root()
            root_path = root.get_path() if root else None
            if root_path and os.path.exists(root_path):
                return root_path
    except GLib.Error:
        pass
    return None


def sync_local_shortcut(share: ShareConfig, base_dir: str, mounted: bool) -> str | None:
    """Cria ou remove o atalho local em ~/Pastas de Rede/<Nome>."""
    base = Path(base_dir).expanduser()
    folder_name = sanitize_folder_name(share.name or share.host)
    link_path = base / folder_name

    if not mounted or not share.create_local_shortcut:
        if link_path.is_symlink():
            link_path.unlink(missing_ok=True)
        return None

    target_path = get_share_local_path(share)
    if not target_path:
        return None

    try:
        base.mkdir(parents=True, exist_ok=True)
        if link_path.is_symlink() or link_path.exists():
            if link_path.is_symlink():
                if os.readlink(link_path) == target_path:
                    return str(link_path)
                link_path.unlink(missing_ok=True)
            else:
                # Se já existir uma pasta real com esse nome, usa sufixo seguro
                link_path = base / f"{folder_name} ({share.host})"
                if link_path.is_symlink():
                    link_path.unlink(missing_ok=True)
        os.symlink(target_path, link_path)
        return str(link_path)
    except OSError:
        return target_path


def _normalize_bookmark_uri_key(raw_uri: str) -> tuple[str, str, str] | None:
    """Extrai chave normalizada (protocolo, host, caminho) de uma URI de rede para evitar duplicatas."""
    try:
        parsed = urlsplit(raw_uri.strip())
    except Exception:
        return None
    scheme = (parsed.scheme or "").lower()
    if not scheme or scheme == "file":
        return None
    host = (parsed.hostname or "").strip().lower()
    path = unquote(parsed.path or "").strip().replace("\\", "/").strip("/").lower()
    return (scheme, host, path)


def _share_bookmark_key(share: ShareConfig) -> tuple[str, str, str]:
    return (
        share.protocol.strip().lower(),
        share.host.strip().lower(),
        share.remote_path.strip().replace("\\", "/").strip("/").lower(),
    )


def sync_gtk_bookmark(share: ShareConfig, enable: bool) -> None:
    """Adiciona ou remove a pasta mapeada dos favoritos estáticos do Gerenciador de Arquivos (Nautilus)."""
    bookmarks_dir = Path.home() / ".config" / "gtk-3.0"
    bookmarks_file = bookmarks_dir / "bookmarks"
    uri = share.build_uri().rstrip("/")
    target_key = _share_bookmark_key(share)
    label = (share.name or share.host).strip()

    lines: list[str] = []
    if bookmarks_file.exists():
        try:
            lines = [ln.strip() for ln in bookmarks_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        except OSError:
            lines = []

    filtered: list[str] = []
    for ln in lines:
        existing_uri = ln.split(" ", 1)[0].rstrip("/")
        existing_key = _normalize_bookmark_uri_key(existing_uri)
        if existing_uri.lower() == uri.lower() or (existing_key is not None and existing_key == target_key):
            continue
        filtered.append(ln)

    if enable:
        entry = f"{share.build_uri()} {label}" if label else share.build_uri()
        filtered.append(entry)

    try:
        bookmarks_dir.mkdir(parents=True, exist_ok=True)
        content = ("\n".join(filtered) + "\n") if filtered else ""
        bookmarks_file.write_text(content, encoding="utf-8")
    except OSError:
        pass


def cleanup_duplicate_gtk_bookmarks(shares: list[ShareConfig], force_remove_all_network_shares: bool = False) -> int:
    """Remove dos favoritos do Nautilus entradas de rede que duplicam os volumes já montados pelo GVFS."""
    bookmarks_file = Path.home() / ".config" / "gtk-3.0" / "bookmarks"
    if not bookmarks_file.exists():
        return 0

    try:
        lines = [ln.strip() for ln in bookmarks_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return 0

    keys_to_remove = {
        _share_bookmark_key(s)
        for s in shares
        if force_remove_all_network_shares or not s.add_bookmark
    }
    network_schemes = {"smb", "sftp", "ftp", "ftps", "dav", "davs", "nfs"}

    kept: list[str] = []
    removed = 0
    for ln in lines:
        raw_uri = ln.split(" ", 1)[0].rstrip("/")
        b_key = _normalize_bookmark_uri_key(raw_uri)
        if b_key is not None:
            if b_key in keys_to_remove or (force_remove_all_network_shares and b_key[0] in network_schemes):
                removed += 1
                continue
        kept.append(ln)

    if removed > 0:
        try:
            content = ("\n".join(kept) + "\n") if kept else ""
            bookmarks_file.write_text(content, encoding="utf-8")
        except OSError:
            return 0

    return removed


def open_share_in_file_manager(share: ShareConfig, local_mount_dir: str) -> tuple[bool, str | None]:
    """Abre a pasta mapeada diretamente no gerenciador de arquivos gráfico."""
    shortcut = sync_local_shortcut(share, local_mount_dir, mounted=True)
    target_uri = Path(shortcut).as_uri() if (shortcut and os.path.exists(shortcut)) else share.build_uri()
    try:
        Gio.AppInfo.launch_default_for_uri(target_uri, None)
        return True, None
    except GLib.Error as err:
        return False, translate_gio_error(err)


def _create_mount_operation(
    share: ShareConfig,
    password: str,
    on_ask_question: Callable[[str, list[str], Callable[[int | None], None]], None] | None = None,
    on_need_password: Callable[[str, str, str, Callable[[str, str, str] | None, None]], None] | None = None,
) -> tuple[Gio.MountOperation, dict]:
    """Configura um Gio.MountOperation tratando senhas e chaves SSH/certificados sem terminal."""
    op = Gio.MountOperation.new()
    state = {"attempts": 0, "auth_failed": False}

    def handle_ask_password(
        mount_op: Gio.MountOperation,
        message: str,
        default_user: str,
        default_domain: str,
        flags: Gio.AskPasswordFlags,
    ) -> None:
        state["attempts"] += 1

        if share.anonymous and state["attempts"] == 1:
            if flags & Gio.AskPasswordFlags.ANONYMOUS_SUPPORTED:
                mount_op.set_anonymous(True)
            else:
                mount_op.set_username("guest")
                mount_op.set_password("")
            mount_op.reply(Gio.MountOperationResult.HANDLED)
            return

        if state["attempts"] == 1 and (share.username or password):
            if share.username:
                mount_op.set_username(share.username)
            elif default_user:
                mount_op.set_username(default_user)
            if (flags & Gio.AskPasswordFlags.NEED_DOMAIN) and share.domain:
                mount_op.set_domain(share.domain)
            mount_op.set_password(password or "")
            if flags & Gio.AskPasswordFlags.SAVING_SUPPORTED:
                mount_op.set_password_save(Gio.PasswordSave.PERMANENTLY)
            mount_op.reply(Gio.MountOperationResult.HANDLED)
            return

        # Se não havia senha salva ou a primeira tentativa falhou, pergunta na interface gráfica se disponível
        if on_need_password is not None and state["attempts"] <= 2:
            initial_user = share.username or default_user or ""
            initial_domain = share.domain or default_domain or "WORKGROUP"

            def resume_with_creds(creds: tuple[str, str, str] | None) -> None:
                if creds is None:
                    state["auth_failed"] = True
                    mount_op.reply(Gio.MountOperationResult.ABORTED)
                    return
                user_val, pass_val, dom_val = creds
                mount_op.set_anonymous(False)
                mount_op.set_username(user_val)
                mount_op.set_password(pass_val)
                if flags & Gio.AskPasswordFlags.NEED_DOMAIN:
                    mount_op.set_domain(dom_val or "WORKGROUP")
                if flags & Gio.AskPasswordFlags.SAVING_SUPPORTED:
                    mount_op.set_password_save(Gio.PasswordSave.PERMANENTLY)
                mount_op.reply(Gio.MountOperationResult.HANDLED)

            on_need_password(message, initial_user, initial_domain, resume_with_creds)
            return

        state["auth_failed"] = True
        mount_op.reply(Gio.MountOperationResult.ABORTED)

    def handle_ask_question(
        mount_op: Gio.MountOperation,
        message: str,
        choices: list[str],
    ) -> None:
        if on_ask_question is not None and choices:
            def resume_choice(choice_index: int | None) -> None:
                if choice_index is None:
                    mount_op.reply(Gio.MountOperationResult.ABORTED)
                else:
                    mount_op.set_choice(choice_index)
                    mount_op.reply(Gio.MountOperationResult.HANDLED)

            on_ask_question(message, list(choices), resume_choice)
        else:
            # Em modo autostart silencioso, aceita a opção padrão (0) se houver
            if choices:
                mount_op.set_choice(0)
                mount_op.reply(Gio.MountOperationResult.HANDLED)
            else:
                mount_op.reply(Gio.MountOperationResult.ABORTED)

    op.connect("ask-password", handle_ask_password)
    op.connect("ask-question", handle_ask_question)
    return op, state


def mount_share_async(
    share: ShareConfig,
    password: str,
    local_mount_dir: str,
    on_done: Callable[[bool, str], None],
    on_ask_question: Callable[[str, list[str], Callable[[int | None], None]], None] | None = None,
    on_need_password: Callable[[str, str, str, Callable[[tuple[str, str, str] | None], None]], None] | None = None,
    persist_artifacts: bool = True,
) -> None:
    """Monta uma pasta de rede de forma assíncrona via GIO/GVFS."""
    uri = share.build_uri()
    gfile = Gio.File.new_for_uri(uri)
    mount_op, state = _create_mount_operation(share, password, on_ask_question, on_need_password)

    def finish_success() -> None:
        shortcut = None
        if persist_artifacts:
            shortcut = sync_local_shortcut(share, local_mount_dir, mounted=True)
            sync_gtk_bookmark(share, enable=share.add_bookmark)
        if shortcut:
            on_done(True, f"Conectado! Atalho disponível em: {shortcut}")
        else:
            on_done(True, f"Conectado com sucesso a {share.display_address()}")

    def on_mount_ready(source_obj: Gio.File, res: Gio.AsyncResult) -> None:
        try:
            source_obj.mount_enclosing_volume_finish(res)
            finish_success()
        except GLib.Error as err:
            if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.ALREADY_MOUNTED):
                finish_success()
                return
            if state.get("auth_failed"):
                on_done(False, "Usuário ou senha recusados pelo servidor. Verifique suas credenciais.")
                return
            on_done(False, translate_gio_error(err))

    gfile.mount_enclosing_volume(
        Gio.MountMountFlags.NONE,
        mount_op,
        None,
        on_mount_ready,
    )


def unmount_share_async(
    share: ShareConfig,
    local_mount_dir: str,
    on_done: Callable[[bool, str], None],
) -> None:
    """Desconecta uma pasta de rede montada e limpa o atalho ativo."""
    uri = share.build_uri()
    gfile = Gio.File.new_for_uri(uri)

    try:
        mount = gfile.find_enclosing_mount(None)
    except GLib.Error:
        sync_local_shortcut(share, local_mount_dir, mounted=False)
        on_done(True, "A pasta já estava desconectada.")
        return

    if mount is None:
        sync_local_shortcut(share, local_mount_dir, mounted=False)
        on_done(True, "A pasta já estava desconectada.")
        return

    mount_op = Gio.MountOperation.new()

    def on_unmount_ready(m: Gio.Mount, res: Gio.AsyncResult) -> None:
        try:
            m.unmount_with_operation_finish(res)
            sync_local_shortcut(share, local_mount_dir, mounted=False)
            on_done(True, f"Pasta '{share.name}' desconectada com sucesso.")
        except GLib.Error as err:
            on_done(False, translate_gio_error(err))

    mount.unmount_with_operation(
        Gio.MountUnmountFlags.NONE,
        mount_op,
        None,
        on_unmount_ready,
    )


def list_smb_shares_async(
    host: str,
    username: str,
    password: str,
    domain: str,
    anonymous: bool,
    on_done: Callable[[list[str], str | None], None],
    on_need_password: Callable[[str, str, str, Callable[[tuple[str, str, str] | None], None]], None] | None = None,
) -> None:
    """Lista todas as pastas compartilhadas disponíveis em um servidor Windows/Samba."""
    temp_cfg = ShareConfig(
        name=host,
        protocol="smb",
        host=host.strip(),
        remote_path="",
        username=username.strip(),
        domain=domain.strip() or "WORKGROUP",
        anonymous=anonymous,
    )
    uri = f"smb://{temp_cfg.host.strip()}/"
    gfile = Gio.File.new_for_uri(uri)
    mount_op, state = _create_mount_operation(temp_cfg, password, None, on_need_password)

    def enumerate_shares() -> None:
        def on_enum_ready(src: Gio.File, res: Gio.AsyncResult) -> None:
            try:
                enumerator = src.enumerate_children_finish(res)
            except GLib.Error as err:
                if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_MOUNTED):
                    mount_then_enumerate()
                    return
                if state.get("auth_failed"):
                    on_done([], "Autenticação necessária para listar as pastas deste servidor.")
                else:
                    on_done([], translate_gio_error(err))
                return

            shares_found: list[str] = []
            try:
                while True:
                    info = enumerator.next_file(None)
                    if info is None:
                        break
                    name = info.get_display_name() or info.get_name()
                    # Ignora compartilhamentos administrativos ocultos padrão ($IPC, print$, C$)
                    if name and not name.endswith("$"):
                        shares_found.append(name)
                enumerator.close(None)
            except GLib.Error:
                pass

            shares_found.sort(key=str.lower)
            on_done(shares_found, None)

        gfile.enumerate_children_async(
            "standard::name,standard::display-name,standard::type",
            Gio.FileQueryInfoFlags.NONE,
            GLib.PRIORITY_DEFAULT,
            None,
            on_enum_ready,
        )

    def mount_then_enumerate() -> None:
        def on_mounted(src: Gio.File, res: Gio.AsyncResult) -> None:
            try:
                src.mount_enclosing_volume_finish(res)
            except GLib.Error as err:
                if not err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.ALREADY_MOUNTED):
                    if state.get("auth_failed"):
                        on_done([], "Usuário ou senha recusados ao consultar o servidor.")
                    else:
                        on_done([], translate_gio_error(err))
                    return
            enumerate_shares()

        gfile.mount_enclosing_volume(
            Gio.MountMountFlags.NONE,
            mount_op,
            None,
            on_mounted,
        )

    enumerate_shares()


def resolve_executable_command() -> str:
    """Descobre o caminho do executável instalado ou local para atalhos do menu e autostart."""
    installed_bin = shutil.which("rede-facil")
    if installed_bin:
        return installed_bin
    main_script = Path(sys.argv[0]).resolve()
    return f'"{main_script}"'


def sync_autostart_entry(enabled: bool) -> None:
    """Ativa ou desativa a reconexão automática de pastas ao iniciar a sessão do Linux."""
    autostart_dir = Path.home() / ".config" / "autostart"
    desktop_path = autostart_dir / f"{APP_ID}-autostart.desktop"

    if not enabled:
        desktop_path.unlink(missing_ok=True)
        return

    exec_cmd = resolve_executable_command()
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME} (Reconexão Automática)\n"
        "Comment=Reconecta automaticamente suas pastas de rede mapeadas ao entrar no sistema\n"
        f"Exec={exec_cmd} --autostart\n"
        f"Icon={APP_ID}\n"
        "Terminal=false\n"
        "Categories=Network;FileTools;Utility;\n"
        "X-GNOME-Autostart-enabled=true\n"
        "X-GNOME-Autostart-Delay=5\n"
    )
    try:
        autostart_dir.mkdir(parents=True, exist_ok=True)
        desktop_path.write_text(content, encoding="utf-8")
    except OSError:
        pass


def install_user_menu_shortcut(icon_source: Path | None = None) -> tuple[bool, str]:
    """Instala o aplicativo no Menu Iniciar do usuário sem precisar de permissões de administrador."""
    apps_dir = Path.home() / ".local" / "share" / "applications"
    icons_dir = Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"

    try:
        apps_dir.mkdir(parents=True, exist_ok=True)
        icon_value = APP_ID
        if icon_source and icon_source.exists():
            icons_dir.mkdir(parents=True, exist_ok=True)
            dest_icon = icons_dir / f"{APP_ID}.svg"
            shutil.copy2(icon_source, dest_icon)
            icon_value = str(dest_icon)

        exec_cmd = resolve_executable_command()
        desktop_file = apps_dir / f"{APP_ID}.desktop"
        desktop_file.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={APP_NAME}\n"
            "GenericName=Mapeador de Pastas de Rede\n"
            "Comment=Mapeie pastas compartilhadas da rede (Windows, Samba, SSH, Nextcloud, FTP, NFS) sem linha de comando\n"
            f"Exec={exec_cmd}\n"
            f"Icon={icon_value}\n"
            "Terminal=false\n"
            "StartupNotify=true\n"
            f"StartupWMClass={APP_ID}\n"
            "Categories=Network;FileTransfer;GTK;\n"
            "Keywords=rede;samba;windows;smb;pasta;mapear;compartilhamento;nas;sftp;ssh;\n",
            encoding="utf-8",
        )
        os.chmod(desktop_file, 0o755)
        return True, "Atalho instalado no Menu de Aplicativos com sucesso!"
    except OSError as exc:
        return False, f"Não foi possível criar o atalho: {exc}"
