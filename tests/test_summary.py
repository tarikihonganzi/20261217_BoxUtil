"""フォルダ集計（仕様書 FR-10、7.3）。"""

import os

from box_inventory import csvio, schema, summary

from .support import TempDirTest, by_path


class SummaryTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.make_file("top.txt", b"1")
        self.make_file("sales/a.xlsx", b"22")
        self.make_file("sales/b.xlsx", b"333")
        self.make_file("sales/2026/c.pdf", b"4444")
        newest = self.make_file("sales/2026/d.pdf", b"55555")
        for folder, _, files in os.walk(self.root):
            for name in files:
                os.utime(os.path.join(folder, name), (1_600_000_000, 1_600_000_000))
        os.utime(newest, (1_700_000_000, 1_700_000_000))
        self.make_dir("empty")

    def summarize(self, include_root=True, **scan_options):
        self.scan(**scan_options)
        out = os.path.join(self.tmp, "folders_summary.csv")
        counts = summary.summarize(os.path.join(self.tmp, "scan.partial"), out,
                                   include_root=include_root)
        return counts, by_path(csvio.read_rows(out, schema.SUMMARY_COLUMNS))

    def test_one_row_per_folder_plus_the_root(self):
        _, rows = self.summarize()
        self.assertCountEqual(rows, ["", "empty", "sales", "sales/2026"])

    def test_direct_counts(self):
        _, rows = self.summarize()
        self.assertEqual(rows["sales"]["direct_file_count"], "2")
        self.assertEqual(rows["sales"]["direct_folder_count"], "1")
        self.assertEqual(rows["sales"]["direct_size_bytes"], "5")

    def test_totals_include_descendants(self):
        _, rows = self.summarize()
        self.assertEqual(rows["sales"]["total_file_count"], "4")
        self.assertEqual(rows["sales"]["total_size_bytes"], "14")
        self.assertEqual(rows[""]["total_file_count"], "5")
        self.assertEqual(rows[""]["total_folder_count"], "3")
        self.assertEqual(rows[""]["total_size_bytes"], "15")

    def test_newest_is_taken_from_the_whole_subtree(self):
        from box_inventory.winfs import format_timestamp

        _, rows = self.summarize()
        self.assertEqual(rows["sales"]["newest_modified_at"], format_timestamp(1_700_000_000))
        self.assertEqual(rows["empty"]["newest_modified_at"], "")

    def test_top_extensions(self):
        _, rows = self.summarize()
        self.assertEqual(rows["sales"]["top_extensions"], "pdf:2;xlsx:2")
        self.assertEqual(rows[""]["top_extensions"], "pdf:2;xlsx:2;txt:1")

    def test_overall_counts(self):
        counts, _ = self.summarize()
        self.assertEqual(counts["files"], 5)
        self.assertEqual(counts["folders"], 3)
        self.assertEqual(counts["total_size_bytes"], 15)
        self.assertEqual(counts["errors"], 0)

    def test_subpath_scan_has_no_root_row(self):
        _, rows = self.summarize(include_root=False, subpaths=["sales"])
        self.assertCountEqual(rows, ["sales", "sales/2026"])
        self.assertEqual(rows["sales"]["total_file_count"], "4")

    def test_errors_are_counted(self):
        counts, _ = self.summarize(include_root=False, subpaths=["missing"])
        self.assertEqual(counts["errors"], 1)
