"""Interface gráfica moderna GTK4 + Libadwaita para o Rede Fácil."""

from __future__ import annotations

import html
import os
from pathlib import Path
import shutil
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import (
    APP_DEVELOPER,
    APP_HOMEPAGE,
    APP_ID,
    APP_ISSUES_URL,
    APP_NAME,
    APP_VERSION,
)
from .browser import RemoteFolderItem, clean_host_input, list_remote_folders_async
from .models import (
    PROTOCOLS,
    DiscoveredHost,
    ShareConfig,
    get_protocol_info,
    parse_any_network_path,
)
from .mounter import (
    cleanup_duplicate_gtk_bookmarks,
    get_share_local_path,
    install_user_menu_shortcut,
    is_share_mounted,
    mount_share_async,
    open_share_in_file_manager,
    sync_autostart_entry,
    sync_gtk_bookmark,
    sync_local_shortcut,
    unmount_share_async,
)
from .scanner import NetworkScanner
from .storage import StorageManager
from .uninstaller import is_deb_package_installed, run_uninstall_async


CUSTOM_CSS = """
.status-badge-connected {
    background-color: alpha(@success_bg_color, 0.20);
    color: @success_color;
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 0.78em;
    font-weight: 700;
}
.status-badge-disconnected {
    background-color: alpha(@window_fg_color, 0.08);
    color: alpha(@window_fg_color, 0.72);
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 0.78em;
    font-weight: 600;
}
.status-box-ok {
    background-color: alpha(@success_bg_color, 0.16);
    color: @success_color;
    border-radius: 10px;
    padding: 10px 14px;
    font-weight: 600;
}
.status-box-err {
    background-color: alpha(@error_bg_color, 0.16);
    color: @error_color;
    border-radius: 10px;
    padding: 10px 14px;
    font-weight: 600;
}
.status-box-info {
    background-color: alpha(@accent_bg_color, 0.14);
    color: @accent_color;
    border-radius: 10px;
    padding: 10px 14px;
    font-weight: 600;
}
"""


def get_bundled_icon_path() -> Path | None:
    candidates = [
        Path(__file__).resolve().parent.parent / "assets" / f"{APP_ID}.svg",
        Path("/usr/share/icons/hicolor/scalable/apps") / f"{APP_ID}.svg",
        Path.home() / ".local/share/icons/hicolor/scalable/apps" / f"{APP_ID}.svg",
    ]
    for c in candidates:
        if c.exists():
            return c
    return None


def show_question_dialog(
    parent: Gtk.Window,
    message: str,
    choices: list[str],
    callback: Callable[[int | None], None],
) -> None:
    """Exibe confirmação gráfica (ex: chave de servidor SSH na primeira conexão)."""
    dialog = Adw.AlertDialog.new("Confirmação do Servidor", message)
    responded = {"done": False}

    for idx, label in enumerate(choices):
        resp_id = f"choice_{idx}"
        dialog.add_response(resp_id, label)
        if idx == 0:
            dialog.set_response_appearance(resp_id, Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response(resp_id)
    dialog.add_response("cancel_op", "Cancelar")
    dialog.set_close_response("cancel_op")

    def on_response(_dlg: Adw.AlertDialog, response: str) -> None:
        if responded["done"]:
            return
        responded["done"] = True
        if response.startswith("choice_"):
            try:
                callback(int(response.split("_", 1)[1]))
                return
            except ValueError:
                pass
        callback(None)

    dialog.connect("response", on_response)
    dialog.present(parent)


def show_credentials_prompt(
    parent: Gtk.Window,
    server_message: str,
    initial_user: str,
    initial_domain: str,
    show_domain: bool,
    on_result: Callable[[tuple[str, str, str, bool] | None], None],
) -> None:
    """Janela gráfica para digitar usuário e senha quando exigido pelo servidor."""
    win = Adw.Window(
        transient_for=parent,
        modal=True,
        title="Autenticação de Rede",
        default_width=430,
    )
    completed = {"done": False}

    toolbar_view = Adw.ToolbarView()
    header = Adw.HeaderBar()
    toolbar_view.add_top_bar(header)

    cancel_btn = Gtk.Button(label="Cancelar")
    submit_btn = Gtk.Button(label="Conectar")
    submit_btn.add_css_class("suggested-action")
    header.pack_start(cancel_btn)
    header.pack_end(submit_btn)

    box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL,
        spacing=16,
        margin_top=16,
        margin_bottom=20,
        margin_start=18,
        margin_end=18,
    )

    desc = Gtk.Label(
        label=server_message or "Este servidor requer usuário e senha para acessar a pasta compartilhada.",
        wrap=True,
        xalign=0.0,
    )
    desc.add_css_class("dim-label")
    box.append(desc)

    group = Adw.PreferencesGroup()
    user_row = Adw.EntryRow(title="Usuário", text=initial_user)
    pass_row = Adw.PasswordEntryRow(title="Senha")
    dom_row = Adw.EntryRow(title="Domínio / Grupo", text=initial_domain or "WORKGROUP")
    save_row = Adw.SwitchRow(
        title="Salvar senha com segurança",
        subtitle="Guarda no Chaveiro do Sistema para não pedir novamente",
        active=True,
    )

    group.add(user_row)
    group.add(pass_row)
    if show_domain:
        group.add(dom_row)
    group.add(save_row)
    box.append(group)

    toolbar_view.set_content(box)
    win.set_content(toolbar_view)

    def finish(res: tuple[str, str, str, bool] | None) -> None:
        if completed["done"]:
            return
        completed["done"] = True
        on_result(res)

    def on_cancel(_btn: Gtk.Button) -> None:
        finish(None)
        win.close()

    def on_submit(_widget: Gtk.Widget) -> None:
        finish(
            (
                user_row.get_text().strip(),
                pass_row.get_text(),
                dom_row.get_text().strip() or "WORKGROUP",
                save_row.get_active(),
            )
        )
        win.close()

    def on_close_req(_w: Gtk.Window) -> bool:
        finish(None)
        return False

    cancel_btn.connect("clicked", on_cancel)
    submit_btn.connect("clicked", on_submit)
    pass_row.connect("entry-activated", on_submit)
    win.connect("close-request", on_close_req)
    win.present()


class NetworkScannerDialog(Adw.Window):
    """Janela visual que descobre computadores, servidores e NAS na rede local."""

    def __init__(
        self,
        parent: Gtk.Window,
        on_select_host: Callable[[DiscoveredHost, str], None],
    ) -> None:
        super().__init__(
            transient_for=parent,
            modal=True,
            title="Dispositivos na Rede Local",
            default_width=560,
            default_height=480,
        )
        self.on_select_host = on_select_host
        self.scanner = NetworkScanner()
        self._found_count = 0

        toolbar_view = Adw.ToolbarView()
        header = Adw.HeaderBar()

        self.refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Pesquisar novamente")
        self.refresh_btn.connect("clicked", lambda _b: self.start_scan())
        header.pack_end(self.refresh_btn)
        toolbar_view.add_top_bar(header)

        main_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=12,
            margin_bottom=16,
            margin_start=16,
            margin_end=16,
        )

        # Barra de progresso e status da varredura
        status_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.spinner = Gtk.Spinner()
        self.status_label = Gtk.Label(label="Preparando busca na rede...", xalign=0.0, hexpand=True)
        self.status_label.add_css_class("caption")
        status_row.append(self.spinner)
        status_row.append(self.status_label)
        status_card.append(status_row)

        self.progress_bar = Gtk.ProgressBar()
        status_card.append(self.progress_bar)
        main_box.append(status_card)

        scrolled = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        self.content_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)

        self.empty_page = Adw.StatusPage(
            icon_name="network-workgroup-symbolic",
            title="Procurando Computadores e Servidores...",
            description="Verificando automaticamente pastas Windows, Samba, NAS, SSH e FTP na sua rede.",
        )
        self.content_stack.add_named(self.empty_page, "empty")

        list_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.hosts_group = Adw.PreferencesGroup(
            title="Servidores Encontrados",
            description="Clique em um dispositivo para configurar o mapeamento da pasta",
        )
        list_container.append(self.hosts_group)
        self.content_stack.add_named(list_container, "list")

        scrolled.set_child(self.content_stack)
        main_box.append(scrolled)

        toolbar_view.set_content(main_box)
        self.set_content(toolbar_view)

        self.connect("close-request", self._on_close)
        self._rows: list[Gtk.Widget] = []
        self.start_scan()

    def _on_close(self, _win: Gtk.Window) -> bool:
        self.scanner.cancel()
        return False

    def _clear_rows(self) -> None:
        for r in self._rows:
            self.hosts_group.remove(r)
        self._rows.clear()
        self._found_count = 0

    def start_scan(self) -> None:
        self._clear_rows()
        self.refresh_btn.set_sensitive(False)
        self.spinner.set_visible(True)
        self.spinner.start()
        self.progress_bar.set_visible(True)
        self.progress_bar.set_fraction(0.02)
        self.empty_page.set_title("Procurando Computadores e Servidores...")
        self.empty_page.set_description(
            "Aguarde alguns instantes enquanto verificamos os dispositivos conectados à sua rede."
        )
        self.content_stack.set_visible_child_name("empty")

        self.scanner.scan_async(
            on_host_found=self._on_host_found,
            on_progress=self._on_progress,
            on_finished=self._on_finished,
        )

    def _on_progress(self, fraction: float, text: str) -> bool:
        self.progress_bar.set_fraction(fraction)
        self.status_label.set_label(text)
        return False

    def _on_host_found(self, host: DiscoveredHost) -> bool:
        self._found_count += 1
        self.content_stack.set_visible_child_name("list")

        row = Adw.ActionRow(
            title=html.escape(host.display_title),
            subtitle=html.escape(host.subtitle),
        )
        icon_name = "network-workgroup-symbolic" if "smb" in host.protocols else "network-server-symbolic"
        row.add_prefix(Gtk.Image.new_from_icon_name(icon_name))

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        for proto in host.protocols:
            btn_label = {
                "smb": "Usar Windows/SMB",
                "sftp": "Usar SSH/SFTP",
                "nfs": "Usar NFS",
                "ftp": "Usar FTP",
            }.get(proto, f"Usar {proto.upper()}")
            btn = Gtk.Button(label=btn_label)
            if proto == host.protocols[0]:
                btn.add_css_class("suggested-action")
            btn.connect("clicked", self._make_pick_handler(host, proto))
            btn_box.append(btn)

        row.add_suffix(btn_box)
        self.hosts_group.add(row)
        self._rows.append(row)
        return False

    def _make_pick_handler(self, host: DiscoveredHost, proto: str) -> Callable[[Gtk.Button], None]:
        def handler(_btn: Gtk.Button) -> None:
            self.scanner.cancel()
            self.on_select_host(host, proto)
            self.close()

        return handler

    def _on_finished(self, hosts: list[DiscoveredHost], error_msg: str | None) -> bool:
        self.spinner.stop()
        self.spinner.set_visible(False)
        self.progress_bar.set_visible(False)
        self.refresh_btn.set_sensitive(True)

        if error_msg:
            self.status_label.set_label(error_msg)
            self.empty_page.set_title("Não foi possível verificar a rede")
            self.empty_page.set_description(error_msg)
        elif not hosts:
            self.status_label.set_label("Varredura concluída — nenhum servidor encontrado automaticamente.")
            self.empty_page.set_title("Nenhum Servidor Detectado Automaticamente")
            self.empty_page.set_description(
                "Alguns computadores com firewall ativo podem ocultar a descoberta automática.\n"
                "Você ainda pode mapear normalmente digitando o IP do servidor na tela de Nova Pasta."
            )
        else:
            qtd = len(hosts)
            plural = "dispositivos encontrados" if qtd > 1 else "dispositivo encontrado"
            self.status_label.set_label(f"Busca concluída: {qtd} {plural} na rede local.")
        return False


class UninstallWindow(Adw.Window):
    """Janela 100% gráfica para desinstalar o Rede Fácil sem linha de comando."""

    def __init__(
        self,
        app: Adw.Application,
        storage: StorageManager,
        parent: Gtk.Window | None = None,
    ) -> None:
        super().__init__(
            application=app if parent is None else None,
            transient_for=parent,
            modal=parent is not None,
            title=f"Desinstalar {APP_NAME}",
            default_width=480,
            default_height=390,
        )
        self.app = app
        self.storage = storage

        toolbar_view = Adw.ToolbarView()
        self.header = Adw.HeaderBar()
        toolbar_view.add_top_bar(self.header)

        self.stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            vexpand=True,
            hexpand=True,
        )

        # Página 1: Confirmação e opções
        confirm_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=16,
            margin_top=16,
            margin_bottom=20,
            margin_start=20,
            margin_end=20,
        )

        deb_installed = is_deb_package_installed()
        install_desc = (
            "O aplicativo instalado no sistema será removido (o Linux pedirá sua senha na janela padrão de administrador)."
            if deb_installed
            else "Os atalhos criados no Menu Iniciar e na inicialização automática serão removidos."
        )

        title_lbl = Gtk.Label(
            label="Deseja desinstalar o Rede Fácil?",
            xalign=0.0,
        )
        title_lbl.add_css_class("title-2")
        confirm_box.append(title_lbl)

        desc_lbl = Gtk.Label(
            label=(
                f"{install_desc}\n\n"
                "Seus arquivos originais guardados nos servidores da rede NÃO serão apagados."
            ),
            wrap=True,
            xalign=0.0,
        )
        desc_lbl.add_css_class("dim-label")
        confirm_box.append(desc_lbl)

        opts_group = Adw.PreferencesGroup()
        self.clean_data_switch = Adw.SwitchRow(
            title="Limpar pastas mapeadas, atalhos e senhas",
            subtitle="Desconecta pastas ativas e remove favoritos e credenciais salvas",
            active=True,
        )
        opts_group.add(self.clean_data_switch)
        confirm_box.append(opts_group)

        self.err_label = Gtk.Label(wrap=True, xalign=0.0, visible=False)
        self.err_label.add_css_class("status-box-err")
        confirm_box.append(self.err_label)

        btn_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            halign=Gtk.Align.END,
            valign=Gtk.Align.END,
            vexpand=True,
        )
        cancel_btn = Gtk.Button(label="Cancelar")
        cancel_btn.connect("clicked", lambda _b: self.close())

        uninstall_btn = Gtk.Button(label="Desinstalar Agora")
        uninstall_btn.add_css_class("destructive-action")
        uninstall_btn.connect("clicked", self._on_start_uninstall)

        btn_row.append(cancel_btn)
        btn_row.append(uninstall_btn)
        confirm_box.append(btn_row)
        self.stack.add_named(confirm_box, "confirm")

        # Página 2: Progresso
        prog_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=14,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
            margin_start=24,
            margin_end=24,
        )
        self.spinner = Gtk.Spinner(width_request=40, height_request=40)
        prog_lbl = Gtk.Label(
            label="Desinstalando o Rede Fácil...\nSe solicitado, confirme sua senha na janela do sistema.",
            justify=Gtk.Justification.CENTER,
            wrap=True,
        )
        prog_box.append(self.spinner)
        prog_box.append(prog_lbl)
        self.stack.add_named(prog_box, "progress")

        # Página 3: Concluído
        done_status = Adw.StatusPage(
            icon_name="emblem-ok-symbolic",
            title="Programa Desinstalado",
            description="O Rede Fácil foi removido completamente do seu computador.",
        )
        finish_btn = Gtk.Button(label="Concluir e Fechar", halign=Gtk.Align.CENTER)
        finish_btn.add_css_class("suggested-action")
        finish_btn.add_css_class("pill")
        finish_btn.connect("clicked", lambda _b: self.app.quit())
        done_status.set_child(finish_btn)
        self.stack.add_named(done_status, "done")

        toolbar_view.set_content(self.stack)
        self.set_content(toolbar_view)

    def _on_start_uninstall(self, _btn: Gtk.Button) -> None:
        self.err_label.set_visible(False)
        self.header.set_show_end_title_buttons(False)
        self.spinner.start()
        self.stack.set_visible_child_name("progress")

        def on_finished(ok: bool, msg: str) -> bool:
            self.spinner.stop()
            if ok:
                self.stack.set_visible_child_name("done")
            else:
                self.header.set_show_end_title_buttons(True)
                self.err_label.set_label(msg)
                self.err_label.set_visible(True)
                self.stack.set_visible_child_name("confirm")
            return False

        run_uninstall_async(
            storage=self.storage,
            remove_configs=self.clean_data_switch.get_active(),
            on_done=on_finished,
        )


class RemoteFolderPickerDialog(Adw.Window):
    """Navegador visual de pastas compartilhadas e subpastas com suporte a seleção múltipla."""

    def __init__(
        self,
        parent: Gtk.Window,
        protocol: str,
        host: str,
        port: int,
        initial_subpath: str,
        username: str,
        password: str,
        domain: str,
        anonymous: bool,
        allow_multi: bool,
        preselected_paths: list[str],
        on_pick_single: Callable[[str], None],
        on_pick_multi: Callable[[list[str], bool], None],
        on_credentials_updated: Callable[[str, str, str], None],
    ) -> None:
        super().__init__(
            transient_for=parent,
            modal=True,
            title=f"Pastas em {host}",
            default_width=580,
            default_height=540,
        )
        self.protocol = protocol
        self.host = host
        self.port = port
        self.current_subpath = initial_subpath.strip().replace("\\", "/").strip("/")
        self.username = username
        self.password = password
        self.domain = domain or "WORKGROUP"
        self.anonymous = anonymous
        self.allow_multi = allow_multi
        self.selected_paths: list[str] = list(dict.fromkeys(p for p in preselected_paths if p))
        self.on_pick_single = on_pick_single
        self.on_pick_multi = on_pick_multi
        self.on_credentials_updated = on_credentials_updated
        self._rows: list[Gtk.Widget] = []
        self._current_checkboxes: list[tuple[str, Gtk.CheckButton]] = []
        self._updating_checks = False

        toolbar_view = Adw.ToolbarView()
        header = Adw.HeaderBar()

        self.back_btn = Gtk.Button(
            icon_name="go-previous-symbolic",
            tooltip_text="Voltar para o nível anterior",
            visible=False,
        )
        self.back_btn.connect("clicked", self._on_go_up)
        header.pack_start(self.back_btn)

        self.auth_btn = Gtk.Button(
            tooltip_text="Informar ou trocar usuário e senha deste servidor",
            child=Adw.ButtonContent(
                icon_name="dialog-password-symbolic",
                label="Usuário/Senha",
            ),
        )
        self.auth_btn.connect("clicked", self._on_manual_login_clicked)
        header.pack_end(self.auth_btn)

        self.refresh_btn = Gtk.Button(
            icon_name="view-refresh-symbolic",
            tooltip_text="Recarregar lista de pastas",
        )
        self.refresh_btn.connect("clicked", lambda _b: self.load_folders())
        header.pack_end(self.refresh_btn)

        toolbar_view.add_top_bar(header)

        # Barra inferior para mapear várias pastas de uma só vez
        self.bottom_bar = Gtk.ActionBar(visible=self.allow_multi)
        self.sel_count_label = Gtk.Label(label="Nenhuma pasta marcada")
        self.sel_count_label.add_css_class("heading")
        self.bottom_bar.pack_start(self.sel_count_label)

        self.clear_sel_btn = Gtk.Button(label="Limpar", visible=False)
        self.clear_sel_btn.add_css_class("flat")
        self.clear_sel_btn.connect("clicked", self._on_clear_selection)
        self.bottom_bar.pack_start(self.clear_sel_btn)

        self.map_now_btn = Gtk.Button(label="Mapear Agora", sensitive=False)
        self.map_now_btn.add_css_class("suggested-action")
        self.map_now_btn.connect("clicked", lambda _b: self._confirm_multi(map_now=True))
        self.bottom_bar.pack_end(self.map_now_btn)

        self.apply_sel_btn = Gtk.Button(label="Usar no Formulário", sensitive=False)
        self.apply_sel_btn.connect("clicked", lambda _b: self._confirm_multi(map_now=False))
        self.bottom_bar.pack_end(self.apply_sel_btn)

        toolbar_view.add_bottom_bar(self.bottom_bar)

        main_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            margin_top=12,
            margin_bottom=12,
            margin_start=16,
            margin_end=16,
        )

        # Barra de caminho atual + botão para usar a pasta aberta no momento
        self.current_bar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            visible=False,
        )
        self.path_badge = Gtk.Label(xalign=0.0, hexpand=True, ellipsize=3)
        self.path_badge.add_css_class("heading")
        self.use_current_btn = Gtk.Button(label="Usar Esta Pasta")
        self.use_current_btn.add_css_class("suggested-action")
        self.use_current_btn.connect("clicked", self._on_use_current)
        self.current_bar.append(self.path_badge)
        self.current_bar.append(self.use_current_btn)
        main_box.append(self.current_bar)

        self.stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            vexpand=True,
            hexpand=True,
        )

        # Tela de carregamento visível imediatamente
        loading_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=14,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        self.spinner = Gtk.Spinner(width_request=36, height_request=36)
        self.loading_label = Gtk.Label(
            label=f"Consultando pastas compartilhadas em {host}...",
            wrap=True,
        )
        loading_box.append(self.spinner)
        loading_box.append(self.loading_label)
        self.stack.add_named(loading_box, "loading")

        # Tela vazia / erro com botão direto para autenticar ou tentar novamente
        self.status_page = Adw.StatusPage(
            icon_name="folder-remote-symbolic",
            title="Nenhuma Pasta Encontrada",
        )
        status_actions = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            halign=Gtk.Align.CENTER,
        )
        login_retry_btn = Gtk.Button(label="Entrar com Usuário e Senha")
        login_retry_btn.add_css_class("suggested-action")
        login_retry_btn.add_css_class("pill")
        login_retry_btn.connect("clicked", self._on_manual_login_clicked)

        retry_btn = Gtk.Button(label="Tentar Novamente")
        retry_btn.add_css_class("pill")
        retry_btn.connect("clicked", lambda _b: self.load_folders())

        status_actions.append(login_retry_btn)
        status_actions.append(retry_btn)
        self.status_page.set_child(status_actions)
        self.stack.add_named(self.status_page, "status")

        # Lista de pastas encontradas
        scrolled = Gtk.ScrolledWindow(vexpand=True)
        list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        if self.allow_multi:
            bulk_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bulk_hint = Gtk.Label(
                label="Dica: marque as caixas para mapear várias pastas de uma vez",
                xalign=0.0,
                hexpand=True,
            )
            bulk_hint.add_css_class("dim-label")
            bulk_hint.add_css_class("caption")
            self.toggle_all_btn = Gtk.Button(label="Marcar Todas")
            self.toggle_all_btn.connect("clicked", self._on_toggle_all_visible)
            bulk_bar.append(bulk_hint)
            bulk_bar.append(self.toggle_all_btn)
            list_box.append(bulk_bar)

        self.folders_group = Adw.PreferencesGroup()
        list_box.append(self.folders_group)
        scrolled.set_child(list_box)
        self.stack.add_named(scrolled, "list")

        main_box.append(self.stack)
        toolbar_view.set_content(main_box)
        self.set_content(toolbar_view)

        self._refresh_selection_bar()
        self.load_folders()

    def _clear_rows(self) -> None:
        for r in self._rows:
            self.folders_group.remove(r)
        self._rows.clear()
        self._current_checkboxes.clear()

    def _refresh_selection_bar(self) -> None:
        if not self.allow_multi:
            return
        count = len(self.selected_paths)
        if count == 0:
            self.sel_count_label.set_label("Nenhuma pasta marcada")
            self.clear_sel_btn.set_visible(False)
            self.map_now_btn.set_label("Mapear Agora")
            self.map_now_btn.set_sensitive(False)
            self.apply_sel_btn.set_sensitive(False)
        else:
            plural = "pastas marcadas" if count > 1 else "pasta marcada"
            btn_plural = f"Mapear {count} Pastas Agora" if count > 1 else "Mapear 1 Pasta Agora"
            self.sel_count_label.set_label(f"{count} {plural}")
            self.clear_sel_btn.set_visible(True)
            self.map_now_btn.set_label(btn_plural)
            self.map_now_btn.set_sensitive(True)
            self.apply_sel_btn.set_sensitive(True)

        if hasattr(self, "toggle_all_btn") and self._current_checkboxes:
            all_checked = all(cb.get_active() for _, cb in self._current_checkboxes)
            self.toggle_all_btn.set_label("Desmarcar Todas" if all_checked else "Marcar Todas")

    def _on_toggle_all_visible(self, _btn: Gtk.Button) -> None:
        if not self._current_checkboxes:
            return
        should_check = not all(cb.get_active() for _, cb in self._current_checkboxes)
        self._updating_checks = True
        for path, cb in self._current_checkboxes:
            cb.set_active(should_check)
            if should_check:
                if path not in self.selected_paths:
                    self.selected_paths.append(path)
            else:
                if path in self.selected_paths:
                    self.selected_paths.remove(path)
        self._updating_checks = False
        self._refresh_selection_bar()

    def _on_clear_selection(self, _btn: Gtk.Button) -> None:
        self.selected_paths.clear()
        self._updating_checks = True
        for _, cb in self._current_checkboxes:
            cb.set_active(False)
        self._updating_checks = False
        self._refresh_selection_bar()

    def _confirm_multi(self, map_now: bool) -> None:
        if not self.selected_paths:
            return
        self.on_pick_multi(list(self.selected_paths), map_now)
        self.close()

    def _update_nav_header(self) -> None:
        has_sub = bool(self.current_subpath)
        self.back_btn.set_visible(has_sub)
        self.current_bar.set_visible(has_sub)
        if has_sub:
            self.path_badge.set_label(f"Pasta atual: /{self.current_subpath}")

    def _on_go_up(self, _btn: Gtk.Button) -> None:
        if "/" in self.current_subpath:
            self.current_subpath = self.current_subpath.rsplit("/", 1)[0]
        else:
            self.current_subpath = ""
        self.load_folders()

    def _on_use_current(self, _btn: Gtk.Button) -> None:
        if self.current_subpath:
            self.on_pick_single(self.current_subpath)
            self.close()

    def _on_manual_login_clicked(self, _btn: Gtk.Button) -> None:
        def on_prompt_done(res: tuple[str, str, str, bool] | None) -> None:
            if res is None:
                return
            u, p, d, _save = res
            self.anonymous = False
            self.username = u
            self.password = p
            self.domain = d
            self.on_credentials_updated(u, p, d)
            self.load_folders()

        show_credentials_prompt(
            self,
            f"Digite o usuário e a senha para acessar as pastas de {self.host}:",
            self.username,
            self.domain,
            self.protocol == "smb",
            on_prompt_done,
        )

    def load_folders(self) -> None:
        self._clear_rows()
        self._update_nav_header()
        self.refresh_btn.set_sensitive(False)
        self.auth_btn.set_sensitive(False)
        loc_desc = f"{self.host}/{self.current_subpath}" if self.current_subpath else self.host
        self.loading_label.set_label(f"Consultando pastas em {loc_desc}...")
        self.spinner.start()
        self.stack.set_visible_child_name("loading")

        def handle_need_pw(
            msg: str,
            def_user: str,
            def_dom: str,
            resume: Callable[[tuple[str, str, str] | None], None],
        ) -> None:
            def on_prompt_done(res: tuple[str, str, str, bool] | None) -> None:
                if res is None:
                    resume(None)
                    return
                u, p, d, _save = res
                self.anonymous = False
                self.username = u
                self.password = p
                self.domain = d
                self.on_credentials_updated(u, p, d)
                resume((u, p, d))

            show_credentials_prompt(
                self,
                msg,
                def_user or self.username,
                def_dom or self.domain,
                self.protocol == "smb",
                on_prompt_done,
            )

        def handle_question(msg: str, choices: list[str], resume: Callable[[int | None], None]) -> None:
            show_question_dialog(self, msg, choices, resume)

        def on_loaded(items: list[RemoteFolderItem], err: str | None) -> None:
            self.spinner.stop()
            self.refresh_btn.set_sensitive(True)
            self.auth_btn.set_sensitive(True)

            if err:
                self.status_page.set_icon_name("dialog-warning-symbolic")
                self.status_page.set_title("Não Foi Possível Listar as Pastas")
                self.status_page.set_description(err)
                self.stack.set_visible_child_name("status")
                return

            if not items:
                if self.current_subpath:
                    self.status_page.set_icon_name("folder-open-symbolic")
                    self.status_page.set_title("Esta Pasta Não Possui Subpastas")
                    self.status_page.set_description(
                        f"Clique em 'Usar Esta Pasta' acima para mapear '/{self.current_subpath}'."
                    )
                else:
                    self.status_page.set_icon_name("folder-remote-symbolic")
                    self.status_page.set_title("Nenhuma Pasta Visível")
                    self.status_page.set_description(
                        "Se o servidor exigir login para exibir pastas privadas, clique em 'Entrar com Usuário e Senha'."
                    )
                self.stack.set_visible_child_name("status")
                return

            if self.current_subpath:
                self.folders_group.set_title(f"Subpastas dentro de /{self.current_subpath}")
            else:
                self.folders_group.set_title(f"Pastas compartilhadas em {self.host}")
            self.folders_group.set_description(
                "Marque várias pastas para mapear em lote ou clique em 'Selecionar' para uma única pasta"
                if self.allow_multi
                else "Clique em 'Selecionar' para escolher a pasta ou na seta para ver subpastas"
            )

            for item in items:
                row = Adw.ActionRow(
                    title=html.escape(item.name),
                    subtitle=html.escape(item.comment) if item.comment else "",
                    activatable=True,
                )

                if self.allow_multi:
                    check_btn = Gtk.CheckButton(
                        active=item.full_path in self.selected_paths,
                        valign=Gtk.Align.CENTER,
                    )
                    check_btn.connect("toggled", self._make_check_cb(item.full_path))
                    row.add_prefix(check_btn)
                    row.set_activatable_widget(check_btn)
                    self._current_checkboxes.append((item.full_path, check_btn))
                else:
                    row.connect("activated", self._make_pick_cb(item.full_path))

                icon = "emblem-system-symbolic" if item.is_admin_share else "folder-remote-symbolic"
                row.add_prefix(Gtk.Image.new_from_icon_name(icon))

                actions = Gtk.Box(
                    orientation=Gtk.Orientation.HORIZONTAL,
                    spacing=6,
                    valign=Gtk.Align.CENTER,
                )

                open_sub_btn = Gtk.Button(
                    icon_name="go-next-symbolic",
                    tooltip_text=f"Ver subpastas dentro de {item.name}",
                )
                open_sub_btn.connect("clicked", self._make_enter_cb(item.full_path))

                pick_btn = Gtk.Button(label="Selecionar")
                if not self.allow_multi:
                    pick_btn.add_css_class("suggested-action")
                pick_btn.connect("clicked", self._make_pick_cb(item.full_path))

                actions.append(open_sub_btn)
                actions.append(pick_btn)
                row.add_suffix(actions)
                self.folders_group.add(row)
                self._rows.append(row)

            self._refresh_selection_bar()
            self.stack.set_visible_child_name("list")

        list_remote_folders_async(
            protocol=self.protocol,
            host=self.host,
            port=self.port,
            subpath=self.current_subpath,
            username=self.username,
            password=self.password,
            domain=self.domain,
            anonymous=self.anonymous,
            on_done=on_loaded,
            on_need_password=handle_need_pw,
            on_ask_question=handle_question,
        )

    def _make_check_cb(self, target_subpath: str) -> Callable[[Gtk.CheckButton], None]:
        def _cb(btn: Gtk.CheckButton) -> None:
            if self._updating_checks:
                return
            if btn.get_active():
                if target_subpath not in self.selected_paths:
                    self.selected_paths.append(target_subpath)
            else:
                if target_subpath in self.selected_paths:
                    self.selected_paths.remove(target_subpath)
            self._refresh_selection_bar()

        return _cb

    def _make_enter_cb(self, target_subpath: str) -> Callable[..., None]:
        def _cb(*_args: object) -> None:
            self.current_subpath = target_subpath
            self.load_folders()

        return _cb

    def _make_pick_cb(self, target_subpath: str) -> Callable[..., None]:
        def _cb(*_args: object) -> None:
            self.on_pick_single(target_subpath)
            self.close()

        return _cb


class ShareEditorDialog(Adw.Window):
    """Assistente gráfico para criar ou editar uma ou várias pastas mapeadas na rede."""

    def __init__(
        self,
        parent: Gtk.Window,
        storage: StorageManager,
        on_saved: Callable[[list[ShareConfig], str, bool], None],
        existing: ShareConfig | None = None,
        prefill_host: DiscoveredHost | None = None,
        prefill_proto: str | None = None,
    ) -> None:
        is_edit = existing is not None
        super().__init__(
            transient_for=parent,
            modal=True,
            title="Editar Pasta de Rede" if is_edit else "Mapear Pastas de Rede",
            default_width=580,
            default_height=670,
        )
        self.is_edit = is_edit
        self.storage = storage
        self.on_saved = on_saved
        self.share_id = existing.id if existing else ShareConfig().id
        self._name_manually_edited = bool(existing and existing.name)
        self._multi_paths: list[str] = []
        self._updating_path_entry = False

        toolbar_view = Adw.ToolbarView()
        header = Adw.HeaderBar()

        cancel_btn = Gtk.Button(label="Cancelar")
        cancel_btn.connect("clicked", lambda _b: self.close())
        header.pack_start(cancel_btn)

        self.save_btn = Gtk.Button(label="Salvar" if is_edit else "Salvar e Conectar")
        self.save_btn.add_css_class("suggested-action")
        self.save_btn.connect("clicked", self._on_save_clicked)
        header.pack_end(self.save_btn)

        toolbar_view.add_top_bar(header)

        scrolled = Gtk.ScrolledWindow(vexpand=True)
        content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            margin_top=14,
            margin_bottom=20,
            margin_start=18,
            margin_end=18,
        )

        # Grupo 0: Colagem rápida de caminho estilo Windows ou link
        quick_group = Adw.PreferencesGroup(
            title="Preenchimento Rápido (Opcional)",
            description="Tem um caminho pronto do Windows ou link WebDAV? Cole abaixo para preencher tudo",
        )
        self.quick_row = Adw.EntryRow(
            title="Ex: \\\\192.168.1.10\\Documentos ou sftp://192.168.1.20/home",
        )
        parse_btn = Gtk.Button(label="Aplicar", valign=Gtk.Align.CENTER)
        parse_btn.connect("clicked", self._on_apply_quick_path)
        self.quick_row.add_suffix(parse_btn)
        self.quick_row.connect("entry-activated", self._on_apply_quick_path)
        quick_group.add(self.quick_row)
        content.append(quick_group)

        # Grupo 1: Endereço e Servidor
        server_group = Adw.PreferencesGroup(title="Onde está a pasta compartilhada?")

        proto_names = Gtk.StringList.new([p["label"] for p in PROTOCOLS])
        self.proto_row = Adw.ComboRow(
            title="Tipo de Servidor",
            model=proto_names,
        )
        self.proto_row.connect("notify::selected", self._on_protocol_changed)
        server_group.add(self.proto_row)

        self.host_row = Adw.EntryRow(title="Endereço IP ou Nome do Servidor")
        scan_btn = Gtk.Button(
            valign=Gtk.Align.CENTER,
            tooltip_text="Descobrir computadores e servidores automaticamente",
            child=Adw.ButtonContent(
                icon_name="network-wired-symbolic",
                label="Procurar",
            ),
        )
        scan_btn.connect("clicked", self._open_scanner)
        self.host_row.add_suffix(scan_btn)
        self.host_row.connect("changed", self._on_address_changed)
        server_group.add(self.host_row)

        self.path_row = Adw.EntryRow(title="Pasta Compartilhada")
        self.browse_shares_btn = Gtk.Button(
            label="Listar Pastas",
            valign=Gtk.Align.CENTER,
            tooltip_text="Consultar e selecionar uma ou várias pastas compartilhadas neste servidor",
        )
        self.browse_shares_btn.connect("clicked", self._on_browse_smb_shares)
        self.path_row.add_suffix(self.browse_shares_btn)
        self.path_row.connect("changed", self._on_address_changed)
        server_group.add(self.path_row)

        self.multi_summary_row = Adw.ActionRow(
            title="Múltiplas pastas selecionadas",
            visible=False,
        )
        self.multi_summary_row.add_prefix(Gtk.Image.new_from_icon_name("folder-remote-symbolic"))
        clear_multi_btn = Gtk.Button(label="Limpar Lote", valign=Gtk.Align.CENTER)
        clear_multi_btn.connect("clicked", lambda _b: self._set_multi_paths([]))
        self.multi_summary_row.add_suffix(clear_multi_btn)
        server_group.add(self.multi_summary_row)

        self.name_row = Adw.EntryRow(title="Nome da Pasta no seu Computador")
        self.name_row.connect("changed", self._on_name_edited)
        server_group.add(self.name_row)

        content.append(server_group)

        # Grupo 2: Credenciais
        auth_group = Adw.PreferencesGroup(
            title="Acesso e Credenciais",
            description="A senha é protegida no Chaveiro do Sistema (GNOME Keyring)",
        )
        self.anon_row = Adw.SwitchRow(
            title="Pasta pública (sem usuário e senha)",
            subtitle="Conectar como convidado / anônimo",
            active=False,
        )
        self.anon_row.connect("notify::active", self._update_field_visibility)
        auth_group.add(self.anon_row)

        self.user_row = Adw.EntryRow(title="Usuário")
        auth_group.add(self.user_row)

        self.pass_row = Adw.PasswordEntryRow(title="Senha")
        auth_group.add(self.pass_row)

        self.adv_expander = Adw.ExpanderRow(
            title="Opções Avançadas",
            subtitle="Grupo de trabalho (Domínio) e porta personalizada",
        )
        self.domain_row = Adw.EntryRow(title="Domínio / Grupo de Trabalho", text="WORKGROUP")
        self.port_row = Adw.EntryRow(title="Porta Personalizada (deixe vazio para padrão)")
        self.adv_expander.add_row(self.domain_row)
        self.adv_expander.add_row(self.port_row)
        auth_group.add(self.adv_expander)

        content.append(auth_group)

        # Grupo 3: Opções de Integração no Linux
        integ_group = Adw.PreferencesGroup(title="Como mapear no seu Linux")
        self.shortcut_switch = Adw.SwitchRow(
            title="Criar atalho na pasta 'Pastas de Rede'",
            subtitle="Permite abrir os arquivos da rede em qualquer programa instalado",
            active=True,
        )
        self.bookmark_switch = Adw.SwitchRow(
            title="Criar marcador fixo extra nos Favoritos (opcional)",
            subtitle="Deixe desativado para não duplicar (pastas conectadas já aparecem na barra lateral)",
            active=False,
        )
        self.autoconnect_switch = Adw.SwitchRow(
            title="Reconectar automaticamente ao ligar o computador",
            subtitle="Restaura o mapeamento assim que você entra no sistema",
            active=True,
        )
        integ_group.add(self.shortcut_switch)
        integ_group.add(self.bookmark_switch)
        integ_group.add(self.autoconnect_switch)
        content.append(integ_group)

        # Barra de Teste de Conexão e Feedback Visual
        test_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.test_btn = Gtk.Button(label="Testar Conexão Agora")
        self.test_btn.connect("clicked", self._on_test_connection)
        self.test_spinner = Gtk.Spinner(visible=False)
        btn_row.append(self.test_btn)
        btn_row.append(self.test_spinner)
        test_box.append(btn_row)

        self.feedback_label = Gtk.Label(wrap=True, xalign=0.0, visible=False)
        test_box.append(self.feedback_label)
        content.append(test_box)

        scrolled.set_child(content)
        toolbar_view.set_content(scrolled)
        self.editor_toast_overlay = Adw.ToastOverlay()
        self.editor_toast_overlay.set_child(toolbar_view)
        self.set_content(self.editor_toast_overlay)

        # Carrega dados existentes ou pré-preenchidos pelo scanner
        if existing:
            self._populate_from_share(existing)
        elif prefill_host:
            self._apply_discovered_host(prefill_host, prefill_proto or (prefill_host.protocols[0] if prefill_host.protocols else "smb"))
        else:
            self._update_field_visibility()

    def _set_feedback(self, text: str, kind: str = "info") -> None:
        for cls in ("status-box-ok", "status-box-err", "status-box-info"):
            self.feedback_label.remove_css_class(cls)
        css_map = {
            "ok": "status-box-ok",
            "err": "status-box-err",
            "info": "status-box-info",
        }
        self.feedback_label.add_css_class(css_map.get(kind, "status-box-info"))
        self.feedback_label.set_label(text)
        self.feedback_label.set_visible(True)

    def _selected_protocol_id(self) -> str:
        idx = self.proto_row.get_selected()
        if 0 <= idx < len(PROTOCOLS):
            return PROTOCOLS[idx]["id"]
        return "smb"

    def _select_protocol_by_id(self, proto_id: str) -> None:
        for idx, p in enumerate(PROTOCOLS):
            if p["id"] == proto_id:
                self.proto_row.set_selected(idx)
                return

    def _populate_from_share(self, share: ShareConfig) -> None:
        self._select_protocol_by_id(share.protocol)
        self.host_row.set_text(share.host)
        self.path_row.set_text(share.remote_path)
        self.name_row.set_text(share.name)
        self._name_manually_edited = True
        self.anon_row.set_active(share.anonymous)
        self.user_row.set_text(share.username)
        self.pass_row.set_text(self.storage.get_password(share.id))
        self.domain_row.set_text(share.domain or "WORKGROUP")
        self.port_row.set_text(str(share.port) if share.port else "")
        self.shortcut_switch.set_active(share.create_local_shortcut)
        self.bookmark_switch.set_active(share.add_bookmark)
        self.autoconnect_switch.set_active(share.auto_connect)
        self._update_field_visibility()

    def _apply_discovered_host(self, host: DiscoveredHost, proto: str) -> None:
        self._select_protocol_by_id(proto)
        self.host_row.set_text(host.ip)
        if host.workgroup:
            self.domain_row.set_text(host.workgroup)
        if not self.name_row.get_text().strip():
            self.name_row.set_text(host.host or host.ip)
            self._name_manually_edited = False
        self._update_field_visibility()

    def _on_apply_quick_path(self, *_args: object) -> None:
        raw = self.quick_row.get_text().strip()
        if not raw:
            return
        parsed = parse_any_network_path(raw)
        if not parsed:
            self._set_feedback(
                "Formato não reconhecido. Exemplo válido: \\\\192.168.1.10\\Publico ou sftp://192.168.1.20/pasta",
                "err",
            )
            return
        self._select_protocol_by_id(parsed["protocol"])
        self.host_row.set_text(parsed["host"])
        self.path_row.set_text(parsed["remote_path"])
        if parsed["port"]:
            self.port_row.set_text(str(parsed["port"]))
        if parsed["username"]:
            self.anon_row.set_active(False)
            self.user_row.set_text(parsed["username"])
        if parsed["domain"]:
            self.domain_row.set_text(parsed["domain"])
        if parsed["suggested_name"]:
            self.name_row.set_text(parsed["suggested_name"])
            self._name_manually_edited = True
        self._set_feedback("Campos preenchidos automaticamente a partir do endereço informado!", "ok")

    def _on_protocol_changed(self, *_args: object) -> None:
        self._update_field_visibility()

    def _update_field_visibility(self, *_args: object) -> None:
        proto_id = self._selected_protocol_id()
        info = get_protocol_info(proto_id)

        self.proto_row.set_subtitle(info["description"])
        self.path_row.set_title(
            f"Pasta Compartilhada ({info['path_placeholder']})"
            if info["needs_share"]
            else f"Caminho no Servidor ({info['path_placeholder']})"
        )
        self.browse_shares_btn.set_visible(True)

        supports_anon = info["supports_anonymous"]
        self.anon_row.set_visible(supports_anon)
        if not supports_anon:
            self.anon_row.set_active(False)

        is_anon = self.anon_row.get_active() and supports_anon
        self.user_row.set_visible(not is_anon)
        self.pass_row.set_visible(not is_anon)
        self.domain_row.set_visible(info["supports_domain"])

    def _set_multi_paths(self, paths: list[str]) -> None:
        cleaned = list(dict.fromkeys(p.strip().replace("\\", "/").strip("/") for p in paths if p.strip()))
        if len(cleaned) <= 1:
            self._multi_paths = []
            self.multi_summary_row.set_visible(False)
            self.path_row.set_editable(True)
            self.name_row.set_visible(True)
            self.save_btn.set_label("Salvar" if self.is_edit else "Salvar e Conectar")
            if len(cleaned) == 1:
                self._updating_path_entry = True
                self.path_row.set_text(cleaned[0])
                self._updating_path_entry = False
                host_clean = self.host_row.get_text().strip()
                last_seg = cleaned[0].split("/")[-1]
                if not self._name_manually_edited or not self.name_row.get_text().strip():
                    self.name_row.set_text(f"{last_seg} ({host_clean})" if host_clean else last_seg)
            return

        self._multi_paths = cleaned
        qtd = len(cleaned)
        self._updating_path_entry = True
        self.path_row.set_text("; ".join(cleaned))
        self._updating_path_entry = False
        self.multi_summary_row.set_title(f"{qtd} pastas selecionadas para mapear de uma vez")
        self.multi_summary_row.set_subtitle(html.escape(", ".join(cleaned)))
        self.multi_summary_row.set_visible(True)
        self.name_row.set_visible(False)
        self.save_btn.set_label(f"Mapear {qtd} Pastas")

    def _on_name_edited(self, _entry: Adw.EntryRow) -> None:
        if self.name_row.has_focus():
            self._name_manually_edited = bool(self.name_row.get_text().strip())

    def _on_address_changed(self, entry: Adw.EntryRow) -> None:
        if self._updating_path_entry:
            return
        if entry is self.path_row and self._multi_paths:
            # Se o usuário editar manualmente o texto, sincroniza com a lista separada por ';'
            parts = [p.strip().replace("\\", "/").strip("/") for p in self.path_row.get_text().split(";") if p.strip()]
            if len(parts) <= 1:
                self._multi_paths = []
                self.multi_summary_row.set_visible(False)
                self.name_row.set_visible(True)
                self.save_btn.set_label("Salvar" if self.is_edit else "Salvar e Conectar")
            else:
                self._multi_paths = parts
                self.multi_summary_row.set_title(f"{len(parts)} pastas para mapear de uma vez")
                self.multi_summary_row.set_subtitle(html.escape(", ".join(parts)))
                self.save_btn.set_label(f"Mapear {len(parts)} Pastas")
                return

        # Se o usuário colou um caminho completo (ex: \\192.168.1.10\Publico) direto no campo Servidor, interpreta!
        host_val = self.host_row.get_text().strip()
        if host_val.startswith("\\") or "://" in host_val:
            parsed = parse_any_network_path(host_val)
            if parsed:
                self._select_protocol_by_id(parsed["protocol"])
                self.host_row.set_text(parsed["host"])
                if parsed["remote_path"] and not self.path_row.get_text().strip():
                    self.path_row.set_text(parsed["remote_path"])
                if parsed["username"] and not self.user_row.get_text().strip():
                    self.user_row.set_text(parsed["username"])

        raw_path_text = self.path_row.get_text().strip()
        if not self.is_edit and ";" in raw_path_text:
            semi_parts = [p.strip().replace("\\", "/").strip("/") for p in raw_path_text.split(";") if p.strip()]
            if len(semi_parts) >= 2:
                self.name_row.set_visible(False)
                self.save_btn.set_label(f"Mapear {len(semi_parts)} Pastas")
                return

        self.name_row.set_visible(True)
        self.save_btn.set_label("Salvar" if self.is_edit else "Salvar e Conectar")

        if not self._name_manually_edited:
            path_clean = raw_path_text.replace("\\", "/").strip("/")
            host_clean = self.host_row.get_text().strip()
            if path_clean:
                last_part = path_clean.split("/")[-1]
                suggestion = f"{last_part} ({host_clean})" if host_clean else last_part
            else:
                suggestion = host_clean
            self.name_row.set_text(suggestion)

    def _open_scanner(self, _btn: Gtk.Button) -> None:
        dlg = NetworkScannerDialog(self, on_select_host=self._apply_discovered_host)
        dlg.present()

    def _show_editor_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(4)
        self.editor_toast_overlay.add_toast(toast)

    def _on_browse_smb_shares(self, _btn: Gtk.Button) -> None:
        raw_host = self.host_row.get_text().strip()
        clean_host, extracted_sub = clean_host_input(raw_host)
        if not clean_host:
            msg = "Digite ou procure primeiro o IP/nome do servidor acima para listar suas pastas."
            self._show_editor_toast(msg)
            self._set_feedback(msg, "err")
            self.host_row.grab_focus()
            return

        if clean_host != raw_host:
            self.host_row.set_text(clean_host)
        if extracted_sub and not self.path_row.get_text().strip():
            self.path_row.set_text(extracted_sub)

        port_val = 0
        raw_port = self.port_row.get_text().strip()
        if raw_port.isdigit():
            port_val = int(raw_port)

        def on_creds_updated(u: str, p: str, d: str) -> None:
            self.anon_row.set_active(False)
            self.user_row.set_text(u)
            self.pass_row.set_text(p)
            if d:
                self.domain_row.set_text(d)

        def on_picked_single(folder_path: str) -> None:
            self._set_multi_paths([folder_path])
            self._show_editor_toast(f"Pasta '{folder_path}' selecionada!")

        def on_picked_multi(folder_paths: list[str], map_now: bool) -> None:
            self._set_multi_paths(folder_paths)
            if map_now:
                self._on_save_clicked(None)
            else:
                qtd = len(folder_paths)
                plural = "pastas selecionadas" if qtd > 1 else "pasta selecionada"
                self._show_editor_toast(f"{qtd} {plural}!")

        current_preselected = (
            list(self._multi_paths)
            if self._multi_paths
            else [
                p.strip().replace("\\", "/").strip("/")
                for p in self.path_row.get_text().split(";")
                if p.strip()
            ]
        )

        picker = RemoteFolderPickerDialog(
            parent=self,
            protocol=self._selected_protocol_id(),
            host=clean_host,
            port=port_val,
            initial_subpath="",
            username=self.user_row.get_text().strip(),
            password=self.pass_row.get_text(),
            domain=self.domain_row.get_text().strip() or "WORKGROUP",
            anonymous=self.anon_row.get_active(),
            allow_multi=not self.is_edit,
            preselected_paths=current_preselected if not self.is_edit else [],
            on_pick_single=on_picked_single,
            on_pick_multi=on_picked_multi,
            on_credentials_updated=on_creds_updated,
        )
        picker.present()

    def _build_configs_from_inputs(self) -> tuple[list[ShareConfig] | None, str | None]:
        proto = self._selected_protocol_id()
        info = get_protocol_info(proto)
        host = self.host_row.get_text().strip()

        if not host:
            return None, "Informe o endereço IP ou nome do servidor."

        port_val = 0
        raw_port = self.port_row.get_text().strip()
        if raw_port:
            try:
                port_val = int(raw_port)
                if not (1 <= port_val <= 65535):
                    raise ValueError
            except ValueError:
                return None, "A porta personalizada deve ser um número entre 1 e 65535."

        if not self.is_edit and self._multi_paths:
            paths = list(self._multi_paths)
        elif not self.is_edit and ";" in self.path_row.get_text():
            paths = [
                p.strip().replace("\\", "/").strip("/")
                for p in self.path_row.get_text().split(";")
                if p.strip()
            ]
        else:
            single_p = self.path_row.get_text().strip().replace("\\", "/").strip("/")
            paths = [single_p] if single_p else []

        if info["needs_share"] and not paths:
            return None, "Informe ao menos uma pasta compartilhada (ou clique em 'Listar Pastas')."

        if not paths:
            paths = [""]

        is_anon = self.anon_row.get_active() and info["supports_anonymous"]
        username_val = "" if is_anon else self.user_row.get_text().strip()
        domain_val = self.domain_row.get_text().strip() or "WORKGROUP"

        configs: list[ShareConfig] = []
        multi_mode = len(paths) > 1

        for idx, r_path in enumerate(paths):
            if multi_mode:
                last_seg = r_path.split("/")[-1] if r_path else host
                disp_name = f"{last_seg} ({host})" if r_path else host
                cfg_id = ShareConfig().id
            else:
                typed_name = self.name_row.get_text().strip()
                last_seg = r_path.split("/")[-1] if r_path else host
                disp_name = typed_name or (f"{last_seg} ({host})" if r_path else host)
                cfg_id = self.share_id if idx == 0 else ShareConfig().id

            configs.append(
                ShareConfig(
                    id=cfg_id,
                    name=disp_name,
                    protocol=proto,
                    host=host,
                    port=port_val,
                    remote_path=r_path,
                    username=username_val,
                    domain=domain_val,
                    anonymous=is_anon,
                    auto_connect=self.autoconnect_switch.get_active(),
                    add_bookmark=self.bookmark_switch.get_active(),
                    create_local_shortcut=self.shortcut_switch.get_active(),
                )
            )

        return configs, None

    def _on_test_connection(self, _btn: Gtk.Button) -> None:
        cfgs, validation_err = self._build_configs_from_inputs()
        if not cfgs:
            self._set_feedback(validation_err or "Verifique os campos.", "err")
            return
        cfg = cfgs[0]

        self.test_btn.set_sensitive(False)
        self.save_btn.set_sensitive(False)
        self.test_spinner.set_visible(True)
        self.test_spinner.start()
        self._set_feedback(f"Testando conexão com {cfg.display_address()}...", "info")

        def handle_question(msg: str, choices: list[str], resume: Callable[[int | None], None]) -> None:
            show_question_dialog(self, msg, choices, resume)

        def handle_need_pw(
            msg: str,
            def_user: str,
            def_dom: str,
            resume: Callable[[tuple[str, str, str] | None], None],
        ) -> None:
            def on_prompt_done(res: tuple[str, str, str, bool] | None) -> None:
                if res is None:
                    resume(None)
                    return
                u, p, d, _save = res
                self.anon_row.set_active(False)
                self.user_row.set_text(u)
                self.pass_row.set_text(p)
                self.domain_row.set_text(d)
                resume((u, p, d))

            show_credentials_prompt(self, msg, def_user, def_dom, cfg.protocol == "smb", on_prompt_done)

        def on_test_done(ok: bool, msg: str) -> None:
            self.test_btn.set_sensitive(True)
            self.save_btn.set_sensitive(True)
            self.test_spinner.stop()
            self.test_spinner.set_visible(False)
            if ok:
                self._set_feedback("Conexão testada com sucesso! Clique em 'Salvar e Conectar' para concluir.", "ok")
            else:
                self._set_feedback(msg, "err")

        mount_share_async(
            share=cfg,
            password=self.pass_row.get_text(),
            local_mount_dir=self.storage.settings["local_mount_dir"],
            on_done=on_test_done,
            on_ask_question=handle_question,
            on_need_password=handle_need_pw,
            persist_artifacts=False,
        )

    def _on_save_clicked(self, _btn: Gtk.Button | None) -> None:
        cfgs, validation_err = self._build_configs_from_inputs()
        if not cfgs:
            self._set_feedback(validation_err or "Verifique os campos obrigatórios.", "err")
            return

        password = "" if cfgs[0].anonymous else self.pass_row.get_text()
        self.on_saved(cfgs, password, True)
        self.close()


class PreferencesWindow(Adw.PreferencesWindow):
    """Janela gráfica de configurações gerais e desinstalação do Rede Fácil."""

    def __init__(
        self,
        parent: Gtk.Window,
        app: Adw.Application,
        storage: StorageManager,
        on_changed: Callable[[], None],
        on_toast: Callable[[str], None],
    ) -> None:
        super().__init__(
            transient_for=parent,
            modal=True,
            title="Configurações — Rede Fácil",
            default_width=540,
            default_height=520,
            search_enabled=False,
        )
        self.app = app
        self.storage = storage
        self.on_changed = on_changed
        self.on_toast = on_toast

        page = Adw.PreferencesPage()

        folder_group = Adw.PreferencesGroup(
            title="Pasta Local de Mapeamentos",
            description="Onde os atalhos das suas pastas de rede ficam acessíveis para todos os programas",
        )
        self.dir_row = Adw.ActionRow(
            title="Pasta no seu Computador",
            subtitle=html.escape(self.storage.settings["local_mount_dir"]),
        )
        choose_dir_btn = Gtk.Button(label="Escolher Pasta...", valign=Gtk.Align.CENTER)
        choose_dir_btn.connect("clicked", self._on_pick_folder)
        self.dir_row.add_suffix(choose_dir_btn)
        folder_group.add(self.dir_row)
        page.add(folder_group)

        behavior_group = Adw.PreferencesGroup(title="Inicialização e Comportamento")
        self.autostart_row = Adw.SwitchRow(
            title="Iniciar reconexão automática ao ligar o computador",
            subtitle="Conecta em segundo plano todas as pastas marcadas para reconexão automática",
            active=bool(self.storage.settings.get("autostart_enabled", True)),
        )
        self.autostart_row.connect("notify::active", self._on_autostart_toggled)

        self.open_after_row = Adw.SwitchRow(
            title="Abrir gerenciador de arquivos ao conectar manualmente",
            subtitle="Exibe os arquivos imediatamente quando você clica em 'Conectar'",
            active=bool(self.storage.settings.get("open_after_connect", False)),
        )
        self.open_after_row.connect("notify::active", self._on_open_after_toggled)

        behavior_group.add(self.autostart_row)
        behavior_group.add(self.open_after_row)
        page.add(behavior_group)

        system_group = Adw.PreferencesGroup(title="Integração com o Sistema")
        menu_row = Adw.ActionRow(
            title="Atalho no Menu de Aplicativos",
            subtitle="Adiciona ou atualiza o ícone do Rede Fácil no Menu Iniciar do Linux",
        )
        install_menu_btn = Gtk.Button(label="Adicionar ao Menu", valign=Gtk.Align.CENTER)
        install_menu_btn.connect("clicked", self._on_install_menu)
        menu_row.add_suffix(install_menu_btn)
        system_group.add(menu_row)

        dedup_row = Adw.ActionRow(
            title="Limpar Duplicados da Barra Lateral",
            subtitle="Remove atalhos repetidos nos Favoritos do aplicativo Arquivos (Nautilus)",
        )
        dedup_btn = Gtk.Button(label="Limpar Agora", valign=Gtk.Align.CENTER)
        dedup_btn.connect("clicked", self._on_clean_duplicates)
        dedup_row.add_suffix(dedup_btn)
        system_group.add(dedup_row)
        page.add(system_group)

        uninstall_group = Adw.PreferencesGroup(
            title="Desinstalação",
            description="Remova o programa, atalhos do menu e mapeamentos quando não precisar mais",
        )
        uninstall_row = Adw.ActionRow(
            title="Desinstalar Rede Fácil",
            subtitle="Remove o aplicativo do computador sem usar linha de comando",
        )
        uninstall_btn = Gtk.Button(label="Desinstalar...", valign=Gtk.Align.CENTER)
        uninstall_btn.add_css_class("destructive-action")
        uninstall_btn.connect("clicked", self._on_open_uninstaller)
        uninstall_row.add_suffix(uninstall_btn)
        uninstall_group.add(uninstall_row)
        page.add(uninstall_group)

        self.add(page)

    def _on_pick_folder(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog.new()
        dialog.set_title("Escolher Pasta para Atalhos de Rede")
        current = Path(self.storage.settings["local_mount_dir"]).expanduser()
        if current.exists():
            dialog.set_initial_folder(Gio.File.new_for_path(str(current)))

        def on_selected(dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                folder = dlg.select_folder_finish(res)
                if folder:
                    new_path = folder.get_path()
                    if new_path:
                        self.storage.settings["local_mount_dir"] = new_path
                        self.storage.save()
                        self.dir_row.set_subtitle(html.escape(new_path))
                        self.on_changed()
            except GLib.Error:
                pass

        dialog.select_folder(self, None, on_selected)

    def _on_autostart_toggled(self, row: Adw.SwitchRow, _pspec: object) -> None:
        active = row.get_active()
        self.storage.settings["autostart_enabled"] = active
        self.storage.save()
        sync_autostart_entry(active)
        self.on_changed()

    def _on_open_after_toggled(self, row: Adw.SwitchRow, _pspec: object) -> None:
        self.storage.settings["open_after_connect"] = row.get_active()
        self.storage.save()

    def _on_install_menu(self, _btn: Gtk.Button) -> None:
        ok, msg = install_user_menu_shortcut(get_bundled_icon_path())
        self.on_toast(msg)
        if ok:
            self.on_changed()

    def _on_clean_duplicates(self, _btn: Gtk.Button) -> None:
        for s in self.storage.shares:
            s.add_bookmark = False
        self.storage.save()
        removed = cleanup_duplicate_gtk_bookmarks(self.storage.shares, force_remove_all_network_shares=True)
        if removed > 0:
            self.on_toast(f"{removed} atalhos duplicados removidos da barra lateral!")
        else:
            self.on_toast("A barra lateral já está limpa (sem duplicados).")
        self.on_changed()

    def _on_open_uninstaller(self, _btn: Gtk.Button) -> None:
        win = UninstallWindow(app=self.app, storage=self.storage, parent=self)
        win.present()


class MainWindow(Adw.ApplicationWindow):
    """Janela principal do Rede Fácil."""

    def __init__(self, app: Adw.Application, storage: StorageManager) -> None:
        super().__init__(
            application=app,
            title=APP_NAME,
            default_width=760,
            default_height=560,
        )
        self.storage = storage
        self._busy_shares: set[str] = set()
        self._rows: list[Gtk.Widget] = []

        # Monitora montagens do sistema em tempo real (ex: se usuário ejetar pelo Nautilus)
        self.volume_monitor = Gio.VolumeMonitor.get()
        self.volume_monitor.connect("mount-added", lambda *_a: self.refresh_list())
        self.volume_monitor.connect("mount-removed", lambda *_a: self.refresh_list())

        self.toast_overlay = Adw.ToastOverlay()
        toolbar_view = Adw.ToolbarView()

        # Barra superior
        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.WindowTitle.new(APP_NAME, "Mapeador de Pastas na Rede")
        )

        add_btn = Gtk.Button(
            tooltip_text="Mapear nova pasta de rede",
        )
        add_btn_content = Adw.ButtonContent(
            icon_name="list-add-symbolic",
            label="Nova Pasta",
        )
        add_btn.set_child(add_btn_content)
        add_btn.add_css_class("suggested-action")
        add_btn.connect("clicked", lambda _b: self.open_editor())
        header.pack_start(add_btn)

        scan_btn = Gtk.Button(
            tooltip_text="Procurar computadores e servidores na rede local",
        )
        scan_btn.set_child(
            Adw.ButtonContent(
                icon_name="network-wired-symbolic",
                label="Buscar na Rede",
            )
        )
        scan_btn.connect("clicked", lambda _b: self.open_scanner())
        header.pack_start(scan_btn)

        # Menu principal no canto superior direito (inclui Desinstalar Programa)
        self._register_window_actions()
        main_menu = Gio.Menu.new()
        sec_actions = Gio.Menu.new()
        sec_actions.append("Conectar Todas as Pastas", "win.connect_all")
        sec_actions.append("Desconectar Todas as Pastas", "win.disconnect_all")
        sec_actions.append("Abrir Pasta 'Pastas de Rede'", "win.open_base")
        sec_actions.append("Limpar Duplicados da Barra Lateral", "win.clean_duplicates")
        main_menu.append_section(None, sec_actions)

        sec_sys = Gio.Menu.new()
        sec_sys.append("Configurações...", "win.preferences")
        sec_sys.append("Sobre o Rede Fácil", "win.about")
        sec_sys.append("Desinstalar Rede Fácil...", "win.uninstall")
        main_menu.append_section(None, sec_sys)

        menu_btn = Gtk.MenuButton(
            icon_name="open-menu-symbolic",
            menu_model=main_menu,
            tooltip_text="Menu e Desinstalação",
        )
        header.pack_end(menu_btn)

        prefs_btn = Gtk.Button(
            icon_name="emblem-system-symbolic",
            tooltip_text="Configurações",
        )
        prefs_btn.connect("clicked", lambda _b: self.open_preferences())
        header.pack_end(prefs_btn)

        open_base_btn = Gtk.Button(
            icon_name="folder-open-symbolic",
            tooltip_text="Abrir pasta local 'Pastas de Rede'",
        )
        open_base_btn.connect("clicked", self._on_open_base_folder)
        header.pack_end(open_base_btn)

        reconnect_all_btn = Gtk.Button(
            icon_name="view-refresh-symbolic",
            tooltip_text="Conectar todas as pastas salvas",
        )
        reconnect_all_btn.connect("clicked", lambda _b: self.connect_all_shares())
        header.pack_end(reconnect_all_btn)

        toolbar_view.add_top_bar(header)

        # Conteúdo principal com Banner opcional de instalação no menu
        outer_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        self.menu_banner = Adw.Banner(
            title="Deseja adicionar o Rede Fácil ao Menu Iniciar do seu sistema?",
            button_label="Fixar no Menu",
        )
        self.menu_banner.connect("button-clicked", self._on_banner_install_menu)
        outer_box.append(self.menu_banner)

        self.stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            vexpand=True,
            hexpand=True,
        )

        # Página vazia amigável
        empty_status = Adw.StatusPage(
            icon_name="folder-remote-symbolic",
            title="Mapeie Suas Pastas de Rede com Um Clique",
            description=(
                "Acesse pastas compartilhadas do Windows, servidores Samba, storages NAS,\n"
                "computadores Linux (SSH) ou Nextcloud como se fossem pastas locais."
            ),
        )
        empty_actions = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12,
            halign=Gtk.Align.CENTER,
        )
        empty_scan_btn = Gtk.Button(label="Procurar Servidores na Rede")
        empty_scan_btn.add_css_class("pill")
        empty_scan_btn.add_css_class("suggested-action")
        empty_scan_btn.connect("clicked", lambda _b: self.open_scanner())

        empty_add_btn = Gtk.Button(label="Digitar Endereço da Pasta")
        empty_add_btn.add_css_class("pill")
        empty_add_btn.connect("clicked", lambda _b: self.open_editor())

        empty_actions.append(empty_scan_btn)
        empty_actions.append(empty_add_btn)
        empty_status.set_child(empty_actions)
        self.stack.add_named(empty_status, "empty")

        # Página com lista de pastas mapeadas
        list_page = Adw.PreferencesPage()
        self.shares_group = Adw.PreferencesGroup(
            title="Minhas Pastas de Rede",
        )
        list_page.add(self.shares_group)
        self.stack.add_named(list_page, "list")

        outer_box.append(self.stack)
        toolbar_view.set_content(outer_box)
        self.toast_overlay.set_child(toolbar_view)
        self.set_content(self.toast_overlay)

        self._update_menu_banner()
        self.refresh_list()

    def show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(4)
        self.toast_overlay.add_toast(toast)

    def _is_menu_installed(self) -> bool:
        if shutil.which("rede-facil"):
            return True
        user_desktop = Path.home() / ".local/share/applications" / f"{APP_ID}.desktop"
        sys_desktop = Path("/usr/share/applications") / f"{APP_ID}.desktop"
        return user_desktop.exists() or sys_desktop.exists()

    def _update_menu_banner(self) -> None:
        self.menu_banner.set_revealed(not self._is_menu_installed())

    def _on_banner_install_menu(self, _banner: Adw.Banner) -> None:
        ok, msg = install_user_menu_shortcut(get_bundled_icon_path())
        self.show_toast(msg)
        if ok:
            self._update_menu_banner()

    def _register_window_actions(self) -> None:
        actions: list[tuple[str, Callable[[], None]]] = [
            ("connect_all", self.connect_all_shares),
            ("disconnect_all", self.disconnect_all_shares),
            ("open_base", lambda: self._on_open_base_folder(None)),
            ("clean_duplicates", self.clean_sidebar_duplicates),
            ("preferences", self.open_preferences),
            ("about", self.open_about),
            ("uninstall", self.open_uninstaller),
        ]
        for name, fn in actions:
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", lambda _a, _p, cb=fn: cb())
            self.add_action(act)

    def open_about(self) -> None:
        about = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon=APP_ID,
            developer_name=APP_DEVELOPER,
            version=APP_VERSION,
            comments="Mapeador gráfico Open Source de pastas de rede para Linux — 100% sem linha de comando.",
            website=APP_HOMEPAGE,
            issue_url=APP_ISSUES_URL,
            license_type=Gtk.License.GPL_3_0,
            copyright=f"© 2026 {APP_DEVELOPER}",
        )
        about.present(self)

    def clean_sidebar_duplicates(self) -> None:
        for s in self.storage.shares:
            s.add_bookmark = False
        self.storage.save()
        removed = cleanup_duplicate_gtk_bookmarks(self.storage.shares, force_remove_all_network_shares=True)
        if removed > 0:
            self.show_toast(f"{removed} atalhos duplicados removidos da barra lateral!")
        else:
            self.show_toast("Nenhum atalho duplicado encontrado na barra lateral.")
        self.refresh_list()

    def _on_open_base_folder(self, _btn: Gtk.Button | None) -> None:
        base = Path(self.storage.settings["local_mount_dir"]).expanduser()
        try:
            base.mkdir(parents=True, exist_ok=True)
            Gio.AppInfo.launch_default_for_uri(base.as_uri(), None)
        except Exception as exc:
            self.show_toast(f"Não foi possível abrir a pasta: {exc}")

    def open_preferences(self) -> None:
        app = self.get_application()
        win = PreferencesWindow(
            parent=self,
            app=app,
            storage=self.storage,
            on_changed=lambda: (self._update_menu_banner(), self.refresh_list()),
            on_toast=self.show_toast,
        )
        win.present()

    def open_uninstaller(self) -> None:
        app = self.get_application()
        win = UninstallWindow(app=app, storage=self.storage, parent=self)
        win.present()

    def open_scanner(self) -> None:
        def on_host_chosen(host: DiscoveredHost, proto: str) -> None:
            self.open_editor(prefill_host=host, prefill_proto=proto)

        dlg = NetworkScannerDialog(self, on_select_host=on_host_chosen)
        dlg.present()

    def open_editor(
        self,
        existing: ShareConfig | None = None,
        prefill_host: DiscoveredHost | None = None,
        prefill_proto: str | None = None,
    ) -> None:
        def on_saved(cfgs: list[ShareConfig], password: str, should_connect: bool) -> None:
            saved_list: list[ShareConfig] = []
            for cfg in cfgs:
                # Se não for edição individual, reaproveita ID caso a mesma pasta do mesmo servidor já exista
                if existing is None:
                    norm_key = (
                        cfg.protocol.lower(),
                        cfg.host.strip().lower(),
                        cfg.remote_path.strip().strip("/").lower(),
                    )
                    for prev in self.storage.shares:
                        prev_key = (
                            prev.protocol.lower(),
                            prev.host.strip().lower(),
                            prev.remote_path.strip().strip("/").lower(),
                        )
                        if prev_key == norm_key:
                            cfg.id = prev.id
                            break

                self.storage.upsert_share(cfg, password)
                sync_gtk_bookmark(cfg, enable=cfg.add_bookmark)
                saved_list.append(cfg)

            if self.storage.settings.get("autostart_enabled", True):
                has_any_auto = any(s.auto_connect for s in self.storage.shares)
                sync_autostart_entry(has_any_auto)

            self.refresh_list()
            if len(saved_list) > 1:
                self.show_toast(f"Mapeando {len(saved_list)} pastas selecionadas...")

            if should_connect:
                for cfg in saved_list:
                    self.connect_share(cfg)

        dlg = ShareEditorDialog(
            parent=self,
            storage=self.storage,
            on_saved=on_saved,
            existing=existing,
            prefill_host=prefill_host,
            prefill_proto=prefill_proto,
        )
        dlg.present()

    def refresh_list(self) -> None:
        for r in self._rows:
            self.shares_group.remove(r)
        self._rows.clear()

        if not self.storage.shares:
            self.stack.set_visible_child_name("empty")
            return

        self.stack.set_visible_child_name("list")
        base_dir = self.storage.settings["local_mount_dir"]
        self.shares_group.set_description(
            f"Atalhos locais disponíveis em: {base_dir}"
        )

        for share in self.storage.shares:
            mounted = is_share_mounted(share)
            busy = share.id in self._busy_shares

            if mounted:
                sync_local_shortcut(share, base_dir, mounted=True)

            proto_info = get_protocol_info(share.protocol)
            subtitle_parts = [share.display_address()]
            if mounted:
                local_p = get_share_local_path(share)
                if local_p:
                    subtitle_parts.append("Pronta para uso")
            elif share.auto_connect:
                subtitle_parts.append("Reconexão automática")

            row = Adw.ActionRow(
                title=html.escape(share.name or share.host),
                subtitle=html.escape(" • ".join(subtitle_parts)),
            )
            row.add_prefix(Gtk.Image.new_from_icon_name(proto_info["icon"]))

            suffix_box = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=6,
                valign=Gtk.Align.CENTER,
            )

            if busy:
                sp = Gtk.Spinner(spinning=True)
                lbl = Gtk.Label(label="Conectando...")
                lbl.add_css_class("status-badge-disconnected")
                suffix_box.append(sp)
                suffix_box.append(lbl)
            else:
                badge = Gtk.Label(label="Conectado" if mounted else "Desconectado")
                badge.add_css_class(
                    "status-badge-connected" if mounted else "status-badge-disconnected"
                )
                badge.set_valign(Gtk.Align.CENTER)
                suffix_box.append(badge)

                open_btn = Gtk.Button(
                    tooltip_text="Abrir pasta no Gerenciador de Arquivos",
                    child=Adw.ButtonContent(
                        icon_name="folder-open-symbolic",
                        label="Abrir",
                    ),
                )
                if mounted:
                    open_btn.add_css_class("suggested-action")
                open_btn.connect("clicked", self._make_open_cb(share))
                suffix_box.append(open_btn)

                if mounted:
                    disc_btn = Gtk.Button(
                        icon_name="media-eject-symbolic",
                        tooltip_text="Desconectar pasta de rede",
                    )
                    disc_btn.connect("clicked", self._make_disconnect_cb(share))
                    suffix_box.append(disc_btn)
                else:
                    conn_btn = Gtk.Button(
                        label="Conectar",
                        tooltip_text="Conectar pasta de rede agora",
                    )
                    conn_btn.add_css_class("suggested-action")
                    conn_btn.connect("clicked", self._make_connect_cb(share))
                    suffix_box.append(conn_btn)

                edit_btn = Gtk.Button(
                    icon_name="document-edit-symbolic",
                    tooltip_text="Editar configurações desta pasta",
                )
                edit_btn.connect("clicked", self._make_edit_cb(share))
                suffix_box.append(edit_btn)

                del_btn = Gtk.Button(
                    icon_name="user-trash-symbolic",
                    tooltip_text="Remover mapeamento",
                )
                del_btn.add_css_class("flat")
                del_btn.connect("clicked", self._make_delete_cb(share))
                suffix_box.append(del_btn)

            row.add_suffix(suffix_box)
            self.shares_group.add(row)
            self._rows.append(row)

    def _make_open_cb(self, share: ShareConfig) -> Callable[[Gtk.Button], None]:
        def _cb(_btn: Gtk.Button) -> None:
            if is_share_mounted(share):
                ok, err = open_share_in_file_manager(share, self.storage.settings["local_mount_dir"])
                if not ok and err:
                    self.show_toast(err)
            else:
                self.connect_share(share, open_when_done=True)

        return _cb

    def _make_connect_cb(self, share: ShareConfig) -> Callable[[Gtk.Button], None]:
        def _cb(_btn: Gtk.Button) -> None:
            auto_open = bool(self.storage.settings.get("open_after_connect", False))
            self.connect_share(share, open_when_done=auto_open)

        return _cb

    def _make_disconnect_cb(self, share: ShareConfig) -> Callable[[Gtk.Button], None]:
        def _cb(_btn: Gtk.Button) -> None:
            self.disconnect_share(share)

        return _cb

    def _make_edit_cb(self, share: ShareConfig) -> Callable[[Gtk.Button], None]:
        def _cb(_btn: Gtk.Button) -> None:
            self.open_editor(existing=share)

        return _cb

    def _make_delete_cb(self, share: ShareConfig) -> Callable[[Gtk.Button], None]:
        def _cb(_btn: Gtk.Button) -> None:
            dlg = Adw.AlertDialog.new(
                f"Remover '{share.name}'?",
                "Isso removerá o atalho salvo no Rede Fácil (os arquivos originais no servidor não serão apagados).",
            )
            dlg.add_response("cancel", "Cancelar")
            dlg.add_response("remove", "Remover Mapeamento")
            dlg.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
            dlg.set_default_response("cancel")
            dlg.set_close_response("cancel")

            def on_resp(_d: Adw.AlertDialog, resp: str) -> None:
                if resp == "remove":
                    sync_local_shortcut(share, self.storage.settings["local_mount_dir"], mounted=False)
                    sync_gtk_bookmark(share, enable=False)
                    self.storage.remove_share(share.id)
                    self.refresh_list()
                    self.show_toast(f"Mapeamento '{share.name}' removido.")

            dlg.connect("response", on_resp)
            dlg.present(self)

        return _cb

    def connect_share(self, share: ShareConfig, open_when_done: bool = False) -> None:
        if share.id in self._busy_shares:
            return
        self._busy_shares.add(share.id)
        self.refresh_list()

        pw = self.storage.get_password(share.id)

        def handle_question(msg: str, choices: list[str], resume: Callable[[int | None], None]) -> None:
            show_question_dialog(self, msg, choices, resume)

        def handle_need_pw(
            msg: str,
            def_user: str,
            def_dom: str,
            resume: Callable[[tuple[str, str, str] | None], None],
        ) -> None:
            def on_prompt_done(res: tuple[str, str, str, bool] | None) -> None:
                if res is None:
                    resume(None)
                    return
                u, p, d, save_flag = res
                share.anonymous = False
                share.username = u
                share.domain = d
                if save_flag:
                    self.storage.upsert_share(share, p)
                else:
                    self.storage.upsert_share(share, None)
                resume((u, p, d))

            show_credentials_prompt(
                self,
                msg,
                def_user,
                def_dom,
                share.protocol == "smb",
                on_prompt_done,
            )

        def on_done(ok: bool, msg: str) -> None:
            self._busy_shares.discard(share.id)
            self.refresh_list()
            self.show_toast(msg)
            if ok and open_when_done:
                open_share_in_file_manager(share, self.storage.settings["local_mount_dir"])

        mount_share_async(
            share=share,
            password=pw,
            local_mount_dir=self.storage.settings["local_mount_dir"],
            on_done=on_done,
            on_ask_question=handle_question,
            on_need_password=handle_need_pw,
            persist_artifacts=True,
        )

    def disconnect_share(self, share: ShareConfig) -> None:
        if share.id in self._busy_shares:
            return
        self._busy_shares.add(share.id)
        self.refresh_list()

        def on_done(_ok: bool, msg: str) -> None:
            self._busy_shares.discard(share.id)
            self.refresh_list()
            self.show_toast(msg)

        unmount_share_async(
            share=share,
            local_mount_dir=self.storage.settings["local_mount_dir"],
            on_done=on_done,
        )

    def connect_all_shares(self) -> None:
        if not self.storage.shares:
            self.show_toast("Nenhuma pasta cadastrada para conectar.")
            return
        pending = [s for s in self.storage.shares if not is_share_mounted(s)]
        if not pending:
            self.show_toast("Todas as suas pastas de rede já estão conectadas!")
            return
        for s in pending:
            self.connect_share(s)

    def disconnect_all_shares(self) -> None:
        if not self.storage.shares:
            self.show_toast("Nenhuma pasta cadastrada.")
            return
        active = [s for s in self.storage.shares if is_share_mounted(s)]
        if not active:
            self.show_toast("Nenhuma pasta está conectada no momento.")
            return
        for s in active:
            self.disconnect_share(s)


class RedeFacilApplication(Adw.Application):
    """Aplicação principal GTK4/Libadwaita com suporte a modo gráfico, autostart e desinstalador."""

    def __init__(self, autostart_mode: bool = False, uninstall_mode: bool = False) -> None:
        flags = (
            Gio.ApplicationFlags.NON_UNIQUE
            if (autostart_mode or uninstall_mode)
            else Gio.ApplicationFlags.ALLOW_REPLACEMENT
        )
        super().__init__(application_id=APP_ID, flags=flags)
        self.autostart_mode = autostart_mode
        self.uninstall_mode = uninstall_mode
        self.storage = StorageManager()
        self.main_window: MainWindow | None = None
        self.uninstall_window: UninstallWindow | None = None

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        if display is not None:
            provider = Gtk.CssProvider()
            provider.load_from_data(CUSTOM_CSS.encode("utf-8"))
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

            icon_path = get_bundled_icon_path()
            if icon_path is not None:
                icon_theme = Gtk.IconTheme.get_for_display(display)
                icon_theme.add_search_path(str(icon_path.parent))

    def do_activate(self) -> None:
        removed_dups = cleanup_duplicate_gtk_bookmarks(self.storage.shares)

        if self.autostart_mode:
            self._run_autostart_mounts()
            return

        if self.uninstall_mode:
            if self.uninstall_window is None:
                self.uninstall_window = UninstallWindow(app=self, storage=self.storage, parent=None)
            self.uninstall_window.present()
            return

        if self.main_window is None:
            if self.storage.settings.get("autostart_enabled", True):
                has_any_auto = any(s.auto_connect for s in self.storage.shares)
                sync_autostart_entry(has_any_auto)
            self.main_window = MainWindow(self, self.storage)
            if removed_dups > 0:
                self.main_window.show_toast(
                    f"{removed_dups} atalhos duplicados da barra lateral foram removidos automaticamente!"
                )
        self.main_window.present()

    def _run_autostart_mounts(self) -> None:
        """Reconecta silenciosamente as pastas configuradas ao iniciar o Linux."""
        targets = [s for s in self.storage.shares if s.auto_connect]
        if not targets:
            return

        self.hold()
        remaining = {"count": len(targets), "ok": 0}
        local_dir = self.storage.settings["local_mount_dir"]

        def check_complete(success: bool, _msg: str) -> None:
            if success:
                remaining["ok"] += 1
            remaining["count"] -= 1
            if remaining["count"] <= 0:
                if remaining["ok"] > 0:
                    notif = Gio.Notification.new(APP_NAME)
                    plural = "pastas de rede conectadas" if remaining["ok"] > 1 else "pasta de rede conectada"
                    notif.set_body(f"{remaining['ok']} {plural} automaticamente em {local_dir}.")
                    try:
                        self.send_notification("autostart-result", notif)
                    except Exception:
                        pass
                self.release()

        for share in targets:
            pw = self.storage.get_password(share.id)
            mount_share_async(
                share=share,
                password=pw,
                local_mount_dir=local_dir,
                on_done=check_complete,
                persist_artifacts=True,
            )
