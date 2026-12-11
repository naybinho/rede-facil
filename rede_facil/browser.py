"""Listagem direta e confiável de pastas compartilhadas (SMB via libsmbclient + SFTP/FTP/WebDAV/NFS via GIO)."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
import errno
import os
import socket
import threading
from typing import Callable
from urllib.parse import quote

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from .models import ShareConfig, parse_any_network_path
from .mounter import _create_mount_operation, translate_gio_error


# Constantes oficiais de include/libsmbclient.h
SMBC_WORKGROUP = 1
SMBC_SERVER = 2
SMBC_FILE_SHARE = 3
SMBC_PRINTER_SHARE = 4
SMBC_COMMS_SHARE = 5
SMBC_IPC_SHARE = 6
SMBC_DIR = 7
SMBC_FILE = 8
SMBC_LINK = 9

_LIBSMB_LOCK = threading.Lock()


class _SmbcDirent(ctypes.Structure):
    _fields_ = [
        ("smbc_type", ctypes.c_uint),
        ("dirlen", ctypes.c_uint),
        ("commentlen", ctypes.c_uint),
        ("comment", ctypes.c_char_p),
        ("namelen", ctypes.c_uint),
        ("name", ctypes.c_char * 1),
    ]


_AUTH_CB_TYPE = ctypes.CFUNCTYPE(
    None,
    ctypes.c_void_p,
    ctypes.c_char_p,
    ctypes.c_char_p,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_int,
)
_OPENDIR_FN = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, use_errno=True)
_READDIR_FN = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, use_errno=True)
_CLOSEDIR_FN = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, use_errno=True)


@dataclass
class RemoteFolderItem:
    name: str
    full_path: str
    comment: str = ""
    is_admin_share: bool = False


def clean_host_input(raw_host: str) -> tuple[str, str]:
    """Limpa entradas como \\\\192.168.1.10\\Pasta caso digitadas no campo Servidor."""
    s = raw_host.strip()
    if not s:
        return "", ""
    if s.startswith("\\") or "://" in s or (s.startswith("//") and "/" in s[2:]):
        parsed = parse_any_network_path(s)
        if parsed and parsed.get("host"):
            return parsed["host"], parsed.get("remote_path", "")
    s = s.strip("\\/ ")
    if "/" in s:
        host_part, rest = s.split("/", 1)
        return host_part.strip(), rest.strip("/")
    return s, ""


def _write_c_buffer(buf_ptr: int | None, buf_len: int, value: str) -> None:
    if not buf_ptr or buf_len <= 0:
        return
    raw = value.encode("utf-8", errors="ignore")[: max(0, buf_len - 1)] + b"\x00"
    ctypes.memmove(buf_ptr, raw, len(raw))


def _load_libsmbclient() -> ctypes.CDLL | None:
    for lib_name in ("libsmbclient.so.0", "libsmbclient.so"):
        try:
            smb = ctypes.CDLL(lib_name, use_errno=True)
            break
        except OSError:
            smb = None
    if smb is None:
        return None

    smb.smbc_new_context.argtypes = []
    smb.smbc_new_context.restype = ctypes.c_void_p

    smb.smbc_init_context.argtypes = [ctypes.c_void_p]
    smb.smbc_init_context.restype = ctypes.c_void_p

    smb.smbc_free_context.argtypes = [ctypes.c_void_p, ctypes.c_int]
    smb.smbc_free_context.restype = ctypes.c_int

    smb.smbc_setTimeout.argtypes = [ctypes.c_void_p, ctypes.c_int]
    smb.smbc_setTimeout.restype = None

    if hasattr(smb, "smbc_setPort"):
        smb.smbc_setPort.argtypes = [ctypes.c_void_p, ctypes.c_uint16]
        smb.smbc_setPort.restype = None

    smb.smbc_setWorkgroup.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    smb.smbc_setWorkgroup.restype = None

    smb.smbc_setUser.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    smb.smbc_setUser.restype = None

    smb.smbc_setOptionNoAutoAnonymousLogin.argtypes = [ctypes.c_void_p, ctypes.c_int]
    smb.smbc_setOptionNoAutoAnonymousLogin.restype = None

    if hasattr(smb, "smbc_setOptionUrlEncodeReaddirEntries"):
        smb.smbc_setOptionUrlEncodeReaddirEntries.argtypes = [ctypes.c_void_p, ctypes.c_int]
        smb.smbc_setOptionUrlEncodeReaddirEntries.restype = None

    if hasattr(smb, "smbc_setOptionUseKerberos"):
        smb.smbc_setOptionUseKerberos.argtypes = [ctypes.c_void_p, ctypes.c_int]
        smb.smbc_setOptionUseKerberos.restype = None

    if hasattr(smb, "smbc_setOptionFallbackAfterKerberos"):
        smb.smbc_setOptionFallbackAfterKerberos.argtypes = [ctypes.c_void_p, ctypes.c_int]
        smb.smbc_setOptionFallbackAfterKerberos.restype = None

    if hasattr(smb, "smbc_setOptionProtocols"):
        smb.smbc_setOptionProtocols.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        smb.smbc_setOptionProtocols.restype = ctypes.c_int

    smb.smbc_setFunctionAuthDataWithContext.argtypes = [ctypes.c_void_p, _AUTH_CB_TYPE]
    smb.smbc_setFunctionAuthDataWithContext.restype = None

    smb.smbc_getFunctionOpendir.argtypes = [ctypes.c_void_p]
    smb.smbc_getFunctionOpendir.restype = _OPENDIR_FN

    smb.smbc_getFunctionReaddir.argtypes = [ctypes.c_void_p]
    smb.smbc_getFunctionReaddir.restype = _READDIR_FN

    smb.smbc_getFunctionClosedir.argtypes = [ctypes.c_void_p]
    smb.smbc_getFunctionClosedir.restype = _CLOSEDIR_FN

    return smb


_SMB_LIB = _load_libsmbclient()


def _resolve_smb_host(host: str) -> str:
    """Se for um nome NetBIOS/mDNS sem ponto que o DNS não resolve, tenta sufixo .local."""
    clean = host.strip("[]")
    if ":" in clean:
        return f"[{clean}]"
    try:
        socket.getaddrinfo(clean, None)
        return clean
    except OSError:
        if "." not in clean:
            try:
                info = socket.getaddrinfo(f"{clean}.local", socket.AF_INET)
                if info:
                    return info[0][4][0]
            except OSError:
                pass
    return clean


def _translate_smb_errno(err_code: int, host: str) -> str:
    if err_code in (errno.EACCES, errno.EPERM):
        return "Acesso negado pelo servidor. Verifique o usuário, a senha e o domínio."
    if err_code == errno.ECONNREFUSED:
        return f"Conexão recusada por {host}. Verifique se o compartilhamento Windows/Samba está ativo."
    if err_code in (errno.ETIMEDOUT, errno.EAGAIN):
        return f"O servidor {host} demorou muito para responder (tempo esgotado)."
    if err_code in (errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EHOSTDOWN):
        return f"O servidor {host} está inacessível na rede local."
    if err_code in (errno.ENOENT, errno.ENOTDIR):
        return "O servidor ou subpasta informada não foi encontrado."
    if err_code == errno.EINVAL:
        return (
            f"O servidor {host} recusou a listagem anônima ou exige usuário e senha."
        )
    if err_code:
        return f"Não foi possível listar pastas em {host} ({os.strerror(err_code)})."
    return f"Não foi possível listar pastas compartilhadas em {host}."


def _query_smb_once(
    host: str,
    port: int,
    subpath: str,
    username: str,
    password: str,
    domain: str,
    no_auto_anon: bool,
) -> tuple[list[RemoteFolderItem], int]:
    """Executa uma consulta isolada via libsmbclient. Retorna (itens, errno)."""
    if _SMB_LIB is None:
        return [], errno.ENOSYS

    resolved_host = _resolve_smb_host(host)
    clean_sub = subpath.strip().replace("\\", "/").strip("/")
    if clean_sub:
        enc_sub = "/".join(quote(seg, safe="") for seg in clean_sub.split("/") if seg)
        smb_url = f"smb://{resolved_host}/{enc_sub}/"
    else:
        smb_url = f"smb://{resolved_host}/"

    wg_val = domain.strip() or "WORKGROUP"
    user_val = username.strip()
    pw_val = password

    def auth_cb(
        _ctx: int,
        _srv: bytes,
        _shr: bytes,
        wg_ptr: int,
        wg_len: int,
        un_ptr: int,
        un_len: int,
        pw_ptr: int,
        pw_len: int,
    ) -> None:
        _write_c_buffer(wg_ptr, wg_len, wg_val)
        _write_c_buffer(un_ptr, un_len, user_val)
        _write_c_buffer(pw_ptr, pw_len, pw_val)

    cb_ref = _AUTH_CB_TYPE(auth_cb)

    with _LIBSMB_LOCK:
        ctx = _SMB_LIB.smbc_new_context()
        if not ctx:
            return [], errno.ENOMEM

        try:
            _SMB_LIB.smbc_setTimeout(ctx, 6500)
            if port and int(port) > 0 and hasattr(_SMB_LIB, "smbc_setPort"):
                _SMB_LIB.smbc_setPort(ctx, int(port))
            _SMB_LIB.smbc_setWorkgroup(ctx, wg_val.encode("utf-8"))
            _SMB_LIB.smbc_setUser(ctx, (user_val or "guest").encode("utf-8"))
            _SMB_LIB.smbc_setOptionNoAutoAnonymousLogin(ctx, 1 if no_auto_anon else 0)

            if hasattr(_SMB_LIB, "smbc_setOptionUrlEncodeReaddirEntries"):
                _SMB_LIB.smbc_setOptionUrlEncodeReaddirEntries(ctx, 0)
            if hasattr(_SMB_LIB, "smbc_setOptionUseKerberos"):
                _SMB_LIB.smbc_setOptionUseKerberos(ctx, 0)
            if hasattr(_SMB_LIB, "smbc_setOptionFallbackAfterKerberos"):
                _SMB_LIB.smbc_setOptionFallbackAfterKerberos(ctx, 1)
            if hasattr(_SMB_LIB, "smbc_setOptionProtocols"):
                _SMB_LIB.smbc_setOptionProtocols(ctx, b"NT1", b"SMB3")

            _SMB_LIB.smbc_setFunctionAuthDataWithContext(ctx, cb_ref)

            init_ctx = _SMB_LIB.smbc_init_context(ctx)
            if not init_ctx:
                err = ctypes.get_errno() or errno.EINVAL
                _SMB_LIB.smbc_free_context(ctx, 1)
                ctx = None
                return [], err
            ctx = init_ctx

            opendir = _SMB_LIB.smbc_getFunctionOpendir(ctx)
            readdir = _SMB_LIB.smbc_getFunctionReaddir(ctx)
            closedir = _SMB_LIB.smbc_getFunctionClosedir(ctx)

            ctypes.set_errno(0)
            dh = opendir(ctx, smb_url.encode("utf-8"))
            if not dh:
                err = ctypes.get_errno() or errno.EACCES
                return [], err

            items: list[RemoteFolderItem] = []
            name_offset = _SmbcDirent.name.offset
            try:
                while True:
                    ent_ptr = readdir(ctx, dh)
                    if not ent_ptr:
                        break
                    ent = _SmbcDirent.from_address(ent_ptr)
                    if ent.smbc_type not in (SMBC_FILE_SHARE, SMBC_DIR):
                        continue
                    raw_name = ctypes.string_at(ent_ptr + name_offset)
                    name = raw_name.decode("utf-8", errors="replace").strip()
                    if not name or name in (".", ".."):
                        continue
                    low_name = name.lower()
                    if low_name in ("ipc$", "print$"):
                        continue

                    comment = ""
                    if ent.comment:
                        comment = ent.comment.decode("utf-8", errors="replace").strip()

                    is_admin = name.endswith("$")
                    if is_admin and not comment:
                        comment = "Compartilhamento Administrativo"

                    full_rel = f"{clean_sub}/{name}" if clean_sub else name
                    items.append(
                        RemoteFolderItem(
                            name=name,
                            full_path=full_rel,
                            comment=comment,
                            is_admin_share=is_admin,
                        )
                    )
            finally:
                closedir(ctx, dh)

            items.sort(key=lambda x: (1 if x.is_admin_share else 0, x.name.lower()))
            return items, 0
        finally:
            if ctx:
                _SMB_LIB.smbc_free_context(ctx, 1)


def list_smb_folders_async(
    host: str,
    port: int,
    subpath: str,
    username: str,
    password: str,
    domain: str,
    anonymous: bool,
    on_done: Callable[[list[RemoteFolderItem], str | None], None],
    on_need_password: Callable[[str, str, str, Callable[[tuple[str, str, str] | None], None]], None] | None = None,
) -> None:
    """Lista compartilhamentos ou subpastas SMB com suporte a login automático e prompt de credenciais."""
    clean_host, extracted_sub = clean_host_input(host)
    effective_sub = subpath.strip().strip("/") or extracted_sub

    if not clean_host:
        on_done([], "Informe o endereço IP ou nome do servidor primeiro.")
        return

    if _SMB_LIB is None:
        # Fallback GIO caso libsmbclient não esteja presente
        _list_gio_folders_async(
            ShareConfig(
                name=clean_host,
                protocol="smb",
                host=clean_host,
                port=port,
                remote_path=effective_sub,
                username=username,
                domain=domain,
                anonymous=anonymous,
            ),
            password=password,
            on_done=on_done,
            on_need_password=on_need_password,
        )
        return

    has_creds = (not anonymous) and bool(username.strip() or password)

    def run_attempt(
        u_val: str,
        p_val: str,
        d_val: str,
        force_auth: bool,
        allow_prompt: bool,
    ) -> None:
        def worker() -> None:
            items, err_code = _query_smb_once(
                host=clean_host,
                port=port,
                subpath=effective_sub,
                username=u_val,
                password=p_val,
                domain=d_val,
                no_auto_anon=force_auth,
            )

            # Caso anônimo com "guest" tenha falhado, testa sessão nula pura ("") antes de pedir senha
            if err_code in (errno.EACCES, errno.EPERM, errno.EINVAL) and not force_auth and not u_val:
                items2, err2 = _query_smb_once(
                    host=clean_host,
                    port=port,
                    subpath=effective_sub,
                    username="",
                    password="",
                    domain=d_val,
                    no_auto_anon=True,
                )
                if err2 == 0 and items2:
                    items, err_code = items2, 0

            def finish_on_main() -> bool:
                auth_related_err = err_code in (
                    errno.EACCES,
                    errno.EPERM,
                    errno.EINVAL,
                    errno.ECONNABORTED,
                )
                empty_unauth_root = (
                    err_code == 0
                    and len(items) == 0
                    and not effective_sub
                    and not force_auth
                    and not anonymous
                )

                if allow_prompt and on_need_password is not None and (auth_related_err or empty_unauth_root):
                    if force_auth and (u_val or p_val):
                        prompt_msg = (
                            f"O servidor {clean_host} recusou as credenciais informadas. "
                            "Digite o usuário e a senha corretos:"
                        )
                    else:
                        prompt_msg = (
                            f"O servidor {clean_host} exige usuário e senha (ex: conta do Windows ou Samba) "
                            "para listar as pastas compartilhadas:"
                        )

                    def after_prompt(creds: tuple[str, str, str] | None) -> None:
                        if creds is None:
                            if empty_unauth_root:
                                on_done([], "Nenhuma pasta pública visível sem login neste servidor.")
                            else:
                                on_done([], "Autenticação cancelada.")
                            return
                        new_u, new_p, new_d = creds
                        run_attempt(
                            new_u,
                            new_p,
                            new_d,
                            force_auth=True,
                            allow_prompt=False,
                        )

                    on_need_password(prompt_msg, u_val, d_val or "WORKGROUP", after_prompt)
                    return False

                if err_code != 0:
                    on_done([], _translate_smb_errno(err_code, clean_host))
                    return False

                on_done(items, None)
                return False

            GLib.idle_add(finish_on_main)

        threading.Thread(target=worker, daemon=True).start()

    run_attempt(
        u_val="" if anonymous else username.strip(),
        p_val="" if anonymous else password,
        d_val=domain.strip() or "WORKGROUP",
        force_auth=has_creds,
        allow_prompt=True,
    )


def _list_gio_folders_async(
    temp_cfg: ShareConfig,
    password: str,
    on_done: Callable[[list[RemoteFolderItem], str | None], None],
    on_need_password: Callable[[str, str, str, Callable[[tuple[str, str, str] | None], None]], None] | None = None,
    on_ask_question: Callable[[str, list[str], Callable[[int | None], None]], None] | None = None,
) -> None:
    """Lista pastas remotas via GIO/GVFS (SFTP, FTP, FTPS, WebDAV, NFS e fallback SMB)."""
    uri = temp_cfg.build_uri()
    gfile = Gio.File.new_for_uri(uri)
    mount_op, state = _create_mount_operation(temp_cfg, password, on_ask_question, on_need_password)
    mounted_tried = {"done": False}
    base_sub = temp_cfg.remote_path.strip().replace("\\", "/").strip("/")

    def enumerate_dirs() -> None:
        def on_enum_ready(src: Gio.File, res: Gio.AsyncResult) -> None:
            try:
                enumerator = src.enumerate_children_finish(res)
            except GLib.Error as err:
                if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_MOUNTED) and not mounted_tried["done"]:
                    mounted_tried["done"] = True
                    mount_first()
                    return
                if state.get("auth_failed"):
                    on_done([], "Usuário ou senha recusados pelo servidor.")
                else:
                    on_done([], translate_gio_error(err))
                return

            found: list[RemoteFolderItem] = []
            try:
                while True:
                    info = enumerator.next_file(None)
                    if info is None:
                        break
                    ftype = info.get_file_type()
                    if ftype not in (
                        Gio.FileType.DIRECTORY,
                        Gio.FileType.MOUNTABLE,
                        Gio.FileType.SHORTCUT,
                    ):
                        continue
                    raw_name = info.get_name() or info.get_display_name()
                    disp_name = info.get_display_name() or raw_name
                    if not raw_name or raw_name in (".", "..") or raw_name.startswith("."):
                        continue
                    if raw_name.lower() in ("ipc$", "print$"):
                        continue
                    full_rel = f"{base_sub}/{raw_name}" if base_sub else raw_name
                    found.append(
                        RemoteFolderItem(
                            name=disp_name,
                            full_path=full_rel,
                        )
                    )
                enumerator.close(None)
            except GLib.Error:
                pass

            found.sort(key=lambda x: x.name.lower())
            on_done(found, None)

        gfile.enumerate_children_async(
            "standard::name,standard::display-name,standard::type",
            Gio.FileQueryInfoFlags.NONE,
            GLib.PRIORITY_DEFAULT,
            None,
            on_enum_ready,
        )

    def mount_first() -> None:
        def on_mounted(src: Gio.File, res: Gio.AsyncResult) -> None:
            try:
                src.mount_enclosing_volume_finish(res)
            except GLib.Error as err:
                if not err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.ALREADY_MOUNTED):
                    if state.get("auth_failed"):
                        on_done([], "Usuário ou senha recusados pelo servidor.")
                    else:
                        on_done([], translate_gio_error(err))
                    return
            enumerate_dirs()

        gfile.mount_enclosing_volume(
            Gio.MountMountFlags.NONE,
            mount_op,
            None,
            on_mounted,
        )

    enumerate_dirs()


def list_remote_folders_async(
    protocol: str,
    host: str,
    port: int,
    subpath: str,
    username: str,
    password: str,
    domain: str,
    anonymous: bool,
    on_done: Callable[[list[RemoteFolderItem], str | None], None],
    on_need_password: Callable[[str, str, str, Callable[[tuple[str, str, str] | None], None]], None] | None = None,
    on_ask_question: Callable[[str, list[str], Callable[[int | None], None]], None] | None = None,
) -> None:
    """Ponto único para listar pastas remotas em qualquer protocolo suportado."""
    if protocol == "smb":
        list_smb_folders_async(
            host=host,
            port=port,
            subpath=subpath,
            username=username,
            password=password,
            domain=domain,
            anonymous=anonymous,
            on_done=on_done,
            on_need_password=on_need_password,
        )
        return

    clean_host, extracted_sub = clean_host_input(host)
    effective_sub = subpath.strip().strip("/") or extracted_sub
    if not clean_host:
        on_done([], "Informe o endereço IP ou nome do servidor primeiro.")
        return

    cfg = ShareConfig(
        name=clean_host,
        protocol=protocol,
        host=clean_host,
        port=port,
        remote_path=effective_sub,
        username=username.strip(),
        domain=domain.strip() or "WORKGROUP",
        anonymous=anonymous,
    )
    _list_gio_folders_async(
        temp_cfg=cfg,
        password=password,
        on_done=on_done,
        on_need_password=on_need_password,
        on_ask_question=on_ask_question,
    )
