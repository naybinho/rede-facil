#!/usr/bin/env python3
"""Gera o pacote instalável .deb completo com metadados AppStream Open Source e ícones multi-resolução."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

from rede_facil import (
    APP_DEVELOPER,
    APP_HOMEPAGE,
    APP_ID,
    APP_VERSION,
)


def _render_png_icons(svg_path: Path, pkg_root: Path) -> None:
    """Gera ícones PNG em múltiplas resoluções para máxima compatibilidade com a Central de Programas."""
    for size in (64, 128, 256):
        out_dir = pkg_root / "usr" / "share" / "icons" / "hicolor" / f"{size}x{size}" / "apps"
        out_dir.mkdir(parents=True, exist_ok=True)
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(svg_path), size, size, True)
        pixbuf.savev(str(out_dir / f"{APP_ID}.png"), "png", [], [])

    pixmaps_dir = pkg_root / "usr" / "share" / "pixmaps"
    pixmaps_dir.mkdir(parents=True, exist_ok=True)
    pixbuf_128 = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(svg_path), 128, 128, True)
    pixbuf_128.savev(str(pixmaps_dir / f"{APP_ID}.png"), "png", [], [])


def build_deb() -> Path:
    project_root = Path(__file__).resolve().parent
    output_deb = project_root / f"rede-facil_{APP_VERSION}_all.deb"

    with tempfile.TemporaryDirectory(prefix="rede_facil_deb_") as tmp:
        pkg = Path(tmp) / "pkg"
        debian_dir = pkg / "DEBIAN"
        bin_dir = pkg / "usr" / "bin"
        lib_dir = pkg / "usr" / "lib" / "rede-facil" / "rede_facil"
        apps_dir = pkg / "usr" / "share" / "applications"
        metainfo_dir = pkg / "usr" / "share" / "metainfo"
        doc_dir = pkg / "usr" / "share" / "doc" / "rede-facil"
        icons_svg_dir = pkg / "usr" / "share" / "icons" / "hicolor" / "scalable" / "apps"

        for d in (debian_dir, bin_dir, lib_dir, apps_dir, metainfo_dir, doc_dir, icons_svg_dir):
            d.mkdir(parents=True, exist_ok=True)

        # Copia código-fonte Python
        for py_file in (project_root / "rede_facil").glob("*.py"):
            shutil.copy2(py_file, lib_dir / py_file.name)

        # Copia executável principal
        dest_bin = bin_dir / "rede-facil"
        shutil.copy2(project_root / "rede-facil", dest_bin)
        os.chmod(dest_bin, 0o755)

        # Copia ícone vetorial SVG + gera ícones PNG 64/128/256
        src_icon = project_root / "assets" / f"{APP_ID}.svg"
        shutil.copy2(src_icon, icons_svg_dir / f"{APP_ID}.svg")
        _render_png_icons(src_icon, pkg)

        # Copia arquivo .desktop, metadados AppStream XML e copyright Open Source (GPL-3.0+)
        shutil.copy2(
            project_root / "data" / f"{APP_ID}.desktop",
            apps_dir / f"{APP_ID}.desktop",
        )
        shutil.copy2(
            project_root / "data" / f"{APP_ID}.metainfo.xml",
            metainfo_dir / f"{APP_ID}.metainfo.xml",
        )
        shutil.copy2(
            project_root / "data" / "copyright",
            doc_dir / "copyright",
        )

        # Calcula tamanho instalado em KiB
        total_bytes = sum(f.stat().st_size for f in pkg.rglob("*") if f.is_file())
        installed_kb = max(1, total_bytes // 1024)

        # Arquivo DEBIAN/control com metadados completos e links do GitHub
        (debian_dir / "control").write_text(
            "Package: rede-facil\n"
            f"Version: {APP_VERSION}\n"
            "Section: net\n"
            "Priority: optional\n"
            "Architecture: all\n"
            f"Installed-Size: {installed_kb}\n"
            "Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, gir1.2-secret-1, gvfs-backends, gvfs-fuse, libsmbclient0\n"
            f"Maintainer: {APP_DEVELOPER} <96064622+{APP_DEVELOPER}@users.noreply.github.com>\n"
            f"Homepage: {APP_HOMEPAGE}\n"
            f"Vcs-Browser: {APP_HOMEPAGE}\n"
            f"Vcs-Git: {APP_HOMEPAGE}.git\n"
            "Description: Mapeador gráfico de pastas de rede para Linux sem linha de comando\n"
            " Aplicativo Open Source (GPL-3.0+) em GTK4 e Libadwaita para descobrir\n"
            " servidores na rede local e mapear pastas compartilhadas do Windows\n"
            " (SMB/Samba), storages NAS, servidores Linux (SSH/SFTP), Nextcloud (WebDAV),\n"
            " FTP e NFS com seleção em lote, reconexão automática e atalhos locais.\n",
            encoding="utf-8",
        )

        # Script pós-instalação para atualizar menu, cache de ícones e catálogo AppStream
        postinst = debian_dir / "postinst"
        postinst.write_text(
            "#!/bin/sh\n"
            "set -e\n"
            "if command -v update-desktop-database >/dev/null 2>&1; then\n"
            "    update-desktop-database -q /usr/share/applications || true\n"
            "fi\n"
            "if command -v gtk-update-icon-cache >/dev/null 2>&1; then\n"
            "    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true\n"
            "fi\n"
            "if command -v appstreamcli >/dev/null 2>&1; then\n"
            "    appstreamcli refresh-cache >/dev/null 2>&1 || true\n"
            "fi\n"
            "exit 0\n",
            encoding="utf-8",
        )
        os.chmod(postinst, 0o755)

        # Normaliza permissões exigidas pelo dpkg-deb (0755 para diretórios e executáveis, 0644 para arquivos)
        for root_dir, dirs, files in os.walk(pkg):
            os.chmod(root_dir, 0o755)
            for d_name in dirs:
                os.chmod(os.path.join(root_dir, d_name), 0o755)
            for f_name in files:
                fp = Path(root_dir) / f_name
                if fp in (dest_bin, postinst):
                    os.chmod(fp, 0o755)
                else:
                    os.chmod(fp, 0o644)

        subprocess.run(
            ["dpkg-deb", "--build", "--root-owner-group", str(pkg), str(output_deb)],
            check=True,
        )

    return output_deb


if __name__ == "__main__":
    out = build_deb()
    print(f"Pacote gerado com sucesso: {out}")
