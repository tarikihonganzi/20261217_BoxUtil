"""差分の判定（仕様書 FR-17〜FR-21、7.6、T-08〜T-10）。

1 テスト 1 規則。前回と今回の一覧を直接与えて、出る行を確かめる。
"""

import json
import os
import unicodedata
import unittest

from box_inventory import csvio, differ, schema
from box_inventory.differ import Inventory, Item, Meta, Scope

from .support import TempDirTest

T1 = "2026-12-10 09:00:00"
T2 = "2026-12-16 18:30:00"
NOW = "2026-12-17 08:00:00"


def file(path, modified=T1, size="100", status="正常"):
    return Item(path, "ファイル", modified, size, "", T1, status)


def folder(path, modified=T1, status="正常"):
    return Item(path, "フォルダ", modified, "", "", T1, status)


def inventory(*items, scope=Scope(), offset=540):
    return Inventory({differ.path_key(i.path): i for i in items}, Meta("C:\\Box", scope, True, offset))


def changes(prev, curr):
    result = differ.compare(prev, curr, NOW)
    return [(c["change_type"], c["relative_path"], c["reason"]) for c in result.changes]


def next_run(prev, curr):
    """prev と比べた実行が、次の実行に渡す「前回」。今回の一覧に、見つからなかったものが付く。"""
    result = differ.compare(prev, curr, NOW)
    return Inventory(curr.items, curr.meta, missing=result.missing)


def confirmed(prev, curr):
    """curr の状態が 2 回の実行で続いたときに、2 回目に出る変更。"""
    return changes(next_run(prev, curr), curr)


def missing(prev, curr):
    result = differ.compare(prev, curr, NOW)
    return {m.item.path: m.state for m in result.missing.values()}


class BasicRulesTest(unittest.TestCase):
    def test_nothing_changed(self):
        inv = inventory(folder("a"), file("a/x.txt"))
        self.assertEqual(changes(inv, inv), [])

    def test_new_file_is_create(self):
        self.assertEqual(
            changes(inventory(file("x.txt")), inventory(file("x.txt"), file("y.txt"))),
            [("CREATE", "y.txt", "新規")],
        )

    def test_new_folder_is_create(self):
        self.assertEqual(
            changes(inventory(file("x.txt")), inventory(file("x.txt"), folder("new"))),
            [("CREATE", "new", "新規")],
        )

    def test_file_missing_twice_is_delete(self):
        self.assertEqual(
            confirmed(inventory(file("x.txt"), file("y.txt")), inventory(file("x.txt"))),
            [("DELETE", "y.txt", "消滅")],
        )

    def test_modified_time_change_is_update(self):
        self.assertEqual(
            changes(inventory(file("x.txt", T1)), inventory(file("x.txt", T2))),
            [("UPDATE", "x.txt", "更新日時")],
        )

    def test_size_change_alone_is_update(self):
        self.assertEqual(
            changes(inventory(file("x.txt", size="100")), inventory(file("x.txt", size="101"))),
            [("UPDATE", "x.txt", "サイズ")],
        )

    def test_both_changed(self):
        self.assertEqual(
            changes(inventory(file("x.txt", T1, "1")), inventory(file("x.txt", T2, "2"))),
            [("UPDATE", "x.txt", "更新日時+サイズ")],
        )

    def test_an_older_modified_time_is_also_update(self):
        """旧い版に戻された場合など。新しくなったかではなく、違うかで判定する。"""
        self.assertEqual(
            changes(inventory(file("x.txt", T2)), inventory(file("x.txt", T1))),
            [("UPDATE", "x.txt", "更新日時")],
        )

    def test_folder_modified_time_change_is_not_reported(self):
        self.assertEqual(changes(inventory(folder("a", T1)), inventory(folder("a", T2))), [])


class RenameAndTypeTest(unittest.TestCase):
    def test_rename_is_delete_plus_create(self):
        prev, curr = inventory(file("old.txt")), inventory(file("new.txt"))
        self.assertEqual(changes(prev, curr), [("CREATE", "new.txt", "新規")])
        self.assertEqual(confirmed(prev, curr), [("DELETE", "old.txt", "消滅")])

    def test_move_is_delete_plus_create(self):
        prev = inventory(folder("a"), folder("b"), file("a/x"))
        curr = inventory(folder("a"), folder("b"), file("b/x"))
        self.assertEqual(changes(prev, curr), [("CREATE", "b/x", "新規")])
        self.assertEqual(confirmed(prev, curr), [("DELETE", "a/x", "消滅")])

    def test_file_replaced_by_a_folder(self):
        self.assertEqual(
            changes(inventory(file("data")), inventory(folder("data"))),
            [("DELETE", "data", "種別変更"), ("CREATE", "data", "種別変更")],
        )

    def test_folder_replaced_by_a_file_deletes_its_contents(self):
        prev, curr = inventory(folder("data"), file("data/x")), inventory(file("data"))
        self.assertEqual(changes(prev, curr),
                         [("DELETE", "data", "種別変更"), ("CREATE", "data", "種別変更")])
        self.assertEqual(confirmed(prev, curr), [("DELETE", "data/x", "消滅")])

    def test_case_only_rename_is_not_a_change(self):
        self.assertEqual(changes(inventory(file("Report.txt")), inventory(file("report.txt"))), [])

    def test_unicode_normalization_difference_is_not_a_change(self):
        nfc = "データ.txt"
        nfd = unicodedata.normalize("NFD", nfc)
        self.assertNotEqual(nfc, nfd)
        self.assertEqual(changes(inventory(file(nfc)), inventory(file(nfd))), [])


class DeleteSafetyTest(unittest.TestCase):
    """間違った DELETE を出さないための規則（FR-19）。"""

    def test_deleted_folder_reports_every_descendant(self):
        prev = inventory(file("keep"), folder("a"), folder("a/b"), file("a/b/x"))
        self.assertEqual(
            confirmed(prev, inventory(file("keep"))),
            [("DELETE", "a", "消滅"), ("DELETE", "a/b", "消滅"), ("DELETE", "a/b/x", "消滅")],
        )

    def test_contents_of_an_unreadable_folder_are_pending(self):
        prev = inventory(folder("a"), file("a/x"), file("a/y"))
        curr = inventory(folder("a", status="エラー"))
        result = differ.compare(prev, curr, NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.pending, 2)

    def test_deep_descendants_of_an_unreadable_folder_are_pending(self):
        prev = inventory(folder("a"), folder("a/b"), file("a/b/x"))
        curr = inventory(folder("a", status="エラー"))
        result = differ.compare(prev, curr, NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.pending, 2)

    def test_contents_of_a_folder_that_became_a_link_are_pending(self):
        prev = inventory(folder("a"), file("a/x"))
        curr = inventory(folder("a", status="未走査"))
        result = differ.compare(prev, curr, NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.pending, 1)

    def test_a_sibling_of_an_unreadable_folder_is_still_deleted(self):
        prev = inventory(folder("a"), file("a/x"), file("gone.txt"))
        curr = inventory(folder("a", status="エラー"))
        self.assertEqual(confirmed(prev, curr), [("DELETE", "gone.txt", "消滅")])

    def test_empty_box_folder_deletes_nothing(self):
        """Box Drive が未起動・未ログインだと、Box フォルダは空に見えることがある。"""
        prev = inventory(folder("a"), file("a/x"), file("y"))
        result = differ.compare(prev, inventory(), NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.pending, 3)
        self.assertEqual(confirmed(prev, inventory()), [])

    def test_empty_subpath_root_deletes_nothing(self):
        scope = Scope(subpaths=("proj",))
        prev = inventory(folder("proj"), file("proj/x"), scope=scope)
        curr = inventory(folder("proj"), scope=scope)
        result = differ.compare(prev, curr, NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.pending, 1)

    def test_one_empty_subpath_does_not_affect_another(self):
        scope = Scope(subpaths=("p", "q"))
        prev = inventory(folder("p"), file("p/x"), folder("q"), file("q/x"), file("q/y"), scope=scope)
        curr = inventory(folder("p"), folder("q"), file("q/x"), scope=scope)
        self.assertEqual(confirmed(prev, curr), [("DELETE", "q/y", "消滅")])


class NextRunConfirmationTest(unittest.TestCase):
    """DELETE は、次の実行でも同じフォルダの中に無かったときに出す（FR-19）。"""

    before = inventory(folder("a"), file("a/x"), file("a/y"), file("keep"))
    without_x = inventory(folder("a"), file("a/y"), file("keep"))
    unreadable = inventory(folder("a", status="エラー"), file("keep"))

    def test_the_first_time_it_is_missing_it_is_only_a_candidate(self):
        self.assertEqual(changes(self.before, self.without_x), [])
        self.assertEqual(missing(self.before, self.without_x), {"a/x": "削除候補"})

    def test_the_second_time_it_is_deleted(self):
        self.assertEqual(confirmed(self.before, self.without_x), [("DELETE", "a/x", "消滅")])

    def test_a_delete_is_reported_once(self):
        second = next_run(self.before, self.without_x)
        third = next_run(second, self.without_x)
        self.assertEqual(third.missing, {})
        self.assertEqual(changes(third, self.without_x), [])

    def test_back_again_unchanged(self):
        second = next_run(self.before, self.without_x)
        self.assertEqual(changes(second, self.before), [])
        self.assertEqual(missing(second, self.before), {})

    def test_back_again_with_another_size(self):
        edited = inventory(folder("a"), file("a/x", size="999"), file("a/y"), file("keep"))
        self.assertEqual(changes(next_run(self.before, self.without_x), edited),
                         [("UPDATE", "a/x", "サイズ")])

    def test_back_again_as_a_folder(self):
        replaced = inventory(folder("a"), folder("a/x"), file("a/y"), file("keep"))
        self.assertEqual(changes(next_run(self.before, self.without_x), replaced),
                         [("DELETE", "a/x", "種別変更"), ("CREATE", "a/x", "種別変更")])

    def test_a_new_file_next_to_a_candidate_is_still_a_create(self):
        later = inventory(folder("a"), file("a/y"), file("a/new"), file("keep"))
        self.assertEqual(changes(next_run(self.before, self.without_x), later),
                         [("CREATE", "a/new", "新規"), ("DELETE", "a/x", "消滅")])

    def test_a_run_that_cannot_read_the_folder_does_not_confirm(self):
        second = next_run(self.before, self.without_x)
        self.assertEqual(changes(second, self.unreadable), [])
        self.assertEqual(missing(second, self.unreadable), {"a/x": "削除候補", "a/y": "確認できず"})

    def test_a_candidate_stays_a_candidate_across_a_run_that_could_not_look(self):
        third = next_run(next_run(self.before, self.without_x), self.unreadable)
        self.assertEqual(changes(third, self.without_x), [("DELETE", "a/x", "消滅")])

    def test_not_having_been_able_to_look_does_not_count_as_missing(self):
        second = next_run(self.before, self.unreadable)
        self.assertEqual(changes(second, self.without_x), [])
        self.assertEqual(missing(second, self.without_x), {"a/x": "削除候補"})

    def test_missing_from_a_different_folder_than_last_time_starts_over(self):
        """前回はフォルダごと見えず、今回はフォルダは見えたが中身が途中、という場合。"""
        folder_absent = inventory(file("keep"))
        second = next_run(self.before, folder_absent)
        self.assertEqual(changes(second, self.without_x), [])
        third = next_run(second, self.without_x)
        self.assertEqual(changes(third, self.without_x), [("DELETE", "a/x", "消滅")])

    def test_the_folder_it_was_missing_from_is_recorded(self):
        result = differ.compare(self.before, self.without_x, NOW)
        self.assertEqual(result.missing[differ.path_key("a/x")].missing_in, "a")

    def test_a_candidate_outside_todays_scope_is_dropped(self):
        narrowed = inventory(file("keep"), scope=Scope(excludes=("a",)))
        result = differ.compare(next_run(self.before, self.without_x), narrowed, NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.missing, {})

    def test_the_delete_row_shows_the_values_from_when_it_was_last_seen(self):
        second = next_run(self.before, self.without_x)
        row = differ.compare(second, self.without_x, NOW).changes[0]
        self.assertEqual((row["prev_modified_at"], row["prev_size_bytes"], row["prev_scanned_at"]),
                         (T1, "100", T1))


class CreateSafetyTest(unittest.TestCase):
    def test_contents_of_a_folder_that_was_unreadable_last_time_are_pending(self):
        prev = inventory(folder("a", status="エラー"))
        curr = inventory(folder("a"), file("a/x"))
        result = differ.compare(prev, curr, NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.pending, 1)

    def test_everything_after_an_empty_baseline_is_pending(self):
        result = differ.compare(inventory(), inventory(file("x"), file("y")), NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.pending, 2)


class ScopeTest(unittest.TestCase):
    def test_rows_outside_todays_subpath_are_not_deleted(self):
        prev = inventory(folder("a"), file("a/x"), folder("b"), file("b/y"))
        curr = inventory(folder("a"), file("a/x"), scope=Scope(subpaths=("a",)))
        result = differ.compare(prev, curr, NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.out_of_scope, 2)

    def test_rows_outside_the_previous_subpath_are_not_created(self):
        prev = inventory(folder("a"), file("a/x"), scope=Scope(subpaths=("a",)))
        curr = inventory(folder("a"), file("a/x"), folder("b"), file("b/y"))
        result = differ.compare(prev, curr, NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.out_of_scope, 2)

    def test_newly_excluded_folder_is_not_deleted(self):
        prev = inventory(file("x"), folder("tmp"), file("tmp/y"))
        curr = inventory(file("x"), scope=Scope(excludes=("tmp",)))
        result = differ.compare(prev, curr, NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.out_of_scope, 2)

    def test_rows_below_todays_max_depth_are_not_deleted(self):
        prev = inventory(folder("a"), file("a/x"))
        curr = inventory(folder("a", status="未走査"), scope=Scope(max_depth=1))
        result = differ.compare(prev, curr, NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.out_of_scope, 1)

    def test_subpath_matching_ignores_case(self):
        scope = Scope(subpaths=("proj",))
        self.assertTrue(scope.contains("Proj/a.txt"))
        self.assertFalse(scope.contains("Project/a.txt"))

    def test_different_conditions_produce_a_warning(self):
        result = differ.compare(inventory(file("x")), inventory(file("x"), scope=Scope(max_depth=3)), NOW)
        self.assertTrue(any("走査条件" in w for w in result.warnings))


class ComparabilityTest(unittest.TestCase):
    def test_missing_previous_time_is_uncomparable(self):
        result = differ.compare(inventory(file("x", modified="")), inventory(file("x")), NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.uncomparable, 1)

    def test_error_row_today_is_uncomparable(self):
        result = differ.compare(inventory(file("x")), inventory(file("x", "", "", "エラー")), NOW)
        self.assertEqual(result.changes, [])
        self.assertEqual(result.uncomparable, 1)

    def test_same_instant_in_different_time_zones_is_not_a_change(self):
        prev = inventory(file("x", "2026-12-10 09:00:00"), offset=540)
        curr = inventory(file("x", "2026-12-10 00:00:00"), offset=0)
        self.assertEqual(changes(prev, curr), [])

    def test_same_clock_reading_in_different_time_zones_is_a_change(self):
        prev = inventory(file("x", T1), offset=540)
        curr = inventory(file("x", T1), offset=0)
        self.assertEqual(changes(prev, curr), [("UPDATE", "x", "更新日時")])


class OutputRowTest(unittest.TestCase):
    def test_update_row_has_both_sides(self):
        result = differ.compare(inventory(file("a/R.PDF", T1, "1"), folder("a")),
                                inventory(file("a/R.PDF", T2, "2"), folder("a")), NOW)
        row = result.changes[0]
        self.assertEqual(row["parent_path"], "a")
        self.assertEqual(row["name"], "R.PDF")
        self.assertEqual(row["extension"], "pdf")
        self.assertEqual((row["prev_modified_at"], row["curr_modified_at"]), (T1, T2))
        self.assertEqual((row["prev_size_bytes"], row["curr_size_bytes"]), ("1", "2"))

    def test_delete_row_has_only_the_previous_side_and_the_time_it_was_noticed(self):
        prev, curr = inventory(file("x"), file("y")), inventory(file("x"))
        row = differ.compare(next_run(prev, curr), curr, NOW).changes[0]
        self.assertEqual(row["prev_size_bytes"], "100")
        self.assertEqual(row["curr_size_bytes"], "")
        self.assertEqual(row["curr_modified_at"], "")
        self.assertEqual(row["curr_scanned_at"], NOW)

    def test_create_row_has_only_the_current_side(self):
        row = differ.compare(inventory(file("x")), inventory(file("x"), file("y")), NOW).changes[0]
        self.assertEqual(row["prev_modified_at"], "")
        self.assertEqual(row["prev_scanned_at"], "")
        self.assertEqual(row["curr_size_bytes"], "100")

    def test_counts(self):
        result = differ.compare(inventory(file("a", T1), file("b"), file("c")),
                                inventory(file("a", T2), file("c"), file("d"), file("e")), NOW)
        counts = result.counts()
        self.assertEqual((counts["CREATE"], counts["UPDATE"], counts["DELETE"]), (2, 1, 0))
        self.assertEqual(counts["candidates"], 1)


def write_run(directory, rows, root="C:\\Box", subpaths=(), started="2026-12-10T09:00:00",
              completed=True, with_summary=True, csv_safe=True, chain=False):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "inventory.csv")
    with open(path, "wb") as f:
        writer = csvio.RowWriter(f, schema.INVENTORY_COLUMNS, csv_safe)
        writer.write_header()
        for row in rows:
            writer.write(row)
    if with_summary:
        with open(os.path.join(directory, "run_summary.json"), "w", encoding="utf-8") as f:
            json.dump({
                "completed": completed, "started_at": started, "csv_safe": csv_safe,
                "chain": chain,
                "utc_offset_minutes": 540,
                "scan": {"root": root, "subpaths": list(subpaths), "excludes": [], "max_depth": None},
            }, f)
    return path


def csv_file_row(path, modified=T1, size="1"):
    return {"item_type": "ファイル", "relative_path": path, "modified_at": modified,
            "size_bytes": size, "scan_status": "正常"}


class LoadTest(TempDirTest):
    def test_round_trip_with_escaped_names(self):
        path = write_run(self.tmp, [csv_file_row("=a.txt"), csv_file_row("'b.txt")])
        loaded = differ.load(path)
        self.assertCountEqual([i.path for i in loaded.items.values()], ["=a.txt", "'b.txt"])

    def test_csv_written_without_escaping_is_read_without_unescaping(self):
        path = write_run(self.tmp, [csv_file_row("'b.txt")], csv_safe=False)
        self.assertEqual([i.path for i in differ.load(path).items.values()], ["'b.txt"])

    def test_csv_resaved_by_excel_is_refused(self):
        path = write_run(self.tmp, [csv_file_row("a.txt", modified="2026/12/10 9:00")])
        with self.assertRaisesRegex(csvio.CsvFormatError, "Excel"):
            differ.load(path)

    def test_missing_required_column_is_refused(self):
        path = os.path.join(self.tmp, "inventory.csv")
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            f.write("相対パス,名前\r\na,a\r\n")
        with self.assertRaisesRegex(csvio.CsvFormatError, "必須の列"):
            differ.load(path)

    def test_unrelated_csv_is_refused(self):
        path = os.path.join(self.tmp, "inventory.csv")
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            f.write("種別,相対パス,更新日時,サイズ(バイト)\r\n謎,a,,\r\n")
        with self.assertRaisesRegex(csvio.CsvFormatError, "種別"):
            differ.load(path)

    def test_without_run_summary_there_is_a_warning(self):
        path = write_run(self.tmp, [csv_file_row("a.txt")], with_summary=False)
        loaded = differ.load(path)
        self.assertIsNone(loaded.meta)
        result = differ.compare(loaded, loaded, NOW)
        self.assertTrue(any("run_summary.json" in w for w in result.warnings))

    def test_duplicate_keys_produce_a_warning(self):
        path = write_run(self.tmp, [csv_file_row("A.txt"), csv_file_row("a.txt")])
        loaded = differ.load(path)
        self.assertEqual(loaded.duplicates, 1)
        self.assertTrue(any("1 件" in w for w in differ.compare(loaded, loaded, NOW).warnings))


class MissingFileTest(TempDirTest):
    def write_missing(self, *entries):
        result = differ.DiffResult(
            changes=[], missing={differ.path_key(e.item.path): e for e in entries},
        )
        differ.write_missing(os.path.join(self.tmp, "missing.csv"), result)

    def test_round_trip(self):
        path = write_run(self.tmp, [csv_file_row("a.txt")])
        entries = [
            differ.Missing(file("=営業/x.txt"), "削除候補", "=営業"),
            differ.Missing(folder("総務"), "確認できず", ""),
        ]
        self.write_missing(*entries)
        self.assertCountEqual(differ.load_baseline(path).missing.values(), entries)

    def test_it_is_optional(self):
        path = write_run(self.tmp, [csv_file_row("a.txt")])
        self.assertEqual(differ.load_baseline(path).missing, {})

    def test_it_is_not_read_for_the_current_side(self):
        path = write_run(self.tmp, [csv_file_row("a.txt")])
        self.write_missing(differ.Missing(file("x.txt"), "削除候補", ""))
        self.assertEqual(differ.load(path).missing, {})

    def test_unknown_state_is_refused(self):
        path = write_run(self.tmp, [csv_file_row("a.txt")])
        self.write_missing(differ.Missing(file("x.txt"), "たぶん", ""))
        with self.assertRaisesRegex(csvio.CsvFormatError, "状態"):
            differ.load_baseline(path)

    def test_resaved_by_excel_is_refused(self):
        path = write_run(self.tmp, [csv_file_row("a.txt")])
        self.write_missing(differ.Missing(file("x.txt", modified="2026/12/10 9:00"), "削除候補", ""))
        with self.assertRaisesRegex(csvio.CsvFormatError, "Excel"):
            differ.load_baseline(path)


class FindLatestTest(TempDirTest):
    def run_dir(self, name, **kwargs):
        return write_run(os.path.join(self.tmp, "runs", name), [csv_file_row("a")], **kwargs)

    def find(self, root="C:\\Box", scope=Scope()):
        return differ.find_latest(os.path.join(self.tmp, "runs"), root, scope)

    def test_nothing_yet(self):
        self.assertIsNone(self.find())

    def test_newest_by_start_time_not_by_folder_name(self):
        newest = self.run_dir("a", started="2026-12-16T09:00:00")
        self.run_dir("z", started="2026-12-10T09:00:00")
        self.assertEqual(self.find(), newest)

    def test_run_with_other_subpaths_is_skipped(self):
        match = self.run_dir("a", started="2026-12-10T09:00:00", subpaths=("sales",))
        self.run_dir("b", started="2026-12-16T09:00:00", subpaths=("hr",))
        self.assertEqual(self.find(scope=Scope(subpaths=("Sales",))), match)

    def test_run_against_another_root_is_skipped(self):
        self.run_dir("a", root="D:\\Other")
        self.assertIsNone(self.find())

    def test_a_run_with_baseline_is_preferred_over_a_newer_run_without(self):
        chained = self.run_dir("a", started="2026-12-10T09:00:00", chain=True)
        self.run_dir("b", started="2026-12-16T09:00:00")
        self.assertEqual(self.find(), chained)

    def test_newest_of_the_runs_with_baseline(self):
        self.run_dir("a", started="2026-12-10T09:00:00", chain=True)
        newest = self.run_dir("b", started="2026-12-16T09:00:00", chain=True)
        self.assertEqual(self.find(), newest)

    def test_unfinished_run_is_skipped(self):
        self.run_dir("a", with_summary=False)
        self.run_dir("b", completed=False)
        self.assertIsNone(self.find())
