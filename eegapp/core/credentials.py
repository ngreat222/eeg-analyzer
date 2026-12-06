"""Per-service API keys in the current user's operating-system vault."""
import ctypes as ct
import hashlib
import sys
from urllib.parse import urlsplit, urlunsplit

from .. import APP_NAME


class VaultError(RuntimeError):
    """An operating-system vault operation failed."""


def normalize_url(value):
    value = value.strip()
    if any(ch.isspace() or ord(ch) < 32 or ch == chr(92) for ch in value):
        raise ValueError("请填写有效的服务根地址。")
    parsed = urlsplit(value)
    host = parsed.hostname
    port = parsed.port  # Validates malformed or out-of-range ports.
    local = host in ("localhost", "127.0.0.1", "::1")
    if (not host or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment
            or not (parsed.scheme == "https" or parsed.scheme == "http" and local)):
        raise ValueError("请填写服务的 HTTPS 根地址。本机服务也可以使用 HTTP。")
    host = f"[{host}]" if ":" in host else host
    if port is not None and port != (443 if parsed.scheme == "https" else 80):
        host += f":{port}"
    return urlunsplit((parsed.scheme, host, parsed.path.rstrip("/"), "", ""))


def credential_id(provider, base):
    identity = (provider + chr(0) + normalize_url(base)).encode()
    return "BIAP.AI." + hashlib.sha256(identity).hexdigest()


def _windows(operation, target, value):
    from ctypes import wintypes as w

    class Credential(ct.Structure):
        _fields_ = [
            ("flags", w.DWORD), ("type", w.DWORD), ("target", w.LPWSTR),
            ("comment", w.LPWSTR), ("last_written", w.FILETIME),
            ("size", w.DWORD), ("blob", ct.c_void_p), ("persist", w.DWORD),
            ("attribute_count", w.DWORD), ("attributes", ct.c_void_p),
            ("alias", w.LPWSTR), ("username", w.LPWSTR),
        ]

    api = ct.WinDLL("Advapi32", use_last_error=True)
    pointer = ct.POINTER(Credential)
    api.CredWriteW.argtypes = [pointer, w.DWORD]
    api.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ct.POINTER(pointer)]
    api.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
    api.CredFree.argtypes = [ct.c_void_p]
    api.CredFree.restype = None
    if operation == "write":
        data = ct.create_string_buffer(value)
        item = Credential(type=1, target=target, size=len(value),
                          blob=ct.cast(data, ct.c_void_p), persist=2, username="BIAP")
        ok = api.CredWriteW(ct.byref(item), 0)
    elif operation == "delete":
        ok = api.CredDeleteW(target, 1, 0)
    else:
        item = pointer()
        ok = api.CredReadW(target, 1, 0, ct.byref(item))
        if ok:
            try:
                return ct.string_at(item.contents.blob, item.contents.size).decode()
            finally:
                api.CredFree(item)
    if not ok:
        status = ct.get_last_error()
        if operation != "write" and status == 1168:  # ERROR_NOT_FOUND
            return ""
        raise VaultError(f"Windows 凭据管理器无法完成操作（系统代码 {status}）。")
    return ""


def _macos(operation, target, value):
    security = ct.CDLL("/System/Library/Frameworks/Security.framework/Security")
    cf = ct.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, uint, string = ct.c_void_p, ct.c_uint32, ct.c_char_p
    find = security.SecKeychainFindGenericPassword
    find.argtypes = [ptr, uint, string, uint, string, ct.POINTER(uint),
                     ct.POINTER(ptr), ct.POINTER(ptr)]
    add = security.SecKeychainAddGenericPassword
    add.argtypes = [ptr, uint, string, uint, string, uint, ptr, ct.POINTER(ptr)]
    modify = security.SecKeychainItemModifyAttributesAndData
    modify.argtypes = [ptr, ptr, uint, ptr]
    delete = security.SecKeychainItemDelete
    delete.argtypes = [ptr]
    free = security.SecKeychainItemFreeContent
    free.argtypes = [ptr, ptr]
    cf.CFRelease.argtypes = [ptr]
    cf.CFRelease.restype = None
    service, account = target.encode(), b"BIAP"
    args = (None, len(service), service, len(account), account)

    def check(status):
        if status:
            raise VaultError(f"macOS 钥匙串无法完成操作（系统代码 {status}）。")

    if operation == "read":
        size, data = uint(), ptr()
        status = find(*args, ct.byref(size), ct.byref(data), None)
        if status == -25300:  # errSecItemNotFound
            return ""
        check(status)
        try:
            return ct.string_at(data, size.value).decode()
        finally:
            free(None, data)

    if operation == "write":
        data = ct.create_string_buffer(value)
        status = add(*args, len(value), data, None)
        if status != -25299:  # errSecDuplicateItem
            check(status)
            return ""
    item = ptr()
    status = find(*args, None, None, ct.byref(item))
    if operation == "delete" and status == -25300:
        return ""
    check(status)
    try:
        if operation == "write":
            check(modify(item, None, len(value), data))
        else:
            check(delete(item))
    finally:
        cf.CFRelease(item)
    return ""


def _vault(operation, provider, base, value=b""):
    target = credential_id(provider, base)
    try:
        if sys.platform == "win32":
            return _windows(operation, target, value)
        if sys.platform == "darwin":
            return _macos(operation, target, value)
    except (OSError, AttributeError, UnicodeError) as exc:
        raise VaultError("无法访问系统凭据库。") from exc
    raise VaultError(f"当前系统没有可用的 {APP_NAME} 凭据库。")


def read_key(provider, base):
    return _vault("read", provider, base)


def write_key(provider, base, value):
    if not value:
        raise ValueError("请填写 API Key。")
    _vault("write", provider, base, value.encode())


def delete_key(provider, base):
    _vault("delete", provider, base)
