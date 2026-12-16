"""Box Drive のローカル DB（sync.db）から、URL・ID・SHA1 を補完する。

非公式の内部仕様に依存する。想定と違えば BoxDbUnavailable を送出し、呼び出し側は
補完なしで続行する。元の DB は SQLite では開かず、一時フォルダへのコピーだけを開く。
"""

from __future__ import annotations

import contextlib
import functools
import os
import shutil
import sqlite3
import tempfile
import time
import unicodedata
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from . import config, csvio, schema


class BoxDbUnavailable(Exception):
    """sync.db を使えない。メッセージが理由。"""


def default_data_dir() -> str:
    return os.path.join(os.environ.get("LOCALAPPDATA", ""), *config.DB_DIR_PARTS)


def _signature(source: str) -> Dict[str, Tuple[int, int]]:
    signature = {}
    for suffix in config.DB_COPY_SUFFIXES:
        try:
            st = os.stat(source + suffix)
        except FileNotFoundError:
            continue
        signature[suffix] = (st.st_size, st.st_mtime_ns)
    return signature


def _copy_once(source: str, target: str) -> sqlite3.Connection:
    for suffix in config.DB_COPY_SUFFIXES + ("-shm",):
        with contextlib.suppress(FileNotFoundError):
            os.remove(target + suffix)

    before = _signature(source)
    for suffix in before:
        shutil.copyfile(source + suffix, target + suffix)
    if _signature(source) != before:
        raise BoxDbUnavailable("コピー中に sync.db が更新されました")

    conn = sqlite3.connect(target)
    try:
        result = conn.execute("PRAGMA quick_check").fetchone()
        if not result or result[0] != "ok":
            raise BoxDbUnavailable("コピーした sync.db が整合していません: %s" % (result,))
    except BaseException:
        conn.close()
        raise
    return conn


@contextlib.contextmanager
def open_copy(data_dir: str) -> Iterator[sqlite3.Connection]:
    """sync.db のコピーを開く。抜けるときにコピーは削除する。"""
    source = os.path.join(data_dir, config.DB_FILE)
    if not os.path.isfile(source):
        raise BoxDbUnavailable("%s がありません" % source)

    with tempfile.TemporaryDirectory(prefix="box-inventory-") as tmp:
        target = os.path.join(tmp, config.DB_FILE)
        reason = ""
        for attempt in range(config.DB_COPY_ATTEMPTS):
            if attempt:
                time.sleep(config.DB_COPY_RETRY_SEC)
            try:
                conn = _copy_once(source, target)
                break
            except (OSError, sqlite3.Error, BoxDbUnavailable) as exc:
                reason = "%s: %s" % (type(exc).__name__, exc)
        else:
            raise BoxDbUnavailable(
                "sync.db を %d 回試してもコピーできませんでした（%s）" % (config.DB_COPY_ATTEMPTS, reason)
            )
        try:
            yield conn
        finally:
            conn.close()  # Windows では、閉じないと一時フォルダを消せない


def _quote_identifier(name: str) -> str:
    return '"%s"' % name.replace('"', '""')


def _name_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _id_variants(value: Any) -> Tuple[Any, Any]:
    """ID の列が TEXT でも INTEGER でも一致するように、両方の型で問い合わせる。"""
    text = str(value)
    return (text, int(text)) if text.isdecimal() else (text, text)


class Resolver:
    """相対パスから、box_item のアイテム ID と SHA1 を引く。"""

    def __init__(self, conn: sqlite3.Connection, top_level_names: Set[str]):
        self._conn = conn
        columns = [row[1] for row in conn.execute(
            "PRAGMA table_info(%s)" % _quote_identifier(config.DB_TABLE)
        )]
        if not columns:
            raise BoxDbUnavailable("sync.db に %s テーブルがありません" % config.DB_TABLE)
        required = (config.DB_COL_ID, config.DB_COL_PARENT, config.DB_COL_NAME)
        missing = [c for c in required if c not in columns]
        if missing:
            raise BoxDbUnavailable(
                "%s テーブルに想定した列がありません: %s" % (config.DB_TABLE, ", ".join(missing))
            )
        sha1_columns = [c for c in columns if "sha1" in c.casefold()]
        sha1 = _quote_identifier(sha1_columns[0]) if len(sha1_columns) == 1 else "NULL"

        table = _quote_identifier(config.DB_TABLE)
        parent = _quote_identifier(config.DB_COL_PARENT)
        conn.execute("CREATE INDEX IF NOT EXISTS box_inventory_parent ON %s(%s)" % (table, parent))
        conn.commit()
        conn.execute("PRAGMA query_only = ON")
        self._children_sql = "SELECT %s, %s, %s FROM %s WHERE %s IN (?, ?)" % (
            _quote_identifier(config.DB_COL_ID), _quote_identifier(config.DB_COL_NAME),
            sha1, table, parent,
        )
        self._children = functools.lru_cache(maxsize=512)(self._load_children)
        self._root_id = self._find_root(top_level_names)
        self._folder_ids: Dict[str, Optional[str]] = {"": self._root_id}

    def _load_children(self, parent_id: str) -> Dict[str, List[Tuple[str, str]]]:
        children: Dict[str, List[Tuple[str, str]]] = {}
        for item_id, name, sha1 in self._conn.execute(self._children_sql, _id_variants(parent_id)):
            if item_id is None or name is None:
                continue
            children.setdefault(_name_key(str(name)), []).append((str(item_id), str(sha1 or "")))
        return children

    def _score(self, root_id: str, names: Set[str]) -> int:
        children = self._children(root_id)
        return sum(1 for name in names if _name_key(name) in children)

    def _find_root(self, names: Set[str]) -> str:
        if not names or self._score(config.DB_ROOT_ID, names):
            return config.DB_ROOT_ID
        # ルートの ID が 0 ではない場合: 親が表に無い行の、親の値を候補にする
        table = _quote_identifier(config.DB_TABLE)
        parent = _quote_identifier(config.DB_COL_PARENT)
        item = _quote_identifier(config.DB_COL_ID)
        candidates = [str(row[0]) for row in self._conn.execute(
            "SELECT DISTINCT %s FROM %s WHERE %s IS NOT NULL AND CAST(%s AS TEXT) NOT IN "
            "(SELECT CAST(%s AS TEXT) FROM %s WHERE %s IS NOT NULL) LIMIT 1000"
            % (parent, table, parent, parent, item, table, item)
        )]
        scored = sorted(((self._score(c, names), c) for c in candidates), reverse=True)
        if scored and scored[0][0] and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            return scored[0][1]
        raise BoxDbUnavailable("sync.db の中で、Box フォルダのルートを特定できませんでした")

    def _folder_id(self, relative: str) -> Optional[str]:
        if relative in self._folder_ids:
            return self._folder_ids[relative]
        parent, _, name = relative.rpartition("/")
        parent_id = self._folder_id(parent)
        found = None
        if parent_id is not None:
            matches = self._children(parent_id).get(_name_key(name), [])
            if len(matches) == 1:
                found = matches[0][0]
        self._folder_ids[relative] = found
        return found

    def resolve(self, relative: str) -> Tuple[str, str, str]:
        """(突合結果, ID, SHA1) を返す。"""
        parent, _, name = relative.rpartition("/")
        parent_id = self._folder_id(parent)
        if parent_id is None:
            return schema.DB_UNMATCHED, "", ""
        matches = self._children(parent_id).get(_name_key(name), [])
        if not matches:
            return schema.DB_UNMATCHED, "", ""
        if len(matches) > 1:
            return schema.DB_AMBIGUOUS, "", ""
        return schema.DB_MATCHED, matches[0][0], matches[0][1]


def build_url(base_url: str, item_type: str, name: str, item_id: str) -> str:
    if item_type == schema.FOLDER:
        kind = "folder"
    elif name.casefold().endswith(config.BOX_NOTE_SUFFIX):
        kind = "notes"
    else:
        kind = "file"
    return "%s/%s/%s" % (base_url.rstrip("/"), kind, item_id)


def enrich(source_path: str, target_path: str, data_dir: str, base_url: str,
           csv_safe: bool = True) -> Dict[str, int]:
    """source_path の CSV に URL・ID・SHA1 を足したものを、target_path に作る。

    突合結果の件数を返す。target_path は、全行を書き終えてから一度の置き換えで現れる。
    失敗したときは何も作らない。
    """
    def rows() -> Iterator[Dict[str, str]]:
        return csvio.read_rows(source_path, schema.INVENTORY_COLUMNS, csv_safe)

    top_level = {row["relative_path"].split("/", 1)[0] for row in rows()}
    counts = {schema.DB_MATCHED: 0, schema.DB_UNMATCHED: 0, schema.DB_AMBIGUOUS: 0}
    output = target_path + ".enriching"
    try:
        with open_copy(data_dir) as conn:
            resolver = Resolver(conn, top_level)
            with open(output, "wb") as f:
                writer = csvio.RowWriter(f, schema.INVENTORY_COLUMNS, csv_safe)
                writer.write_header()
                for row in rows():
                    match, item_id, sha1 = resolver.resolve(row["relative_path"])
                    counts[match] += 1
                    row["db_match"] = match
                    row["box_id"] = item_id
                    row["box_url"] = (
                        build_url(base_url, row["item_type"], row["name"], item_id) if item_id else ""
                    )
                    row["sha1"] = sha1 if row["item_type"] == schema.FILE else ""
                    writer.write(row)
        os.replace(output, target_path)
    except sqlite3.Error as exc:
        raise BoxDbUnavailable("sync.db を読めませんでした: %s" % exc)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.remove(output)
    return counts


def describe_schema(data_dir: str) -> Dict[str, Any]:
    """--check-env 用。テーブル名と box_item の列名だけを返す（行の中身は読まない）。"""
    with open_copy(data_dir) as conn:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )]
        columns = [
            {"name": row[1], "type": row[2]}
            for row in conn.execute("PRAGMA table_info(%s)" % _quote_identifier(config.DB_TABLE))
        ]
    return {"tables": tables, config.DB_TABLE + "_columns": columns}
