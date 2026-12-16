"""Box Drive の「読み込み途中」への備え（仕様書 FR-19, FR-22、T-12）。

Box Drive は、フォルダの中身を取得している間も列挙に答える。その間は 0 件や一部しか返らず、
少し待つと全部出る。ローカルディスクでは起きないので、os.scandir が返す中身を絞って再現する。

どのテストでも、「ラグで見えなかった」だけのものが CREATE や DELETE になってはいけない。
"""

import contextlib
import glob
import io
import itertools
import os
import shutil
from unittest import mock

from box_inventory import cli, csvio, schema

from .support import TempDirTest, read_inventory


def nothing(name):
    return False


def only(*names):
    return lambda name: name in names


def without(*names):
    return lambda name: name not in names


def always(view):
    """その実行のあいだ、何度読み直しても同じ見え方。"""
    return itertools.repeat(view)


class _Listing:
    def __init__(self, entries):
        self._entries = entries

    def __enter__(self):
        return iter(self._entries)

    def __exit__(self, *exc):
        return False


class LagTest(TempDirTest):
    SALES = [
        "営業", "営業/a.txt", "営業/b.txt", "営業/c.txt",
        "営業/契約", "営業/契約/f.txt", "営業/契約/g.txt",
    ]
    EVERYTHING = sorted(SALES + ["総務", "総務/h.txt"])

    def setUp(self):
        super().setUp()
        for path in self.EVERYTHING:
            if path.endswith(".txt"):
                self.make_file(path, b"x")
        self.runs = os.path.join(self.tmp, "runs")
        self.serial = 0
        self.stderr = ""

    @contextlib.contextmanager
    def while_loading(self, folders):
        """folders は {相対パス: 見え方の並び}。

        そのフォルダの n 回目の列挙は、n 番目の見え方（名前 → 見えるか）になる。
        並びを使い切った後の列挙では、全部見える。
        """
        views = {
            os.path.normcase(os.path.join(self.root, *rel.split("/")) if rel else self.root): iter(v)
            for rel, v in folders.items()
        }
        real = os.scandir

        def scandir(path="."):
            plain = os.fspath(path)
            if plain.startswith("\\\\?\\"):
                plain = plain[4:]
            view = next(views.get(os.path.normcase(plain.rstrip("\\/")), iter(())), None)
            if view is None:
                return real(path)
            with real(path) as it:
                return _Listing([e for e in it if view(e.name)])

        with mock.patch("os.scandir", scandir):
            yield

    def run_scan(self, *args, baseline=True, expect=0):
        self.serial += 1
        out = os.path.join(self.runs, "run%02d" % self.serial)
        argv = ["--root", self.root, "--out-dir", out,
                "--settle-sec", "0", "--slow-dir-sec", "0", "--retries", "0"]
        if baseline:
            argv += ["--baseline", "latest"]
        self.assert_exits(expect, argv + list(args))
        return out

    def resume(self, out, expect=0):
        self.assert_exits(expect, ["--resume", out])

    def assert_exits(self, expect, argv):
        with mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
            code = cli.main(argv)
        self.stderr = stderr.getvalue()
        self.assertEqual(code, expect, self.stderr)

    def paths_in(self, out):
        return sorted(r["relative_path"] for r in read_inventory(os.path.join(out, "inventory.csv")))

    def changes_in(self, out):
        rows = csvio.read_rows(os.path.join(out, "changes.csv"), schema.CHANGES_COLUMNS)
        return sorted((r["change_type"], r["relative_path"]) for r in rows)

    def missing_in(self, out):
        rows = csvio.read_rows(os.path.join(out, "missing.csv"), schema.MISSING_COLUMNS)
        return {r["relative_path"]: r["missing_state"] for r in rows}


class LoadingFinishesDuringTheRunTest(LagTest):
    """読み直しているうちに読み込みが終わる場合。その回の結果が、もう正しい。"""

    def assert_nothing_was_missed(self, folders):
        self.run_scan()
        with self.while_loading(folders):
            out = self.run_scan()
        self.assertEqual(self.paths_in(out), self.EVERYTHING)
        self.assertEqual(self.changes_in(out), [])
        self.assertEqual(self.missing_in(out), {})

    def test_folder_looks_empty_at_first(self):
        self.assert_nothing_was_missed({"営業": [nothing]})

    def test_folder_shows_only_some_of_its_files_at_first(self):
        self.assert_nothing_was_missed({"営業": [only("a.txt")]})

    def test_folder_has_not_appeared_yet(self):
        self.assert_nothing_was_missed({"": [without("営業")]})

    def test_box_folder_itself_looks_empty_at_first(self):
        self.assert_nothing_was_missed({"": [nothing]})

    def test_files_keep_increasing_over_several_reads(self):
        self.assert_nothing_was_missed({"営業": [nothing, only("a.txt"), only("a.txt", "b.txt")]})

    def test_each_level_starts_loading_only_after_its_parent_has_loaded(self):
        self.assert_nothing_was_missed({
            "": [without("営業")],
            "営業": [nothing],
            "営業/契約": [nothing],
        })

    def test_very_first_run(self):
        with self.while_loading({"営業": [nothing]}):
            first = self.run_scan()
        self.assertEqual(self.paths_in(first), self.EVERYTHING)
        self.assertEqual(self.changes_in(self.run_scan()), [])


class LoadingOutlastsTheRunTest(LagTest):
    """その実行が終わるまで読み込みが終わらない場合。読み直しでは気づけない。"""

    def setUp(self):
        super().setUp()
        self.run_scan()

    def test_empty_folder_gives_candidates_instead_of_deletes(self):
        with self.while_loading({"営業": always(nothing)}):
            out = self.run_scan()
        self.assertEqual(self.changes_in(out), [])
        self.assertEqual(self.missing_in(out), {p: "削除候補" for p in self.SALES if p != "営業"})

    def test_files_that_show_up_by_the_next_run_are_not_creates(self):
        with self.while_loading({"営業": always(nothing)}):
            self.run_scan()
        out = self.run_scan()
        self.assertEqual(self.changes_in(out), [])
        self.assertEqual(self.missing_in(out), {})

    def test_file_edited_in_the_meantime_is_an_update(self):
        with self.while_loading({"営業": always(nothing)}):
            self.run_scan()
        self.make_file("営業/a.txt", b"edited, and longer")
        self.assertEqual(self.changes_in(self.run_scan()), [("UPDATE", "営業/a.txt")])

    def test_folder_absent_for_one_run_and_half_loaded_for_the_next(self):
        with self.while_loading({"": always(without("営業"))}):
            self.run_scan()
        with self.while_loading({"営業": always(only("a.txt"))}):
            out = self.run_scan()
        self.assertEqual(self.changes_in(out), [])
        out = self.run_scan()
        self.assertEqual(self.changes_in(out), [])
        self.assertEqual(self.missing_in(out), {})

    def test_box_folder_empty_for_a_whole_run(self):
        with self.while_loading({"": always(nothing)}):
            out = self.run_scan()
        self.assertEqual(self.changes_in(out), [])
        self.assertEqual(self.missing_in(out), {p: "確認できず" for p in self.EVERYTHING})
        out = self.run_scan()
        self.assertEqual(self.changes_in(out), [])
        self.assertEqual(self.missing_in(out), {})


class DeleteIsConfirmedByTheNextRunTest(LagTest):
    def setUp(self):
        super().setUp()
        self.run_scan()

    def test_deleted_file(self):
        os.remove(os.path.join(self.root, "営業", "a.txt"))
        first = self.run_scan()
        self.assertEqual(self.changes_in(first), [])
        self.assertEqual(self.missing_in(first), {"営業/a.txt": "削除候補"})
        self.assertIn("削除候補 1 件", self.stderr)

        second = self.run_scan()
        self.assertEqual(self.changes_in(second), [("DELETE", "営業/a.txt")])

        third = self.run_scan()
        self.assertEqual(self.changes_in(third), [])
        self.assertEqual(self.missing_in(third), {})

    def test_deleted_folder_with_everything_in_it(self):
        shutil.rmtree(os.path.join(self.root, "営業"))
        self.assertEqual(self.changes_in(self.run_scan()), [])
        self.assertEqual(self.changes_in(self.run_scan()), [("DELETE", p) for p in sorted(self.SALES)])

    def test_rename_is_a_create_now_and_a_delete_next_time(self):
        os.rename(os.path.join(self.root, "営業", "a.txt"), os.path.join(self.root, "営業", "z.txt"))
        self.assertEqual(self.changes_in(self.run_scan()), [("CREATE", "営業/z.txt")])
        self.assertEqual(self.changes_in(self.run_scan()), [("DELETE", "営業/a.txt")])

    def test_a_run_without_baseline_in_between_does_not_lose_the_candidate(self):
        os.remove(os.path.join(self.root, "営業", "a.txt"))
        self.run_scan()
        self.run_scan(baseline=False)
        self.assertEqual(self.changes_in(self.run_scan()), [("DELETE", "営業/a.txt")])


class ReadingAgainTest(LagTest):
    def test_waits_the_configured_time_before_reading_again(self):
        with mock.patch.object(cli, "_wait", return_value=True) as wait:
            self.run_scan("--settle-sec", "7")
        self.assertEqual([call[0][0] for call in wait.call_args_list], [7])

    def test_stopped_while_waiting(self):
        with mock.patch.object(cli, "_wait", return_value=False):
            out = self.run_scan(expect=4)
        self.assertFalse(os.path.exists(os.path.join(out, "inventory.csv")))
        self.resume(out)
        self.assertEqual(self.paths_in(out), self.EVERYTHING)

    def test_no_working_files_are_left_behind(self):
        with self.while_loading({"営業": [nothing, only("a.txt")]}):
            out = self.run_scan()
        self.assertEqual(glob.glob(os.path.join(out, "*.partial")), [])
        self.assertFalse(os.path.exists(os.path.join(out, "state.json")))


class NeverSettlesTest(LagTest):
    def setUp(self):
        super().setUp()
        self.run_scan()
        restless = {"営業": itertools.cycle([nothing, only("a.txt")])}
        with self.while_loading(restless):
            self.out = self.run_scan("--max-passes", "4", expect=6)

    def test_no_list_and_no_diff_are_produced(self):
        for name in ("inventory.csv", "folders_summary.csv", "changes.csv", "missing.csv",
                     "run_summary.json"):
            self.assertFalse(os.path.exists(os.path.join(self.out, name)), name)

    def test_the_message_names_the_folder_and_says_how_to_continue(self):
        self.assertIn("落ち着きませんでした", self.stderr)
        self.assertIn("まだ変わっているフォルダ: 営業", self.stderr)
        self.assertIn("--resume", self.stderr)

    def test_resume_finishes_once_the_folder_has_loaded(self):
        self.resume(self.out)
        self.assertEqual(self.paths_in(self.out), self.EVERYTHING)
        self.assertEqual(self.changes_in(self.out), [])
        self.assertEqual(glob.glob(os.path.join(self.out, "*.partial")), [])

    def test_resume_can_give_up_again(self):
        with self.while_loading({"営業": itertools.cycle([nothing, only("a.txt")])}):
            self.resume(self.out, expect=6)
        self.assertFalse(os.path.exists(os.path.join(self.out, "inventory.csv")))
        self.resume(self.out)
        self.assertEqual(self.paths_in(self.out), self.EVERYTHING)

    def test_it_is_not_used_as_the_baseline_of_the_next_run(self):
        out = self.run_scan()
        self.assertEqual(self.changes_in(out), [])
        self.assertIn("run01", self.stderr)
