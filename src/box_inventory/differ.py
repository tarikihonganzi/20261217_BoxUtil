"""2 つの inventory.csv を比べて、CREATE / UPDATE / DELETE を求める。"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from . import csvio, scanner, schema

RUN_SUMMARY_FILE = "run_summary.json"
INVENTORY_FILE = "inventory.csv"

_TIME_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
_REQUIRED = ("item_type", "relative_path", "modified_at", "size_bytes")


@dataclass(frozen=True)
class Scope:
    """1 回の走査が見た範囲。"""

    subpaths: Tuple[str, ...] = ()
    excludes: Tuple[str, ...] = ()
    max_depth: Optional[int] = None

    def contains(self, relative: str) -> bool:
        if self.max_depth is not None and scanner.depth_of(relative) > self.max_depth:
            return False
        if scanner.path_or_ancestor_excluded(relative, self.excludes):
            return False
        if not self.subpaths:
            return True
        key = path_key(relative)
        return any(_is_same_or_under(key, path_key(s)) for s in self.subpaths)

    def roots(self) -> Tuple[str, ...]:
        return tuple(path_key(s) for s in self.subpaths) or ("",)


@dataclass(frozen=True)
class Meta:
    """run_summary.json のうち、比較に使う部分。"""

    root: str
    scope: Scope
    csv_safe: bool = True
    utc_offset_minutes: Optional[int] = None

    @classmethod
    def from_summary(cls, data: Dict[str, Any]) -> "Meta":
        scan = data["scan"]
        return cls(
            root=scan["root"],
            scope=Scope(tuple(scan["subpaths"]), tuple(scan["excludes"]), scan["max_depth"]),
            csv_safe=bool(data["csv_safe"]),
            utc_offset_minutes=data.get("utc_offset_minutes"),
        )


class Item(NamedTuple):
    path: str
    item_type: str
    modified_at: str
    size: str
    url: str
    scanned_at: str
    status: str


@dataclass
class Inventory:
    items: Dict[str, Item]  # path_key -> Item
    meta: Optional[Meta]
    duplicates: int = 0


@dataclass
class DiffResult:
    changes: List[Dict[str, str]]
    pending: int = 0  # 判定保留
    out_of_scope: int = 0  # 比較対象外
    uncomparable: int = 0  # 比較不可
    warnings: List[str] = field(default_factory=list)

    def counts(self) -> Dict[str, int]:
        result = {schema.CREATE: 0, schema.UPDATE: 0, schema.DELETE: 0}
        for change in self.changes:
            result[change["change_type"]] += 1
        result.update(pending=self.pending, out_of_scope=self.out_of_scope,
                      uncomparable=self.uncomparable)
        return result


def path_key(relative: str) -> str:
    return unicodedata.normalize("NFC", relative).casefold()


def _is_same_or_under(key: str, ancestor: str) -> bool:
    return not ancestor or key == ancestor or key.startswith(ancestor + "/")


def read_meta(inventory_path: str) -> Optional[Meta]:
    """inventory.csv と同じフォルダの run_summary.json を読む。無ければ None。"""
    path = os.path.join(os.path.dirname(os.path.abspath(inventory_path)), RUN_SUMMARY_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            return Meta.from_summary(json.load(f))
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError) as exc:
        raise csvio.CsvFormatError("%s を読めません: %s" % (path, exc))


def load(inventory_path: str, meta: Optional[Meta] = None) -> Inventory:
    if meta is None:
        meta = read_meta(inventory_path)
    csv_safe = meta.csv_safe if meta else True
    items: Dict[str, Item] = {}
    duplicates = 0
    rows = csvio.read_rows(inventory_path, schema.INVENTORY_COLUMNS, csv_safe, _REQUIRED)
    for row in rows:
        modified = row["modified_at"]
        if modified and not _TIME_PATTERN.fullmatch(modified):
            raise csvio.CsvFormatError(
                "更新日時が YYYY-MM-DD HH:MM:SS の形ではありません（%s）。\n"
                "Excel で開いて上書き保存した CSV は、比較に使えません: %s"
                % (modified, inventory_path)
            )
        if row["item_type"] not in (schema.FILE, schema.FOLDER):
            raise csvio.CsvFormatError("種別の値が不正です（%s）: %s" % (row["item_type"], inventory_path))
        key = path_key(row["relative_path"])
        if key in items:
            duplicates += 1
            continue
        items[key] = Item(
            row["relative_path"], row["item_type"], modified, row["size_bytes"],
            row["box_url"], row["scanned_at"], row["scan_status"],
        )
    return Inventory(items, meta, duplicates)


def _empty_roots(inventory: Inventory, scope: Scope) -> List[str]:
    """走査の起点のうち、中身が 1 件も無かったもの。"""
    empty = []
    for root in scope.roots():
        if not any(key != root and _is_same_or_under(key, root) for key in inventory.items):
            empty.append(root)
    return empty


def _absence_is_certain(key: str, other: Inventory, empty_roots: Iterable[str]) -> bool:
    """other に key が無いことを、「そこには無かった」と言い切れるか。"""
    for root in empty_roots:
        if key != root and _is_same_or_under(key, root):
            return False
    parent = key.rpartition("/")[0]
    while parent:
        item = other.items.get(parent)
        if item is not None:
            return item.item_type == schema.FILE or item.status == schema.OK
        parent = parent.rpartition("/")[0]
    return True


def _same_time(a: str, b: str, a_offset: Optional[int], b_offset: Optional[int]) -> bool:
    if a_offset is None or b_offset is None or a_offset == b_offset:
        return a == b
    fmt = "%Y-%m-%d %H:%M:%S"
    a_utc = datetime.strptime(a, fmt) - timedelta(minutes=a_offset)
    b_utc = datetime.strptime(b, fmt) - timedelta(minutes=b_offset)
    return a_utc == b_utc


def _change(change_type: str, reason: str, prev: Optional[Item], curr: Optional[Item],
            now: str) -> Dict[str, str]:
    subject = curr if change_type != schema.DELETE else prev
    assert subject is not None
    parent, _, name = subject.path.rpartition("/")
    is_file = subject.item_type == schema.FILE
    show_prev = prev if change_type != schema.CREATE else None
    show_curr = curr if change_type != schema.DELETE else None
    return {
        "change_type": change_type,
        "item_type": subject.item_type,
        "relative_path": subject.path,
        "parent_path": parent,
        "name": name,
        "extension": os.path.splitext(name)[1].lstrip(".").lower() if is_file else "",
        "prev_modified_at": show_prev.modified_at if show_prev else "",
        "curr_modified_at": show_curr.modified_at if show_curr else "",
        "prev_size_bytes": show_prev.size if show_prev else "",
        "curr_size_bytes": show_curr.size if show_curr else "",
        "reason": reason,
        "box_url": subject.url,
        "prev_scanned_at": show_prev.scanned_at if show_prev else "",
        "curr_scanned_at": show_curr.scanned_at if show_curr else now,
    }


def compare(prev: Inventory, curr: Inventory, now: str) -> DiffResult:
    result = DiffResult(changes=[])

    if prev.meta is None:
        result.warnings.append("前回の run_summary.json が無いため、今回と同じ走査範囲とみなします")
    if curr.meta is None:
        result.warnings.append("今回の run_summary.json が無いため、前回と同じ走査範囲とみなします")
    prev_meta, curr_meta = prev.meta or curr.meta, curr.meta or prev.meta
    prev_scope = prev_meta.scope if prev_meta else Scope()
    curr_scope = curr_meta.scope if curr_meta else Scope()
    if prev_meta and curr_meta:
        if os.path.normcase(prev_meta.root) != os.path.normcase(curr_meta.root):
            result.warnings.append(
                "Box フォルダの場所が前回と違います: %s → %s" % (prev_meta.root, curr_meta.root)
            )
        if prev_scope != curr_scope:
            result.warnings.append("走査条件が前回と違います。両方が見た範囲だけを比べます")
    for label, inventory in (("前回", prev), ("今回", curr)):
        if inventory.duplicates:
            result.warnings.append(
                "%sの CSV に、大文字小文字や正規化だけが違うパスが %d 件あります。最初の 1 件で比べます"
                % (label, inventory.duplicates)
            )

    prev_empty = _empty_roots(prev, prev_scope)
    curr_empty = _empty_roots(curr, curr_scope)

    for key, old in prev.items.items():
        new = curr.items.get(key)
        if new is None:
            if not curr_scope.contains(old.path):
                result.out_of_scope += 1
            elif _absence_is_certain(key, curr, curr_empty):
                result.changes.append(_change(schema.DELETE, schema.REASON_GONE, old, None, now))
            else:
                result.pending += 1
        elif old.item_type != new.item_type:
            reason = schema.REASON_TYPE_CHANGED
            result.changes.append(_change(schema.DELETE, reason, old, None, now))
            result.changes.append(_change(schema.CREATE, reason, None, new, now))
        elif old.item_type == schema.FILE:
            comparable = (
                old.status == schema.OK and new.status == schema.OK
                and old.modified_at and new.modified_at and old.size and new.size
            )
            if not comparable:
                result.uncomparable += 1
                continue
            time_changed = not _same_time(
                old.modified_at, new.modified_at,
                prev_meta.utc_offset_minutes if prev_meta else None,
                curr_meta.utc_offset_minutes if curr_meta else None,
            )
            size_changed = old.size != new.size
            if time_changed and size_changed:
                reason = schema.REASON_MTIME_AND_SIZE
            elif time_changed:
                reason = schema.REASON_MTIME
            elif size_changed:
                reason = schema.REASON_SIZE
            else:
                continue
            result.changes.append(_change(schema.UPDATE, reason, old, new, now))

    for key, new in curr.items.items():
        if key in prev.items:
            continue
        if not prev_scope.contains(new.path):
            result.out_of_scope += 1
        elif _absence_is_certain(key, prev, prev_empty):
            result.changes.append(_change(schema.CREATE, schema.REASON_NEW, None, new, now))
        else:
            result.pending += 1

    order = {schema.DELETE: 0, schema.CREATE: 1, schema.UPDATE: 2}
    result.changes.sort(
        key=lambda c: (c["relative_path"].casefold(), c["relative_path"], order[c["change_type"]])
    )
    return result


def write_changes(path: str, result: DiffResult, csv_safe: bool = True) -> None:
    with open(path, "wb") as f:
        writer = csvio.RowWriter(f, schema.CHANGES_COLUMNS, csv_safe)
        writer.write_header()
        for change in result.changes:
            writer.write(change)


def find_latest(output_parent: str, root: str, scope: Scope) -> Optional[str]:
    """同じ Box ルート・同じ走査条件で完走した、直近の inventory.csv を返す。"""
    best: Optional[Tuple[str, str, str]] = None
    try:
        names = os.listdir(output_parent)
    except FileNotFoundError:
        return None
    for name in names:
        summary_path = os.path.join(output_parent, name, RUN_SUMMARY_FILE)
        inventory_path = os.path.join(output_parent, name, INVENTORY_FILE)
        if not os.path.isfile(inventory_path):
            continue
        try:
            with open(summary_path, encoding="utf-8") as f:
                data = json.load(f)
            meta = Meta.from_summary(data)
            completed = bool(data["completed"])
            started = str(data["started_at"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if not completed:
            continue
        if os.path.normcase(meta.root) != os.path.normcase(root) or not _same_scope(meta.scope, scope):
            continue
        candidate = (started, name, inventory_path)
        if best is None or candidate > best:
            best = candidate
    return best[2] if best else None


def _same_scope(a: Scope, b: Scope) -> bool:
    def normalized(scope: Scope):
        return (
            sorted(path_key(s) for s in scope.subpaths),
            sorted(path_key(e) for e in scope.excludes),
            scope.max_depth,
        )

    return normalized(a) == normalized(b)
