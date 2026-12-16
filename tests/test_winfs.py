"""Windows 固有の判定（仕様書 FR-05、FR-08、design.md 5.1）。"""

import stat
import time
import unittest
from types import SimpleNamespace

from box_inventory import winfs

from .support import windows_only


def fake_stat(mode=stat.S_IFDIR, attrs=0, tag=0):
    return SimpleNamespace(st_mode=mode, st_file_attributes=attrs, st_reparse_tag=tag)


class IsLinkTest(unittest.TestCase):
    REPARSE_DIR = 0x410

    def test_junction_is_a_link(self):
        self.assertTrue(winfs.is_link(fake_stat(attrs=self.REPARSE_DIR, tag=0xA0000003)))

    def test_symlink_is_a_link(self):
        self.assertTrue(winfs.is_link(fake_stat(mode=stat.S_IFLNK, attrs=0x400, tag=0xA000000C)))

    def test_cloud_files_placeholder_is_not_a_link(self):
        self.assertFalse(winfs.is_link(fake_stat(attrs=self.REPARSE_DIR, tag=0x9000001A)))

    def test_numbered_cloud_files_tags_are_not_links(self):
        for n in range(1, 16):
            tag = 0x9000001A | (n << 12)
            with self.subTest(tag=hex(tag)):
                self.assertFalse(winfs.is_link(fake_stat(attrs=self.REPARSE_DIR, tag=tag)))

    def test_plain_directory_is_not_a_link(self):
        self.assertFalse(winfs.is_link(fake_stat(attrs=0x10)))

    def test_tag_is_ignored_without_the_reparse_attribute(self):
        self.assertFalse(winfs.is_link(fake_stat(attrs=0x10, tag=0xA0000003)))


class OnlineStateTest(unittest.TestCase):
    def test_recall_on_data_access_means_online_only(self):
        self.assertTrue(winfs.is_online_only(0x00400020))

    def test_offline_means_online_only(self):
        self.assertTrue(winfs.is_online_only(0x00001020))

    def test_archive_alone_means_neither(self):
        self.assertFalse(winfs.is_online_only(0x20))
        self.assertFalse(winfs.is_pinned(0x20))

    def test_pinned(self):
        self.assertTrue(winfs.is_pinned(0x00080020))


class PathTest(unittest.TestCase):
    @windows_only
    def test_drive_path_gets_the_extended_prefix(self):
        self.assertEqual(winfs.extended_path(r"C:\Users\a\Box"), r"\\?\C:\Users\a\Box")

    @windows_only
    def test_unc_path_gets_the_unc_prefix(self):
        self.assertEqual(winfs.extended_path(r"\\server\share\x"), r"\\?\UNC\server\share\x")

    @windows_only
    def test_prefix_is_not_added_twice(self):
        self.assertEqual(winfs.extended_path(r"\\?\C:\x"), r"\\?\C:\x")

    @windows_only
    def test_join_keeps_a_trailing_dot(self):
        self.assertEqual(winfs.join_relative(r"\\?\C:\Box", "a/報告."), r"\\?\C:\Box\a\報告.")

    @windows_only
    def test_join_onto_a_drive_root(self):
        self.assertEqual(winfs.join_relative("B:\\", "a/b"), r"B:\a\b")

    def test_empty_relative_is_the_base(self):
        self.assertEqual(winfs.join_relative("base", ""), "base")


class FormatTimestampTest(unittest.TestCase):
    def test_matches_local_time(self):
        value = 1_800_000_000
        expected = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))
        self.assertEqual(winfs.format_timestamp(value), expected)

    def test_fractional_seconds_are_truncated(self):
        self.assertEqual(winfs.format_timestamp(1_800_000_000.999), winfs.format_timestamp(1_800_000_000))

    def test_missing_value_is_empty(self):
        self.assertEqual(winfs.format_timestamp(None), "")

    def test_windows_epoch_does_not_raise(self):
        # FILETIME が 0 のファイルは 1601 年になる
        self.assertTrue(winfs.format_timestamp(-11_644_473_600).startswith("160"))

    def test_absurd_value_is_empty(self):
        self.assertEqual(winfs.format_timestamp(1e18), "")
