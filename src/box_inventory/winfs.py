"""Windows のファイルシステムに固有の処理。"""

from __future__ import annotations

import math
import os
import stat
import time
from datetime import datetime, timedelta
from typing import Any, Optional

IS_WINDOWS = os.name == "nt"

# https://learn.microsoft.com/en-us/windows/win32/fileio/file-attribute-constants
ATTR_DIRECTORY = 0x00000010
ATTR_REPARSE_POINT = 0x00000400
ATTR_OFFLINE = 0x00001000
ATTR_PINNED = 0x00080000
ATTR_RECALL_ON_DATA_ACCESS = 0x00400000

# リパースタグのこのビットが立っていれば、「別の場所を指す名前」（ジャンクション、
# シンボリックリンクなど）。Cloud Files のプレースホルダーもリパースポイントだが、
# このビットは立っていない。
NAME_SURROGATE_BIT = 0x20000000

_EXTENDED_PREFIX = "\\\\?\\"


def extended_path(abs_path: str) -> str:
    """絶対パスに \\\\?\\ を付ける。

    260 文字の制限と、「報告.」が「報告」に正規化される問題を避けるため。
    """
    if not IS_WINDOWS or abs_path.startswith(_EXTENDED_PREFIX):
        return abs_path
    if abs_path.startswith("\\\\"):
        return _EXTENDED_PREFIX + "UNC\\" + abs_path[2:]
    return _EXTENDED_PREFIX + abs_path


def join_relative(base: str, relative: str) -> str:
    """base に、/ 区切りの相対パスをつなぐ。

    os.path.abspath などの正規化は通さない（末尾のピリオドが落ちるため）。
    """
    if not relative:
        return base
    return base.rstrip(os.sep) + os.sep + relative.replace("/", os.sep)


def is_directory(st: Any) -> bool:
    attrs = getattr(st, "st_file_attributes", None)
    if attrs is not None:
        return bool(attrs & ATTR_DIRECTORY)
    return stat.S_ISDIR(st.st_mode)


def is_link(st: Any) -> bool:
    """別の場所を指すアイテムか。True のフォルダは辿らない。"""
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    if not attrs & ATTR_REPARSE_POINT:
        return False
    return bool(getattr(st, "st_reparse_tag", 0) & NAME_SURROGATE_BIT)


def created_timestamp(st: Any) -> Optional[float]:
    value = getattr(st, "st_birthtime", None)
    if value is None and IS_WINDOWS:
        value = st.st_ctime  # Python 3.11 までの Windows では、st_ctime が作成日時
    return value


def format_timestamp(timestamp: Optional[float]) -> str:
    """ローカル時刻の YYYY-MM-DD HH:MM:SS。表せない値は空文字。"""
    if timestamp is None:
        return ""
    seconds = math.floor(timestamp)
    try:
        t = time.localtime(seconds)
        parts = (t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec)
    except (OSError, OverflowError, ValueError):
        # Windows の localtime は 1970 年より前を扱えないことがある
        try:
            d = datetime(1970, 1, 1) + timedelta(seconds=seconds - time.timezone)
        except (OverflowError, ValueError):
            return ""
        parts = (d.year, d.month, d.day, d.hour, d.minute, d.second)
    return "%04d-%02d-%02d %02d:%02d:%02d" % parts


def is_online_only(attrs: int) -> bool:
    return bool(attrs & (ATTR_RECALL_ON_DATA_ACCESS | ATTR_OFFLINE))


def is_pinned(attrs: int) -> bool:
    return bool(attrs & ATTR_PINNED)
