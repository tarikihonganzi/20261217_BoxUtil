"""sync.db からの補完（仕様書 8 章、T-02、T-03）。本物の SQLite ファイルで確かめる。"""

import os
import sqlite3
import tempfile
from unittest import mock

from box_inventory import boxdb, config

from .support import TempDirTest, by_path, read_inventory


class DbTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.data_dir = os.path.join(self.tmp, "data")
        os.mkdir(self.data_dir)
        self.db_path = os.path.join(self.data_dir, "sync.db")
        patcher = mock.patch.object(config, "DB_COPY_RETRY_SEC", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_db(self, rows, id_type="TEXT", wal=False):
        conn = sqlite3.connect(self.db_path)
        self.addCleanup(conn.close)
        if wal:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute(
            "CREATE TABLE box_item (box_id %s, parent_item_id %s, name TEXT, sha1 TEXT)" % (id_type, id_type)
        )
        conn.executemany("INSERT INTO box_item VALUES (?, ?, ?, ?)", rows)
        conn.commit()
        return conn

    def enrich(self, base_url="https://app.box.com"):
        self.scan()
        path = os.path.join(self.tmp, "scan.partial")
        counts = boxdb.enrich(path, path, self.data_dir, base_url)
        return counts, by_path(read_inventory(path))


class MatchingTest(DbTest):
    def setUp(self):
        super().setUp()
        self.make_file("営業部/見積書.xlsx", b"123")
        self.make_file("営業部/議事録.boxnote", b"")
        self.make_file("it's mine.txt", b"")
        self.make_file("まだ無い.txt", b"")
        self.rows = [
            ("100", "0", "営業部", None),
            ("200", "100", "見積書.xlsx", "a94a8fe5"),
            ("300", "100", "議事録.boxnote", None),
            ("400", "0", "it's mine.txt", "b1946ac9"),
            ("999", "555", "見積書.xlsx", "wrong-folder"),
        ]

    def test_file_url_id_and_sha1(self):
        self.make_db(self.rows)
        _, items = self.enrich()
        row = items["営業部/見積書.xlsx"]
        self.assertEqual(row["box_url"], "https://app.box.com/file/200")
        self.assertEqual(row["box_id"], "200")
        self.assertEqual(row["sha1"], "a94a8fe5")
        self.assertEqual(row["db_match"], "一致")

    def test_folder_url(self):
        self.make_db(self.rows)
        _, items = self.enrich()
        self.assertEqual(items["営業部"]["box_url"], "https://app.box.com/folder/100")

    def test_box_note_url(self):
        self.make_db(self.rows)
        _, items = self.enrich()
        self.assertEqual(items["営業部/議事録.boxnote"]["box_url"], "https://app.box.com/notes/300")

    def test_name_with_an_apostrophe(self):
        self.make_db(self.rows)
        _, items = self.enrich()
        self.assertEqual(items["it's mine.txt"]["box_id"], "400")

    def test_item_unknown_to_box_drive(self):
        self.make_db(self.rows)
        _, items = self.enrich()
        row = items["まだ無い.txt"]
        self.assertEqual(row["db_match"], "不一致")
        self.assertEqual(row["box_url"], "")

    def test_two_items_with_the_same_name_in_the_same_folder(self):
        self.make_db(self.rows + [("201", "100", "見積書.xlsx", None)])
        _, items = self.enrich()
        row = items["営業部/見積書.xlsx"]
        self.assertEqual(row["db_match"], "複数一致")
        self.assertEqual(row["box_id"], "")

    def test_contents_of_an_unmatched_folder_are_unmatched(self):
        self.make_db(self.rows[1:])
        _, items = self.enrich()
        self.assertEqual(items["営業部/見積書.xlsx"]["db_match"], "不一致")

    def test_counts(self):
        self.make_db(self.rows)
        counts, _ = self.enrich()
        self.assertEqual(counts, {"一致": 4, "不一致": 1, "複数一致": 0})

    def test_integer_id_columns(self):
        self.make_db([(int(a), int(b), c, d) for a, b, c, d in self.rows], id_type="INTEGER")
        _, items = self.enrich()
        self.assertEqual(items["営業部/見積書.xlsx"]["box_id"], "200")

    def test_id_columns_without_a_declared_type(self):
        self.make_db([(int(a), int(b), c, d) for a, b, c, d in self.rows], id_type="")
        _, items = self.enrich()
        self.assertEqual(items["営業部/見積書.xlsx"]["box_id"], "200")

    def test_root_id_other_than_zero(self):
        rows = [(a, "7777" if b == "0" else b, c, d) for a, b, c, d in self.rows]
        self.make_db(rows)
        _, items = self.enrich()
        self.assertEqual(items["営業部/見積書.xlsx"]["box_id"], "200")

    def test_custom_base_url(self):
        self.make_db(self.rows)
        _, items = self.enrich(base_url="https://example.app.box.com/")
        self.assertEqual(items["営業部"]["box_url"], "https://example.app.box.com/folder/100")


class CopyTest(DbTest):
    def setUp(self):
        super().setUp()
        self.make_file("a.txt", b"")
        self.rows = [("1", "0", "a.txt", "abc")]

    def test_rows_that_exist_only_in_the_wal_are_seen(self):
        self.make_db(self.rows, wal=True)  # 接続を開いたままなので、行は -wal にしかない
        self.assertGreater(os.path.getsize(self.db_path + "-wal"), 0)
        _, items = self.enrich()
        self.assertEqual(items["a.txt"]["box_id"], "1")

    def test_works_while_another_connection_is_in_a_write_transaction(self):
        conn = self.make_db(self.rows, wal=True)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE box_item SET box_id = '2'")
        _, items = self.enrich()
        self.assertEqual(items["a.txt"]["box_id"], "1")
        conn.rollback()

    def test_the_original_files_are_not_modified(self):
        self.make_db(self.rows, wal=True)

        def contents():
            result = {}
            for name in ("sync.db", "sync.db-wal"):
                with open(os.path.join(self.data_dir, name), "rb") as f:
                    result[name] = f.read()
            return result

        before, names = contents(), sorted(os.listdir(self.data_dir))
        self.enrich()
        self.assertEqual(contents(), before)
        self.assertEqual(sorted(os.listdir(self.data_dir)), names)

    def test_the_temporary_copy_is_removed(self):
        self.make_db(self.rows)
        scratch = os.path.join(self.tmp, "scratch")
        os.mkdir(scratch)
        with mock.patch.object(tempfile, "tempdir", scratch):
            self.enrich()
        self.assertEqual(os.listdir(scratch), [])

    def test_a_copy_taken_while_the_source_changed_is_retried(self):
        self.make_db(self.rows)
        real = boxdb._signature
        calls = []

        def changing(source):
            calls.append(None)
            return {"": (0, 0)} if len(calls) == 2 else real(source)

        with mock.patch.object(boxdb, "_signature", changing):
            _, items = self.enrich()
        self.assertEqual(len(calls), 4)
        self.assertEqual(items["a.txt"]["box_id"], "1")


class UnavailableTest(DbTest):
    def setUp(self):
        super().setUp()
        self.make_file("a.txt", b"")
        self.scan()
        self.csv = os.path.join(self.tmp, "scan.partial")
        with open(self.csv, "rb") as f:
            self.before = f.read()

    def assert_unavailable(self, message):
        with self.assertRaisesRegex(boxdb.BoxDbUnavailable, message):
            boxdb.enrich(self.csv, self.csv, self.data_dir, "https://app.box.com")
        with open(self.csv, "rb") as f:
            self.assertEqual(f.read(), self.before, "失敗したのに CSV が変わっている")
        self.assertFalse(os.path.exists(self.csv + ".enriching"))

    def test_no_database_file(self):
        self.assert_unavailable("ありません")

    def test_not_a_database(self):
        with open(self.db_path, "wb") as f:
            f.write(b"this is not sqlite" * 500)
        self.assert_unavailable("コピーできませんでした")

    def test_table_is_missing(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute("CREATE TABLE something_else (x)")
        conn.commit()
        conn.close()
        self.assert_unavailable("box_item テーブルがありません")

    def test_column_is_missing(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute("CREATE TABLE box_item (box_id, title)")
        conn.commit()
        conn.close()
        self.assert_unavailable("想定した列がありません")

    def test_root_cannot_be_identified(self):
        self.make_db([("1", "50", "unrelated.txt", None)]).close()
        self.assert_unavailable("ルートを特定できません")

    def test_file_is_locked(self):
        self.make_db([("1", "0", "a.txt", None)]).close()
        with mock.patch("shutil.copyfile", side_effect=PermissionError("locked")):
            self.assert_unavailable("コピーできませんでした")
