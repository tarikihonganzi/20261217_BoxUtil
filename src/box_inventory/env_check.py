"""実行 PC の環境を調べる（--check-env）。読み取りだけを行う。"""

from __future__ import annotations

import os
import platform
import struct
import sys
from typing import Any, Dict, List, Optional

from . import __version__, boxdb, config, winfs


def _read_registry(key_path: str, value_name: str) -> Any:
    if not winfs.IS_WINDOWS:
        return None
    import winreg

    try:
        access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path, 0, access) as key:
            return winreg.QueryValueEx(key, value_name)[0]
    except OSError:
        return None


def root_candidates() -> List[str]:
    """Box フォルダの候補。優先順。"""
    candidates = []
    profile = os.environ.get("USERPROFILE")
    if profile:
        candidates.append(os.path.join(profile, config.ROOT_FOLDER_NAME))
    custom = _read_registry(config.REGISTRY_KEY, config.REGISTRY_ROOT_VALUE)
    if isinstance(custom, str) and custom:
        custom = os.path.expandvars(custom)
        if os.path.basename(custom.rstrip("\\/")).casefold() == config.ROOT_FOLDER_NAME.casefold():
            candidates.append(custom)
        else:
            candidates.append(os.path.join(custom, config.ROOT_FOLDER_NAME))
    return candidates


def detect_root() -> Optional[str]:
    for candidate in root_candidates():
        if os.path.isdir(candidate):
            return candidate
    return None


def file_version(path: str) -> Optional[str]:
    """exe のファイルバージョン。取れなければ None。"""
    if not winfs.IS_WINDOWS or not os.path.isfile(path):
        return None
    import ctypes
    from ctypes import wintypes

    try:
        api = ctypes.WinDLL("version")
        api.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        api.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        api.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                            ctypes.c_void_p]
        api.GetFileVersionInfoW.restype = wintypes.BOOL
        api.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR,
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)]
        api.VerQueryValueW.restype = wintypes.BOOL

        size = api.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        data = ctypes.create_string_buffer(size)
        if not api.GetFileVersionInfoW(path, 0, size, data):
            return None
        pointer, length = ctypes.c_void_p(), wintypes.UINT()
        if not api.VerQueryValueW(data, "\\", ctypes.byref(pointer), ctypes.byref(length)):
            return None
        if not pointer.value or length.value < 16:
            return None
        # VS_FIXEDFILEINFO: signature, strucVersion, fileVersionMS, fileVersionLS
        _, _, high, low = struct.unpack("<4I", ctypes.string_at(pointer.value, 16))
        return "%d.%d.%d.%d" % (high >> 16, high & 0xFFFF, low >> 16, low & 0xFFFF)
    except (OSError, AttributeError):
        return None


def _describe_root(path: str) -> Dict[str, Any]:
    info: Dict[str, Any] = {"path": path, "exists": os.path.isdir(path)}
    try:
        st = os.lstat(path)
    except OSError:
        return info
    attrs = getattr(st, "st_file_attributes", None)
    if attrs is not None:
        info["attributes"] = "0x%08X" % attrs
        info["reparse_tag"] = "0x%08X" % getattr(st, "st_reparse_tag", 0)
    return info


def _describe_data_dir(path: str) -> Dict[str, Any]:
    info: Dict[str, Any] = {"path": path, "exists": os.path.isdir(path)}
    if info["exists"]:
        files = []
        try:
            with os.scandir(path) as it:
                for entry in it:
                    if entry.is_file(follow_symlinks=False):
                        files.append({"name": entry.name,
                                      "size": entry.stat(follow_symlinks=False).st_size})
        except OSError as exc:
            info["error"] = str(exc)
        info["files"] = sorted(files, key=lambda f: f["name"])
    return info


def collect(data_dir: str, with_db_schema: bool = False) -> Dict[str, Any]:
    cloud_files = os.path.isfile(os.path.join(config.BOX_CLOUD_FILES_DIR, "cfctl.exe"))
    installed = os.path.isfile(config.BOX_EXE)
    if not installed:
        architecture = "Box Drive が見つからない"
    elif cloud_files:
        architecture = "新方式（Cloud Files）と推定"
    else:
        architecture = "旧方式と推定"

    info: Dict[str, Any] = {
        "tool_version": __version__,
        "os": platform.platform(),
        "python": {"version": platform.python_version(), "executable": sys.executable},
        "box_drive": {
            "installed": installed,
            "version": file_version(config.BOX_EXE),
            "cfctl_exists": cloud_files,
            "architecture": architecture,
        },
        "box_folder_candidates": [_describe_root(p) for p in root_candidates()],
        "registry": {
            "EnableCloudFiles": _read_registry(config.REGISTRY_KEY, "EnableCloudFiles"),
            "CustomBoxLocation": _read_registry(config.REGISTRY_KEY, config.REGISTRY_ROOT_VALUE),
            "BannedProcessNames": _read_registry(config.REGISTRY_KEY, "BannedProcessNames"),
            "LongPathsEnabled": _read_registry(
                r"SYSTEM\CurrentControlSet\Control\FileSystem", "LongPathsEnabled"
            ),
        },
        "data_dir": _describe_data_dir(data_dir),
    }
    if with_db_schema:
        try:
            info["sync_db"] = boxdb.describe_schema(data_dir)
        except boxdb.BoxDbUnavailable as exc:
            info["sync_db"] = {"error": str(exc)}
    return info
