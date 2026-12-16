"""中断と再開（仕様書 FR-12、T-06）。"""

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import unittest
from unittest import mock

from box_inventory import boxdb, cli, config, csvio, scanner, settle

from .support import PACKAGE_DIR, TempDirTest, read_inventory, run_cli


def without_scan_time(rows):
    return [{k: v for k, v in row.items() if k != "scanned_at"} for row in rows]


class Crash(Exception):
    pass


class ResumeTest(TempDirTest):
    def setUp(self):
        super().setUp()
        for d in range(20):
            for f in range(3):
                self.make_file("dir%02d/sub/file%d.txt" % (d, f), b"x" * f)
        self.expected = without_scan_time(self.scan())
        self.partial = os.path.join(self.tmp, "inventory.csv.partial")
        self.saved = []
        patcher = mock.patch.object(config, "CHECKPOINT_EVERY_DIRS", 5)
        patcher.start()
        self.addCleanup(patcher.stop)

    def new_scanner(self, should_stop=lambda: False):
        options = scanner.ScanOptions(root=self.root, retries=0, slow_dir_sec=0)
        return scanner.Scanner(options, self.partial, self.saved.append, should_stop)

    def finish(self):
        s = self.new_scanner()
        self.assertTrue(s.run(self.saved[-1]))
        return without_scan_time(read_inventory(self.partial))

    def crash_after(self, folders):
        s = self.new_scanner()
        self.saved.append(s.start())
        real = s._process
        done = []

        def process(stack, writer):
            if len(done) == folders:
                raise Crash
            done.append(None)
            return real(stack, writer)

        with mock.patch.object(s, "_process", process), self.assertRaises(Crash):
            s.run(self.saved[-1])

    def test_crash_before_the_first_checkpoint(self):
        self.crash_after(3)
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(self.finish(), self.expected)

    def test_crash_with_rows_written_after_the_last_checkpoint(self):
        self.crash_after(23)
        self.assertGreater(os.path.getsize(self.partial), self.saved[-1].offset)
        self.assertEqual(self.finish(), self.expected)

    def test_half_written_row_is_discarded(self):
        self.crash_after(12)
        with open(self.partial, "ab") as f:
            f.write(b'"\xe3\x83\x95\xe3\x82\xa1","half a ro')
        self.assertEqual(self.finish(), self.expected)

    def test_graceful_stop(self):
        calls = []

        def stop_after_eight():
            calls.append(None)
            return len(calls) > 8

        s = self.new_scanner(stop_after_eight)
        self.saved.append(s.start())
        self.assertFalse(s.run(self.saved[-1]))
        self.assertTrue(self.saved[-1].stack)
        self.assertEqual(self.finish(), self.expected)

    def test_csv_shorter_than_the_checkpoint_is_refused(self):
        self.crash_after(12)
        with open(self.partial, "r+b") as f:
            f.truncate(10)
        with self.assertRaises(csvio.CsvFormatError):
            self.new_scanner().run(self.saved[-1])


class CliResumeTest(TempDirTest):
    def setUp(self):
        super().setUp()
        for d in range(12):
            self.make_file("dir%02d/file.txt" % d)
        self.out = os.path.join(self.tmp, "out")

    def run_until_stopped(self):
        calls = []

        def should_stop():
            calls.append(None)
            return len(calls) > 5

        handler = mock.patch.object(cli, "_install_stop_handler",
                                    return_value=(should_stop, lambda: None))
        with handler, mock.patch("sys.stderr"):
            return cli.main(self.args())

    def args(self):
        return ["--root", self.root, "--out-dir", self.out, "--slow-dir-sec", "0",
                "--settle-sec", "0"]

    def test_interrupted_run_leaves_no_finished_looking_csv(self):
        self.assertEqual(self.run_until_stopped(), 4)
        self.assertFalse(os.path.exists(os.path.join(self.out, "inventory.csv")))
        self.assertFalse(os.path.exists(os.path.join(self.out, "run_summary.json")))
        self.assertTrue(os.path.exists(settle.pass_path(self.out, 1)))
        self.assertTrue(os.path.exists(os.path.join(self.out, "state.json")))

    def test_resume_completes_the_run(self):
        self.run_until_stopped()
        with mock.patch("sys.stderr"):
            self.assertEqual(cli.main(["--resume", self.out]), 0)
        rows = read_inventory(os.path.join(self.out, "inventory.csv"))
        self.assertEqual(without_scan_time(rows), without_scan_time(self.scan()))
        self.assertFalse(os.path.exists(os.path.join(self.out, "state.json")))
        self.assertFalse(os.path.exists(settle.pass_path(self.out, 1)))
        self.assertFalse(os.path.exists(settle.pass_path(self.out, 2)))

    def test_crash_in_the_middle_of_reading_again(self):
        real = scanner.Scanner._process
        second_pass = []

        def process(s, stack, writer):
            if s._partial == settle.pass_path(self.out, 2):
                second_pass.append(None)
                if len(second_pass) == 6:
                    raise Crash
            return real(s, stack, writer)

        with mock.patch.object(scanner.Scanner, "_process", process), mock.patch("sys.stderr"):
            self.assertEqual(cli.main(self.args()), 5)
        self.assertFalse(os.path.exists(os.path.join(self.out, "inventory.csv")))
        with mock.patch("sys.stderr"):
            self.assertEqual(cli.main(["--resume", self.out]), 0)
        rows = read_inventory(os.path.join(self.out, "inventory.csv"))
        self.assertEqual(without_scan_time(rows), without_scan_time(self.scan()))

    def test_resume_after_the_csv_was_finalized(self):
        """inventory.csv に改名した後、サマリを書く前に落ちた場合。"""
        with mock.patch("box_inventory.summary.summarize", side_effect=Crash), mock.patch("sys.stderr"):
            code = cli.main(self.args())
        self.assertEqual(code, 5)
        self.assertTrue(os.path.exists(os.path.join(self.out, "inventory.csv")))
        with mock.patch("sys.stderr"):
            self.assertEqual(cli.main(["--resume", self.out]), 0)
        self.assertTrue(os.path.exists(os.path.join(self.out, "run_summary.json")))
        self.assertTrue(os.path.exists(os.path.join(self.out, "folders_summary.csv")))


class StopHandlerTest(unittest.TestCase):
    def test_first_ctrl_c_requests_a_stop_and_the_second_stops_immediately(self):
        should_stop, restore = cli._install_stop_handler()
        self.addCleanup(restore)
        handler = signal.getsignal(signal.SIGINT)
        self.assertFalse(should_stop())
        with self.assertLogs("box_inventory", "WARNING"):
            handler(signal.SIGINT, None)
        self.assertTrue(should_stop())
        with self.assertRaises(KeyboardInterrupt):
            handler(signal.SIGINT, None)


class KilledProcessTest(TempDirTest):
    """走査中のプロセスを強制終了しても、再開すれば中断なしと同じ一覧になる。"""

    def test_kill_then_resume(self):
        for d in range(160):
            self.make_file("dir%03d/file.txt" % d, b"x")
        expected = without_scan_time(self.scan())
        out = os.path.join(self.tmp, "out")
        state_path = os.path.join(out, "state.json")

        process = subprocess.Popen(
            [sys.executable, "-B", PACKAGE_DIR, "--root", self.root, "--out-dir", out,
             "--delay-ms", "40", "--settle-sec", "0"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 60
            while True:
                self.assertIsNone(process.poll(), "強制終了する前に、走査が終わってしまった")
                self.assertLess(time.monotonic(), deadline, "チェックポイントが書かれなかった")
                try:
                    with open(state_path, encoding="utf-8") as f:
                        stack = json.load(f)["checkpoint"]["stack"]
                except (OSError, ValueError, KeyError):
                    stack = None
                if stack and 1 < len(stack) < 160:
                    break
                time.sleep(0.05)
        finally:
            process.kill()
            process.wait()

        self.assertFalse(os.path.exists(os.path.join(out, "inventory.csv")))
        result = run_cli("--resume", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(without_scan_time(read_inventory(os.path.join(out, "inventory.csv"))), expected)


class CrashAfterDbEnrichmentTest(TempDirTest):
    def test_no_rows_are_lost(self):
        """補完済みの CSV を、補完前の再開位置で切り詰めてはいけない。"""
        for i in range(30):
            self.make_file("file%02d.txt" % i)
        data_dir = os.path.join(self.tmp, "data")
        os.mkdir(data_dir)
        conn = sqlite3.connect(os.path.join(data_dir, "sync.db"))
        conn.execute("CREATE TABLE box_item (box_id TEXT, parent_item_id TEXT, name TEXT)")
        conn.executemany("INSERT INTO box_item VALUES (?, '0', ?)",
                         [(str(1000 + i), "file%02d.txt" % i) for i in range(30)])
        conn.commit()
        conn.close()

        out = os.path.join(self.tmp, "out")
        real = boxdb.enrich

        def enrich_then_crash(*args, **kwargs):
            real(*args, **kwargs)
            raise Crash

        with mock.patch.object(boxdb, "enrich", enrich_then_crash), mock.patch("sys.stderr"):
            code = cli.main(["--root", self.root, "--out-dir", out, "--use-box-db",
                             "--box-data-dir", data_dir, "--slow-dir-sec", "0",
                             "--settle-sec", "0"])
        self.assertEqual(code, 5)

        with mock.patch("sys.stderr"):
            self.assertEqual(cli.main(["--resume", out]), 0)
        rows = read_inventory(os.path.join(out, "inventory.csv"))
        self.assertEqual([r["relative_path"] for r in rows], ["file%02d.txt" % i for i in range(30)])
        self.assertEqual({r["db_match"] for r in rows}, {"一致"})
        self.assertFalse(os.path.exists(settle.pass_path(out, 2)))
