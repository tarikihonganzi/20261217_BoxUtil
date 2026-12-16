"""--check-env（仕様書 FR-16）。"""

import json
import os
import sqlite3
import sys

from box_inventory import env_check

from .support import TempDirTest, windows_only


class CollectTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.data_dir = os.path.join(self.tmp, "data")
        os.mkdir(self.data_dir)
        conn = sqlite3.connect(os.path.join(self.data_dir, "sync.db"))
        conn.execute("CREATE TABLE box_item (box_id TEXT, parent_item_id TEXT, name TEXT)")
        conn.execute("INSERT INTO box_item VALUES ('1', '0', 'confidential-name')")
        conn.commit()
        conn.close()

    def test_lists_the_files_in_the_data_directory(self):
        info = env_check.collect(self.data_dir)
        self.assertEqual([f["name"] for f in info["data_dir"]["files"]], ["sync.db"])

    def test_database_is_not_opened_unless_asked(self):
        self.assertNotIn("sync_db", env_check.collect(self.data_dir))

    def test_schema_is_reported_without_any_row_contents(self):
        info = env_check.collect(self.data_dir, with_db_schema=True)
        self.assertEqual(info["sync_db"]["tables"], ["box_item"])
        self.assertEqual([c["name"] for c in info["sync_db"]["box_item_columns"]],
                         ["box_id", "parent_item_id", "name"])
        self.assertNotIn("confidential-name", json.dumps(info))

    def test_missing_database_is_reported_not_raised(self):
        info = env_check.collect(os.path.join(self.tmp, "nowhere"), with_db_schema=True)
        self.assertFalse(info["data_dir"]["exists"])
        self.assertIn("error", info["sync_db"])


@windows_only
class FileVersionTest(TempDirTest):
    def test_reads_the_version_of_a_real_executable(self):
        base = getattr(sys, "_base_executable", sys.executable)
        dll = os.path.join(os.environ["SystemRoot"], "System32", "kernel32.dll")
        for path in (dll, base):
            with self.subTest(path=os.path.basename(path)):
                self.assertRegex(env_check.file_version(path) or "", r"^\d+\.\d+\.\d+\.\d+$")

    def test_missing_file(self):
        self.assertIsNone(env_check.file_version(os.path.join(self.tmp, "nope.exe")))
