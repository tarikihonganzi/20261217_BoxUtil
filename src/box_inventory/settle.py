"""読み込み途中のフォルダへの備え。

Box Drive は、フォルダの中身を取得している間も列挙に答え、その間は 0 件や一部しか返さない。
そこで走査を繰り返し、2 回続けて同じ中身になった回の一覧だけを採用する。

ここにあるのは、回ごとの作業ファイルと、回どうしの比較。繰り返しの制御は cli が行う。
"""

from __future__ import annotations

import glob
import os
from typing import List, Set, Tuple

from . import csvio, schema

_PASS_FILE = "inventory.pass%s.partial"

Listing = Set[Tuple[str, str, str]]  # (種別, 相対パス, 取得結果)


def pass_path(out_dir: str, number: int) -> str:
    return os.path.join(out_dir, _PASS_FILE % number)


def remove_pass_files(out_dir: str) -> None:
    for path in glob.glob(os.path.join(glob.escape(out_dir), _PASS_FILE % "*")):
        os.remove(path)


def read_listing(path: str, csv_safe: bool) -> Listing:
    """何が見えたか。サイズや更新日時は含めない（編集が続いていても、読み込みは終わりうる）。"""
    rows = csvio.read_rows(path, schema.INVENTORY_COLUMNS, csv_safe)
    return {(row["item_type"], row["relative_path"], row["scan_status"]) for row in rows}


def changed_folders(before: Listing, after: Listing) -> List[str]:
    """中身が変わったフォルダ。Box フォルダの直下は空文字列。"""
    return sorted({path.rpartition("/")[0] for _, path, _ in before ^ after})
