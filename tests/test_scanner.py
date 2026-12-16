"""走査（仕様書 FR-02〜FR-08、FR-11、T-01）。本物の NTFS のツリーで確かめる。"""

import ctypes
import os
import subprocess
from unittest import mock

from box_inventory import config, scanner

from .support import TempDirTest, by_path, windows_only


class ListingTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.make_file("営業部/2026年/見積書.xlsx", b"12345")
        self.make_file("営業部/memo.TXT", b"abc")
        self.make_file("readme.md", b"x")
        self.make_dir("空フォルダ")

    def test_every_file_and_folder_appears_exactly_once(self):
        paths = [row["relative_path"] for row in self.scan()]
        self.assertCountEqual(
            paths,
            ["readme.md", "営業部", "営業部/memo.TXT", "営業部/2026年", "営業部/2026年/見積書.xlsx",
             "空フォルダ"],
        )

    def test_order_is_folder_then_its_files_then_its_subfolders(self):
        paths = [row["relative_path"] for row in self.scan()]
        self.assertLess(paths.index("営業部"), paths.index("営業部/memo.TXT"))
        self.assertLess(paths.index("営業部/memo.TXT"), paths.index("営業部/2026年"))
        self.assertLess(paths.index("営業部/2026年"), paths.index("営業部/2026年/見積書.xlsx"))

    def test_two_runs_produce_the_same_order(self):
        first = [row["relative_path"] for row in self.scan()]
        second = [row["relative_path"] for row in self.scan()]
        self.assertEqual(first, second)

    def test_the_root_itself_is_not_a_row(self):
        self.assertNotIn("", by_path(self.scan()))

    def test_file_columns(self):
        row = by_path(self.scan())["営業部/2026年/見積書.xlsx"]
        self.assertEqual(row["item_type"], "ファイル")
        self.assertEqual(row["parent_path"], "営業部/2026年")
        self.assertEqual(row["name"], "見積書.xlsx")
        self.assertEqual(row["extension"], "xlsx")
        self.assertEqual(row["depth"], "3")
        self.assertEqual(row["size_bytes"], "5")
        self.assertEqual(row["scan_status"], "正常")
        self.assertEqual(row["db_match"], "対象外")
        self.assertRegex(row["modified_at"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        self.assertRegex(row["created_at_local"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_extension_is_lowercase(self):
        self.assertEqual(by_path(self.scan())["営業部/memo.TXT"]["extension"], "txt")

    def test_path_length_is_measured_without_the_extended_prefix(self):
        row = by_path(self.scan())["readme.md"]
        self.assertEqual(row["path_length"], str(len(os.path.join(self.root, "readme.md"))))

    def test_folder_columns(self):
        row = by_path(self.scan())["営業部"]
        self.assertEqual(row["item_type"], "フォルダ")
        self.assertEqual(row["size_bytes"], "")
        self.assertEqual(row["extension"], "")
        self.assertEqual(row["local_state"], "")
        self.assertEqual(row["scan_status"], "正常")

    def test_empty_folder_is_listed_as_scanned(self):
        self.assertEqual(by_path(self.scan())["空フォルダ"]["scan_status"], "正常")

    def test_modified_time_comes_from_the_file(self):
        path = os.path.join(self.root, "readme.md")
        os.utime(path, (1_700_000_000, 1_700_000_000))
        from box_inventory.winfs import format_timestamp

        self.assertEqual(by_path(self.scan())["readme.md"]["modified_at"], format_timestamp(1_700_000_000))


class ExcludeTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.make_file("keep/a.txt")
        self.make_file("Temp/b.txt")
        self.make_file("keep/c.tmp")

    def test_excluded_folder_and_its_contents_are_absent(self):
        paths = by_path(self.scan(excludes=("Temp",)))
        self.assertNotIn("Temp", paths)
        self.assertNotIn("Temp/b.txt", paths)
        self.assertIn("keep/a.txt", paths)

    def test_patterns_ignore_case(self):
        self.assertNotIn("Temp", by_path(self.scan(excludes=("temp",))))

    def test_wildcard(self):
        paths = by_path(self.scan(excludes=("*.tmp",)))
        self.assertNotIn("keep/c.tmp", paths)
        self.assertIn("keep/a.txt", paths)


class MaxDepthTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.make_file("a/b/c/deep.txt")
        self.make_file("a/shallow.txt")

    def test_items_deeper_than_the_limit_are_absent(self):
        paths = by_path(self.scan(max_depth=2))
        self.assertCountEqual(paths, ["a", "a/shallow.txt", "a/b"])

    def test_folder_at_the_limit_is_marked_not_scanned(self):
        rows = by_path(self.scan(max_depth=2))
        self.assertEqual(rows["a/b"]["scan_status"], "未走査")
        self.assertEqual(rows["a"]["scan_status"], "正常")

    def test_subpath_at_the_limit_is_marked_not_scanned(self):
        rows = by_path(self.scan(subpaths=["a/b"], max_depth=2))
        self.assertCountEqual(rows, ["a/b"])
        self.assertEqual(rows["a/b"]["scan_status"], "未走査")

    def test_subpath_deeper_than_the_limit_produces_nothing(self):
        self.assertEqual(self.scan(subpaths=["a/b/c"], max_depth=2), [])


class SubpathTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.make_file("proj/A/one.txt")
        self.make_file("proj/B/two.txt")
        self.make_file("other/three.txt")

    def test_only_the_subtree_is_listed_including_its_top_folder(self):
        paths = by_path(self.scan(subpaths=["proj/A"]))
        self.assertCountEqual(paths, ["proj/A", "proj/A/one.txt"])

    def test_backslashes_are_accepted(self):
        paths = by_path(self.scan(subpaths=["proj\\A"]))
        self.assertIn("proj/A/one.txt", paths)

    def test_multiple_subpaths(self):
        paths = by_path(self.scan(subpaths=["proj/B", "other"]))
        self.assertIn("proj/B/two.txt", paths)
        self.assertIn("other/three.txt", paths)
        self.assertNotIn("proj/A/one.txt", paths)

    def test_nested_subpaths_are_not_scanned_twice(self):
        paths = [row["relative_path"] for row in self.scan(subpaths=["proj/A", "proj"])]
        self.assertEqual(paths.count("proj/A/one.txt"), 1)

    def test_missing_subpath_is_an_error_row(self):
        rows = self.scan(subpaths=["proj/nope"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["scan_status"], "エラー")
        self.assertIn("FileNotFoundError", rows[0]["error_detail"])

    def test_subpath_that_is_a_file(self):
        rows = self.scan(subpaths=["other/three.txt"])
        self.assertEqual([(r["item_type"], r["relative_path"]) for r in rows],
                         [("ファイル", "other/three.txt")])

    def test_excluded_subpath_produces_nothing(self):
        self.assertEqual(self.scan(subpaths=["proj/A"], excludes=("proj",)), [])


class NormalizeSubpathsTest(TempDirTest):
    def test_parent_references_are_rejected(self):
        with self.assertRaises(ValueError):
            scanner.normalize_subpaths(["a/../../etc"])

    def test_absolute_paths_are_rejected(self):
        for value in ["/a", "\\a", "C:\\Users", "c:relative"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                scanner.normalize_subpaths([value])

    def test_empty_is_rejected(self):
        with self.assertRaises(ValueError):
            scanner.normalize_subpaths(["."])

    def test_nested_and_duplicate_values_collapse(self):
        self.assertEqual(scanner.normalize_subpaths(["A/b", "a", "a/b/c", "A"]), ("A",))

    def test_sibling_with_a_common_prefix_is_kept(self):
        self.assertEqual(scanner.normalize_subpaths(["a", "a b", "a/x"]), ("a", "a b"))


class WarningTest(TempDirTest):
    @windows_only
    def test_path_longer_than_260_characters_is_listed(self):
        relative = "/".join(["長いフォルダ名" + "あ" * 60] * 4) + "/deep.txt"
        self.make_file(relative, b"ok")
        row = by_path(self.scan())[relative]
        self.assertEqual(row["size_bytes"], "2")
        self.assertIn("PATH_TOO_LONG", row["warnings"].split(";"))

    @windows_only
    def test_name_with_a_trailing_dot_is_not_confused_with_its_twin(self):
        self.make_file("報告./inside.txt", b"dot")
        self.make_file("報告/other.txt", b"no dot")
        rows = by_path(self.scan())
        self.assertIn("報告./inside.txt", rows)
        self.assertIn("報告/other.txt", rows)
        self.assertNotIn("報告./other.txt", rows)
        self.assertIn("NAME_TRAILING_DOT_OR_SPACE", rows["報告."]["warnings"])
        self.assertEqual(rows["報告"]["warnings"], "")

    def test_leading_space(self):
        self.make_file(" memo.txt")
        self.assertIn("NAME_LEADING_SPACE", by_path(self.scan())[" memo.txt"]["warnings"])

    def test_large_folder(self):
        for i in range(4):
            self.make_file("many/%d.txt" % i)
        self.make_file("few/1.txt")
        with mock.patch.object(config, "LARGE_DIR_THRESHOLD", 3):
            rows = by_path(self.scan())
        self.assertIn("LARGE_DIR", rows["many"]["warnings"])
        self.assertNotIn("LARGE_DIR", rows["few"]["warnings"])


@windows_only
class JunctionTest(TempDirTest):
    def junction(self, target, link):
        import _winapi

        _winapi.CreateJunction(target, link)
        self.addCleanup(os.rmdir, link)

    def test_junction_is_listed_but_not_followed(self):
        outside = os.path.join(self.tmp, "outside")
        os.mkdir(outside)
        open(os.path.join(outside, "secret.txt"), "wb").close()
        self.junction(outside, os.path.join(self.root, "link"))

        rows = by_path(self.scan())
        self.assertCountEqual(rows, ["link"])
        self.assertEqual(rows["link"]["item_type"], "フォルダ")
        self.assertEqual(rows["link"]["scan_status"], "未走査")
        self.assertIn("LINK", rows["link"]["warnings"].split(";"))

    def test_junction_pointing_at_its_own_parent_does_not_loop(self):
        self.make_file("a/file.txt")
        self.junction(os.path.join(self.root, "a"), os.path.join(self.root, "a", "loop"))
        self.assertCountEqual(by_path(self.scan()), ["a", "a/file.txt", "a/loop"])

    def test_box_root_itself_may_be_a_junction(self):
        real = os.path.join(self.tmp, "volume")
        os.mkdir(real)
        open(os.path.join(real, "inside.txt"), "wb").close()
        link = os.path.join(self.tmp, "BoxLink")
        self.junction(real, link)
        self.root = link
        self.assertCountEqual(by_path(self.scan()), ["inside.txt"])


@windows_only
class AccessDeniedTest(TempDirTest):
    """読めないフォルダがあっても止まらないこと。ACL で本当に読めなくして確かめる。"""

    def setUp(self):
        super().setUp()
        self.make_file("locked/hidden.txt")
        self.make_file("open/visible.txt")
        locked = os.path.join(self.root, "locked")
        user = os.environ["USERNAME"]
        subprocess.run(["icacls", locked, "/deny", user + ":(RD)"], check=True, capture_output=True)
        self.addCleanup(subprocess.run, ["icacls", locked, "/remove:d", user], capture_output=True)
        try:
            os.listdir(locked)
        except PermissionError:
            pass
        else:
            self.skipTest("この環境では、ACL で読み取りを禁止できない")

    def test_the_folder_becomes_an_error_row_and_the_scan_continues(self):
        with self.assertLogs("box_inventory.scanner", "WARNING"):
            rows = by_path(self.scan())
        self.assertEqual(rows["locked"]["scan_status"], "エラー")
        self.assertIn("PermissionError", rows["locked"]["error_detail"])
        self.assertIn("open/visible.txt", rows)
        self.assertNotIn("locked/hidden.txt", rows)


class RootUnreadableTest(TempDirTest):
    def test_raises_instead_of_producing_an_empty_inventory(self):
        self.root = os.path.join(self.tmp, "does-not-exist")
        with self.assertRaises(scanner.RootUnreadable):
            self.scan()


class RetryTest(TempDirTest):
    def test_a_listing_that_fails_once_is_retried(self):
        self.make_file("a.txt")
        real = os.scandir
        calls = []

        def flaky(path):
            calls.append(path)
            if len(calls) == 1:
                raise OSError("temporary")
            return real(path)

        with mock.patch("os.scandir", flaky), mock.patch("time.sleep") as sleep:
            rows = self.scan(retries=2)
        self.assertEqual([r["relative_path"] for r in rows], ["a.txt"])
        sleep.assert_called_once_with(1)


@windows_only
class AttributeTest(TempDirTest):
    def set_attributes(self, path, value):
        if not ctypes.windll.kernel32.SetFileAttributesW(path, value):
            self.skipTest("この環境では属性を設定できない")
        self.addCleanup(ctypes.windll.kernel32.SetFileAttributesW, path, 0x80)
        if os.lstat(path).st_file_attributes & value != value:
            self.skipTest("この環境では属性が保持されない")

    def setUp(self):
        super().setUp()
        self.set_attributes(self.make_file("cloud.txt"), 0x1000)
        self.set_attributes(self.make_file("pinned.txt"), 0x80000)
        self.make_file("plain.txt")

    def test_states_with_use_attrs(self):
        rows = by_path(self.scan(use_attrs=True))
        self.assertEqual(rows["cloud.txt"]["local_state"], "オンラインのみ")
        self.assertEqual(rows["cloud.txt"]["local_state_source"], "ファイル属性")
        self.assertEqual(rows["pinned.txt"]["local_state"], "オフライン指定")
        self.assertEqual(rows["plain.txt"]["local_state"], "不明")
        self.assertEqual(rows["plain.txt"]["local_state_source"], "なし")

    def test_no_state_is_claimed_without_use_attrs(self):
        rows = self.scan()
        self.assertEqual({r["local_state"] for r in rows}, {"不明"})
        self.assertEqual({r["local_state_source"] for r in rows}, {"なし"})
