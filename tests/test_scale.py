"""時間とメモリ（T-07, T-11）。BOX_INVENTORY_SCALE=1 のときだけ走る。"""

import os
import time
import tracemalloc
import unittest

from box_inventory import csvio, differ, schema, summary

from .support import TempDirTest

enabled = unittest.skipUnless(os.environ.get("BOX_INVENTORY_SCALE"), "BOX_INVENTORY_SCALE=1 で実行する")


def report(label, seconds, peak_bytes):
    print("\n  %s: %.1f 秒、メモリのピーク %.0f MB" % (label, seconds, peak_bytes / 1024 / 1024))


@enabled
class ScanScaleTest(TempDirTest):
    def test_100k_files(self):
        folders, per_folder = 200, 500
        for d in range(folders):
            os.mkdir(os.path.join(self.root, "dir%03d" % d))
            for f in range(per_folder):
                open(os.path.join(self.root, "dir%03d" % d, "file%03d.txt" % f), "wb").close()

        started = time.monotonic()
        rows = self.scan()
        scan_seconds = time.monotonic() - started
        self.assertEqual(len(rows), folders * per_folder + folders)
        del rows

        # tracemalloc は処理を遅くするので、時間とは別に測る
        partial = os.path.join(self.tmp, "scan.partial")
        tracemalloc.start()
        counts = summary.summarize(partial, os.path.join(self.tmp, "folders_summary.csv"))
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertEqual(counts["files"], folders * per_folder)
        report("10 万ファイルの走査（読み戻し込み）", scan_seconds, peak)


@enabled
class DiffScaleTest(TempDirTest):
    ROWS = 200_000

    def write(self, name, shift):
        path = os.path.join(self.tmp, name)
        with open(path, "wb") as f:
            writer = csvio.RowWriter(f, schema.INVENTORY_COLUMNS)
            writer.write_header()
            for i in range(shift, self.ROWS + shift):
                writer.write({
                    "item_type": schema.FILE,
                    "relative_path": "部署/プロジェクト/資料_%07d.xlsx" % i,
                    "modified_at": "2026-12-10 09:00:00",
                    "size_bytes": 12345,
                    "scan_status": schema.OK,
                })
        return path

    def test_200k_rows_on_each_side(self):
        prev_path, curr_path = self.write("prev.csv", 0), self.write("curr.csv", 1000)
        tracemalloc.start()
        started = time.monotonic()
        result = differ.compare(differ.load(prev_path), differ.load(curr_path), "2026-12-17 00:00:00")
        seconds = time.monotonic() - started
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        counts = result.counts()
        self.assertEqual((counts["CREATE"], counts["UPDATE"], counts["DELETE"]), (1000, 0, 0))
        self.assertEqual(counts["candidates"], 1000)
        report("20 万行どうしの差分（tracemalloc 有効）", seconds, peak)
