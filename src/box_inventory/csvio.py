"""CSV の読み書きと、数式インジェクション対策のエスケープ。"""

from __future__ import annotations

import codecs
import csv
import io
from typing import BinaryIO, Dict, Iterable, Iterator, Mapping, Sequence, Tuple

Columns = Sequence[Tuple[str, str]]  # (内部名, ヘッダー)

# 表計算ソフトが数式として解釈しうる先頭文字。全角は日本語環境向け（OWASP CSV Injection）。
_FORMULA_LEADS = frozenset("=+-@＝＋－＠\t\r\n")
_QUOTE = "'"


class CsvFormatError(Exception):
    """CSV が、このツールの出力として読めない。"""


def escape(value: str) -> str:
    # 元から ' で始まる値もエスケープする。unescape が必ず元の値に戻せるようにするため。
    if value and (value[0] in _FORMULA_LEADS or value[0] == _QUOTE):
        return _QUOTE + value
    return value


def unescape(value: str) -> str:
    if value.startswith(_QUOTE):
        return value[1:]
    return value


class RowWriter:
    """バイナリのファイルに CSV の行を書く。

    テキストモードを使わないのは、再開のために f.tell() を正確なバイト位置として
    使いたいから。
    """

    def __init__(self, f: BinaryIO, columns: Columns, csv_safe: bool = True):
        self._f = f
        self._keys = [key for key, _ in columns]
        self._headers = [header for _, header in columns]
        self._csv_safe = csv_safe
        self._buf = io.StringIO(newline="")
        self._writer = csv.writer(self._buf, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
        self.rows_written = 0

    def _emit(self, cells: Iterable[str]) -> None:
        self._writer.writerow(cells)
        # ファイル名に不正なサロゲートが含まれていても、行を落とさない
        self._f.write(self._buf.getvalue().encode("utf-8", "backslashreplace"))
        self._buf.seek(0)
        self._buf.truncate()

    def write_header(self) -> None:
        self._f.write(codecs.BOM_UTF8)
        self._emit(self._headers)

    def write(self, record: Mapping[str, object]) -> None:
        cells = []
        for key in self._keys:
            value = record.get(key, "")
            text = "" if value is None else str(value)
            cells.append(escape(text) if self._csv_safe else text)
        self._emit(cells)
        self.rows_written += 1


def read_rows(
    path: str,
    columns: Columns,
    csv_safe: bool = True,
    required: Iterable[str] = (),
) -> Iterator[Dict[str, str]]:
    """CSV を読み、内部名をキーにした dict を 1 行ずつ返す。"""
    key_by_header = {header: key for key, header in columns}
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if header is None:
                raise CsvFormatError("ファイルが空です: %s" % path)
            keys = [key_by_header.get(h) for h in header]
            missing = [
                h for key, h in columns if key in set(required) and key not in keys
            ]
            if missing:
                raise CsvFormatError("必須の列がありません（%s）: %s" % ("、".join(missing), path))
            for cells in reader:
                record = {key: "" for key, _ in columns}
                for key, value in zip(keys, cells):
                    if key is not None:
                        record[key] = unescape(value) if csv_safe else value
                yield record
    except UnicodeDecodeError:
        raise CsvFormatError(
            "UTF-8 として読めません（Excel で別の形式に保存し直した可能性があります）: %s" % path
        )
    except csv.Error as exc:
        raise CsvFormatError("CSV として読めません（%s）: %s" % (exc, path))
