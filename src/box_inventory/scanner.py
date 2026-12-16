"""Box フォルダを走査して、inventory.csv.partial に書き出す。

ファイルの中身は開かない。使うのは、ディレクトリの列挙と、列挙で得られるメタデータだけ。
"""

from __future__ import annotations

import fnmatch
import heapq
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, List, Optional, Sequence, Tuple

from . import config, csvio, schema, winfs

log = logging.getLogger(__name__)


class RootUnreadable(Exception):
    """Box ルート自体を列挙できなかった。"""


@dataclass(frozen=True)
class ScanOptions:
    root: str  # 絶対パス（\\?\ なし）
    subpaths: Tuple[str, ...] = ()
    excludes: Tuple[str, ...] = ()
    max_depth: Optional[int] = None
    csv_safe: bool = True
    use_attrs: bool = False
    retries: int = config.DEFAULT_RETRIES
    delay_ms: int = 0
    slow_dir_sec: int = config.DEFAULT_SLOW_DIR_SEC


@dataclass
class Checkpoint:
    """再開に必要なもの一式。offset までの CSV と stack は、常に整合している。"""

    offset: int
    stack: List[List[Any]]  # [相対パス, 更新日時, 作成日時, 属性]。属性 None は走査の起点
    excluded: int


def normalize_subpaths(values: Iterable[str]) -> Tuple[str, ...]:
    """--subpath を検証して / 区切りにし、他の指定に含まれるものを落とす。"""
    paths = []
    for value in values:
        if value.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", value):
            raise ValueError("--subpath は Box フォルダからの相対パスで指定してください: %s" % value)
        parts = [p for p in value.replace("\\", "/").split("/") if p not in ("", ".")]
        if not parts:
            raise ValueError("--subpath が空です")
        if ".." in parts:
            raise ValueError("--subpath に .. は使えません: %s" % value)
        paths.append("/".join(parts))

    kept: List[str] = []
    for path in sorted(paths, key=lambda p: (p.casefold().split("/"), p)):
        folded = path.casefold()
        if any(folded == k.casefold() or folded.startswith(k.casefold() + "/") for k in kept):
            continue
        kept.append(path)
    return tuple(kept)


def normalize_excludes(values: Iterable[str]) -> Tuple[str, ...]:
    patterns = (v.replace("\\", "/").strip("/") for v in values)
    return tuple(p for p in patterns if p)


def matches_exclude(relative: str, patterns: Sequence[str]) -> bool:
    folded = relative.casefold()
    return any(fnmatch.fnmatchcase(folded, p.casefold()) for p in patterns)


def path_or_ancestor_excluded(relative: str, patterns: Sequence[str]) -> bool:
    parts = relative.split("/")
    return any(matches_exclude("/".join(parts[: i + 1]), patterns) for i in range(len(parts)))


def depth_of(relative: str) -> int:
    return relative.count("/") + 1 if relative else 0


def _describe_error(exc: OSError) -> str:
    code = getattr(exc, "winerror", None)
    label = "WinError %s" % code if code is not None else "errno %s" % exc.errno
    return "%s (%s): %s" % (type(exc).__name__, label, exc.strerror or "")


class _Watchdog:
    """列挙が長引いているフォルダを、待っている間に知らせる。"""

    def __init__(self, interval: int):
        self._interval = interval
        self._current: Optional[Tuple[str, float]] = None
        self._closed = threading.Event()
        self._thread: Optional[threading.Thread] = None
        if interval > 0:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def begin(self, label: str) -> None:
        self._current = (label, time.monotonic())

    def end(self) -> None:
        self._current = None

    def close(self) -> None:
        self._closed.set()
        if self._thread:
            self._thread.join()

    def _run(self) -> None:
        warned: Optional[Tuple[str, float]] = None
        next_at = float(self._interval)
        while not self._closed.wait(min(1.0, self._interval)):
            current = self._current
            if current is None:
                continue
            if current != warned:
                warned, next_at = current, float(self._interval)
            waited = time.monotonic() - current[1]
            if waited >= next_at:
                log.warning("still scanning (%d 秒経過): %s", waited, current[0] or "(ルート)")
                next_at += self._interval


class Scanner:
    def __init__(
        self,
        options: ScanOptions,
        partial_path: str,
        save_checkpoint: Callable[[Checkpoint], None],
        should_stop: Callable[[], bool] = lambda: False,
    ):
        self._opt = options
        self._partial = partial_path
        self._save_checkpoint = save_checkpoint
        self._should_stop = should_stop
        self._root_fs = winfs.extended_path(options.root)
        self._slowest: List[Tuple[float, str]] = []
        self._watchdog: Optional[_Watchdog] = None

    @property
    def slowest_dirs(self) -> List[Tuple[str, float]]:
        ordered = sorted(self._slowest, reverse=True)
        return [(rel or "(ルート)", round(sec, 2)) for sec, rel in ordered]

    def start(self) -> Checkpoint:
        """空の CSV を作り、最初のチェックポイントを返す。"""
        with open(self._partial, "wb") as f:
            csvio.RowWriter(f, schema.INVENTORY_COLUMNS).write_header()
            offset = f.tell()
        roots = self._opt.subpaths or ("",)
        stack: List[List[Any]] = [[rel, "", "", None] for rel in reversed(roots)]
        return Checkpoint(offset=offset, stack=stack, excluded=0)

    def run(self, checkpoint: Checkpoint) -> bool:
        """チェックポイントから走査する。完走したら True、止められたら False。"""
        self._watchdog = _Watchdog(self._opt.slow_dir_sec)
        try:
            with open(self._partial, "r+b") as f:
                if f.seek(0, os.SEEK_END) < checkpoint.offset:
                    raise csvio.CsvFormatError(
                        "%s が、記録された再開位置より短くなっています" % self._partial
                    )
                f.truncate(checkpoint.offset)
                f.seek(checkpoint.offset)
                return self._loop(f, checkpoint)
        finally:
            self._watchdog.close()

    def _loop(self, f: Any, checkpoint: Checkpoint) -> bool:
        writer = csvio.RowWriter(f, schema.INVENTORY_COLUMNS, self._opt.csv_safe)
        stack = [list(item) for item in checkpoint.stack]
        excluded = checkpoint.excluded
        dirs_done = 0
        since_save = 0
        saved_at = reported_at = time.monotonic()

        def save() -> None:
            f.flush()
            os.fsync(f.fileno())
            self._save_checkpoint(Checkpoint(f.tell(), [list(i) for i in stack], excluded))

        while stack:
            if self._should_stop():
                save()
                return False

            excluded += self._process(stack, writer)
            f.flush()
            dirs_done += 1
            since_save += 1

            now = time.monotonic()
            if (
                since_save >= config.CHECKPOINT_EVERY_DIRS
                or now - saved_at >= config.CHECKPOINT_EVERY_SEC
            ):
                save()
                since_save, saved_at = 0, now
            if now - reported_at >= config.PROGRESS_EVERY_SEC:
                log.info(
                    "走査中: %d フォルダ処理、%d 行出力、待ち %d フォルダ",
                    dirs_done, writer.rows_written, len(stack),
                )
                reported_at = now
            if self._opt.delay_ms > 0:
                time.sleep(self._opt.delay_ms / 1000.0)

        save()
        return True

    def _process(self, stack: List[List[Any]], writer: csvio.RowWriter) -> int:
        """スタックから 1 フォルダ取り出して処理する。除外した件数を返す。"""
        relative, modified, created, attrs = stack.pop()
        fs_path = winfs.join_relative(self._root_fs, relative)
        is_scan_root = attrs is None

        if is_scan_root and relative:  # --subpath の起点
            if path_or_ancestor_excluded(relative, self._opt.excludes):
                return 1
            max_depth = self._opt.max_depth
            if max_depth is not None and depth_of(relative) > max_depth:
                return 0
            try:
                st = os.lstat(fs_path)
            except OSError as exc:
                writer.write(self._row(relative, schema.FOLDER, status=schema.ERROR,
                                       error=_describe_error(exc)))
                return 0
            modified, created, attrs = self._times_and_attrs(st)
            if not winfs.is_directory(st):
                writer.write(self._row(relative, schema.FILE, modified, created, attrs,
                                       size=st.st_size))
                return 0
            if max_depth is not None and depth_of(relative) == max_depth:
                writer.write(self._row(relative, schema.FOLDER, modified, created, attrs,
                                       status=schema.NOT_SCANNED))
                return 0

        entries, error = self._list(fs_path, relative)
        if entries is None:
            if not relative:
                raise RootUnreadable(error)
            log.warning("列挙できませんでした: %s: %s", relative, error)
            writer.write(self._row(relative, schema.FOLDER, modified, created, attrs,
                                   status=schema.ERROR, error=error))
            return 0

        if relative:  # Box ルート自体は行にしない
            extra = [schema.W_LARGE_DIR] if len(entries) > config.LARGE_DIR_THRESHOLD else []
            writer.write(self._row(relative, schema.FOLDER, modified, created, attrs,
                                   extra_warnings=extra))

        excluded = 0
        subdirs: List[List[Any]] = []
        child_depth = depth_of(relative) + 1
        for name, st, is_dir_hint, stat_error in entries:
            child = relative + "/" + name if relative else name
            if matches_exclude(child, self._opt.excludes):
                excluded += 1
                continue
            if st is None:
                kind = schema.FOLDER if is_dir_hint else schema.FILE
                writer.write(self._row(child, kind, status=schema.ERROR, error=stat_error))
                continue

            c_modified, c_created, c_attrs = self._times_and_attrs(st)
            link = winfs.is_link(st)
            warnings = [schema.W_LINK] if link else []
            if not winfs.is_directory(st):
                writer.write(self._row(child, schema.FILE, c_modified, c_created, c_attrs,
                                       size=st.st_size, extra_warnings=warnings))
            elif link or (self._opt.max_depth is not None and child_depth >= self._opt.max_depth):
                writer.write(self._row(child, schema.FOLDER, c_modified, c_created, c_attrs,
                                       status=schema.NOT_SCANNED, extra_warnings=warnings))
            else:
                subdirs.append([child, c_modified, c_created, c_attrs])

        stack.extend(reversed(subdirs))  # 名前順に取り出されるように、逆順で積む
        return excluded

    def _list(self, fs_path: str, relative: str):
        """([(名前, stat, フォルダか, stat のエラー)], None) か、(None, エラー文) を返す。"""
        assert self._watchdog is not None
        error = ""
        for attempt in range(self._opt.retries + 1):
            started = time.monotonic()
            self._watchdog.begin(relative)
            try:
                entries = []
                with os.scandir(fs_path) as it:
                    for entry in it:
                        try:
                            # Windows では、列挙で得た情報がそのまま返る。
                            # follow_symlinks=True にすると、ファイルを開きに行くことがある。
                            st = entry.stat(follow_symlinks=False)
                        except OSError as exc:
                            entries.append((entry.name, None, _is_dir_hint(entry),
                                            _describe_error(exc)))
                        else:
                            entries.append((entry.name, st, None, None))
            except OSError as exc:
                error = _describe_error(exc)
            else:
                self._record_duration(relative, time.monotonic() - started)
                entries.sort(key=lambda e: (e[0].casefold(), e[0]))
                return entries, None
            finally:
                self._watchdog.end()
            if attempt < self._opt.retries:
                time.sleep(2 ** attempt)
        return None, error

    def _record_duration(self, relative: str, seconds: float) -> None:
        item = (seconds, relative)
        if len(self._slowest) < 10:
            heapq.heappush(self._slowest, item)
        else:
            heapq.heappushpop(self._slowest, item)

    @staticmethod
    def _times_and_attrs(st: Any) -> Tuple[str, str, int]:
        return (
            winfs.format_timestamp(st.st_mtime),
            winfs.format_timestamp(winfs.created_timestamp(st)),
            int(getattr(st, "st_file_attributes", 0)),
        )

    def _row(
        self,
        relative: str,
        item_type: str,
        modified: str = "",
        created: str = "",
        attrs: Optional[int] = None,
        size: Optional[int] = None,
        status: str = schema.OK,
        error: Optional[str] = None,
        extra_warnings: Sequence[str] = (),
    ) -> dict:
        parent, _, name = relative.rpartition("/")
        is_file = item_type == schema.FILE
        path_length = len(winfs.join_relative(self._opt.root, relative))

        warnings = []
        if path_length >= config.PATH_TOO_LONG_CHARS:
            warnings.append(schema.W_PATH_TOO_LONG)
        if len(name) > config.NAME_TOO_LONG_CHARS:
            warnings.append(schema.W_NAME_TOO_LONG)
        if name.endswith((".", " ")):
            warnings.append(schema.W_TRAILING_DOT_OR_SPACE)
        if name.startswith(" "):
            warnings.append(schema.W_LEADING_SPACE)
        if config.RESERVED_CHARS.intersection(name):
            warnings.append(schema.W_RESERVED_CHAR)
        warnings.extend(extra_warnings)

        state, source = "", ""
        if is_file:
            state, source = schema.UNKNOWN, schema.SOURCE_NONE
            if self._opt.use_attrs and attrs is not None:
                if winfs.is_online_only(attrs):
                    state, source = schema.ONLINE_ONLY, schema.SOURCE_ATTRS
                elif winfs.is_pinned(attrs):
                    state, source = schema.PINNED, schema.SOURCE_ATTRS

        return {
            "item_type": item_type,
            "relative_path": relative,
            "parent_path": parent,
            "name": name,
            "extension": os.path.splitext(name)[1].lstrip(".").lower() if is_file else "",
            "depth": depth_of(relative),
            "size_bytes": size if size is not None else "",
            "modified_at": modified,
            "created_at_local": created,
            "local_state": state,
            "local_state_source": source,
            "attrs_hex": "0x%08X" % attrs if attrs is not None else "",
            "path_length": path_length,
            "warnings": ";".join(warnings),
            "db_match": schema.DB_NOT_APPLICABLE,
            "scan_status": status,
            "error_detail": error or "",
            "scanned_at": winfs.format_timestamp(time.time()),
        }


def _is_dir_hint(entry: Any) -> bool:
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:
        return False
