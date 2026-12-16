"""E2E。実際の起動方法（python src/box_inventory）で実行して、出力と終了コードを確かめる。"""

import json
import os
import sqlite3

from box_inventory import csvio, schema

from .support import TempDirTest, by_path, read_inventory, run_cli


class CliTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.make_file("営業部/見積書.xlsx", b"123")
        self.make_file("営業部/memo.txt", b"hello")
        self.make_file("old.txt", b"bye")
        self.runs = os.path.join(self.tmp, "runs")

    def scan_to(self, name, *args):
        out = os.path.join(self.runs, name)
        result = run_cli("--root", self.root, "--out-dir", out, "--settle-sec", "0", *args)
        return result, out

    def summary_of(self, out):
        with open(os.path.join(out, "run_summary.json"), encoding="utf-8") as f:
            return json.load(f)


class ScanCommandTest(CliTest):
    def test_produces_the_expected_files(self):
        result, out = self.scan_to("r1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertCountEqual(os.listdir(out),
                              ["inventory.csv", "folders_summary.csv", "run_summary.json", "run.log"])

    def test_run_summary(self):
        _, out = self.scan_to("r1")
        data = self.summary_of(out)
        self.assertTrue(data["completed"])
        self.assertEqual(data["counts"]["files"], 3)
        self.assertEqual(data["counts"]["folders"], 1)
        self.assertEqual(data["counts"]["total_size_bytes"], 11)
        self.assertEqual(data["scan"]["root"], self.root)

    def test_exclude_is_counted(self):
        _, out = self.scan_to("r1", "--exclude", "営業部")
        self.assertEqual(self.summary_of(out)["counts"]["excluded"], 1)

    def test_default_output_directory_is_under_the_working_directory(self):
        result = run_cli("--root", self.root, "--settle-sec", "0", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        runs = os.listdir(os.path.join(self.tmp, "output"))
        self.assertEqual(len(runs), 1)
        self.assertRegex(runs[0], r"^\d{8}_\d{6}$")

    def test_completed_with_unreadable_items_exits_with_3(self):
        result, _ = self.scan_to("r1", "--subpath", "no-such-folder", "--retries", "0")
        self.assertEqual(result.returncode, 3, result.stderr)


class RefusalTest(CliTest):
    def test_missing_root_exits_with_2(self):
        result = run_cli("--root", os.path.join(self.tmp, "nope"), "--out-dir", self.runs)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(os.path.exists(self.runs))

    def test_output_inside_the_box_folder_is_refused(self):
        target = os.path.join(self.root, "results")
        result = run_cli("--root", self.root, "--out-dir", target)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Box フォルダの外", result.stderr)
        self.assertFalse(os.path.exists(target))

    def test_running_from_inside_the_box_folder_with_the_default_output_is_refused(self):
        result = run_cli("--root", self.root, cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.root, "output")))

    def test_non_empty_output_directory_is_refused(self):
        _, out = self.scan_to("r1")
        result = run_cli("--root", self.root, "--out-dir", out)
        self.assertEqual(result.returncode, 1)
        self.assertIn("空ではありません", result.stderr)

    def test_usage_errors_exit_with_1(self):
        for args in (["--no-such-option"], ["--max-depth", "0"], ["--max-passes", "1"],
                     ["--subpath", "../x", "--root", "."]):
            with self.subTest(args=args):
                self.assertEqual(run_cli(*args, cwd=self.tmp).returncode, 1)

    def test_resume_without_a_saved_state(self):
        result = run_cli("--resume", self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("再開できる実行がありません", result.stderr)

    def test_unreadable_baseline_is_refused_before_scanning(self):
        bad = os.path.join(self.tmp, "bad.csv")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("not,an,inventory\n")
        result, out = self.scan_to("r1", "--baseline", bad)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(os.path.exists(out))


class DiffCommandTest(CliTest):
    def change_the_tree(self):
        os.remove(os.path.join(self.root, "old.txt"))
        self.make_file("新規.txt", b"new")
        self.make_file("営業部/memo.txt", b"hello, world")

    def changes_in(self, out):
        rows = csvio.read_rows(os.path.join(out, "changes.csv"), schema.CHANGES_COLUMNS)
        return {(r["change_type"], r["relative_path"]) for r in rows}

    # 消えた old.txt は、最初の実行では削除候補。DELETE になるのは次の実行
    EXPECTED = {("CREATE", "新規.txt"), ("UPDATE", "営業部/memo.txt")}

    def missing_in(self, out):
        rows = csvio.read_rows(os.path.join(out, "missing.csv"), schema.MISSING_COLUMNS)
        return {r["relative_path"]: r["missing_state"] for r in rows}

    def test_first_run_with_latest_has_nothing_to_compare(self):
        result, out = self.scan_to("r1", "--baseline", "latest")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("前回の結果が無い", result.stderr)
        self.assertFalse(os.path.exists(os.path.join(out, "changes.csv")))

    def test_second_run_with_latest(self):
        self.scan_to("r1", "--baseline", "latest")
        self.change_the_tree()
        result, out = self.scan_to("r2", "--baseline", "latest")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.changes_in(out), self.EXPECTED)
        self.assertEqual(self.missing_in(out), {"old.txt": "削除候補"})
        self.assertEqual(self.summary_of(out)["diff"]["UPDATE"], 1)
        self.assertEqual(self.summary_of(out)["diff"]["candidates"], 1)
        self.assertIn("削除候補 1 件", result.stderr)

    def test_third_run_with_latest_reports_the_delete(self):
        self.scan_to("r1", "--baseline", "latest")
        self.change_the_tree()
        self.scan_to("r2", "--baseline", "latest")
        result, out = self.scan_to("r3", "--baseline", "latest")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.changes_in(out), {("DELETE", "old.txt")})
        self.assertEqual(self.missing_in(out), {})

    def test_no_changes_produces_a_header_only_file(self):
        self.scan_to("r1")
        _, out = self.scan_to("r2", "--baseline", "latest")
        self.assertEqual(self.changes_in(out), set())

    def test_explicit_baseline(self):
        _, first = self.scan_to("r1")
        self.change_the_tree()
        result, out = self.scan_to("r2", "--baseline", os.path.join(first, "inventory.csv"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.changes_in(out), self.EXPECTED)

    def test_diff_mode_gives_the_same_answer_without_scanning(self):
        _, first = self.scan_to("r1")
        self.change_the_tree()
        _, second = self.scan_to("r2")
        out = os.path.join(self.tmp, "diff-out")
        result = run_cli("--diff", os.path.join(first, "inventory.csv"),
                         os.path.join(second, "inventory.csv"), "--out-dir", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.changes_in(out), self.EXPECTED)
        self.assertEqual(self.missing_in(out), {"old.txt": "削除候補"})

    def test_diff_mode_reads_the_candidates_of_the_previous_run(self):
        self.scan_to("r1", "--baseline", "latest")
        self.change_the_tree()
        _, second = self.scan_to("r2", "--baseline", "latest")
        _, third = self.scan_to("r3")
        out = os.path.join(self.tmp, "diff-out")
        result = run_cli("--diff", os.path.join(second, "inventory.csv"),
                         os.path.join(third, "inventory.csv"), "--out-dir", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.changes_in(out), {("DELETE", "old.txt")})

    def test_emptied_box_folder_reports_no_deletes(self):
        _, first = self.scan_to("r1")
        self.root = os.path.join(self.tmp, "EmptyBox")
        os.mkdir(self.root)
        result, out = self.scan_to("r2", "--baseline", os.path.join(first, "inventory.csv"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.changes_in(out), set())
        self.assertIn("判定保留", result.stderr)


class BoxDbCommandTest(CliTest):
    def setUp(self):
        super().setUp()
        self.data_dir = os.path.join(self.tmp, "data")
        os.mkdir(self.data_dir)

    def test_urls_are_filled_in(self):
        conn = sqlite3.connect(os.path.join(self.data_dir, "sync.db"))
        conn.execute("CREATE TABLE box_item (box_id TEXT, parent_item_id TEXT, name TEXT)")
        conn.executemany("INSERT INTO box_item VALUES (?, ?, ?)",
                         [("10", "0", "営業部"), ("20", "10", "見積書.xlsx")])
        conn.commit()
        conn.close()
        result, out = self.scan_to("r1", "--use-box-db", "--box-data-dir", self.data_dir)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = by_path(read_inventory(os.path.join(out, "inventory.csv")))
        self.assertEqual(rows["営業部/見積書.xlsx"]["box_url"], "https://app.box.com/file/20")
        self.assertEqual(self.summary_of(out)["box_db"]["result"]["status"], "ok")

    def test_missing_database_still_produces_the_inventory(self):
        result, out = self.scan_to("r1", "--use-box-db", "--box-data-dir", self.data_dir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("DB 補完を行わずに続けます", result.stderr)
        self.assertEqual(len(read_inventory(os.path.join(out, "inventory.csv"))), 4)
        self.assertEqual(self.summary_of(out)["box_db"]["result"]["status"], "unavailable")


class CheckEnvCommandTest(CliTest):
    def test_prints_json(self):
        result = run_cli("--check-env", "--box-data-dir", self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        info = json.loads(result.stdout)
        self.assertIn("box_drive", info)
        self.assertIn("python", info)
