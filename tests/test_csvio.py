"""CSV の書式と、数式インジェクション対策（仕様書 7.4、T-05）。"""

import codecs
import io
import os

from box_inventory import csvio, schema

from .support import TempDirTest

COLUMNS = (("path", "相対パス"), ("name", "名前"))


class EscapeTest(TempDirTest):
    def test_formula_leading_characters_are_prefixed(self):
        leads = ["=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠"]
        for lead in leads:
            with self.subTest(lead=repr(lead)):
                self.assertEqual(csvio.escape(lead + "cmd"), "'" + lead + "cmd")

    def test_ordinary_values_are_untouched(self):
        for value in ["", "報告書.xlsx", "a=b", "1-2", "営業部/2026年"]:
            with self.subTest(value=value):
                self.assertEqual(csvio.escape(value), value)

    def test_value_that_already_starts_with_a_quote_is_prefixed(self):
        self.assertEqual(csvio.escape("'90s"), "''90s")

    def test_unescape_always_restores_the_original(self):
        for value in ["=1+1", "'=1+1", "''", "'", "plain", "", "＝全角", "-dash", "'90s"]:
            with self.subTest(value=value):
                self.assertEqual(csvio.unescape(csvio.escape(value)), value)


class WriterTest(TempDirTest):
    def write(self, records, csv_safe=True):
        buffer = io.BytesIO()
        writer = csvio.RowWriter(buffer, COLUMNS, csv_safe)
        writer.write_header()
        for record in records:
            writer.write(record)
        return buffer.getvalue()

    def test_starts_with_bom_and_japanese_header(self):
        data = self.write([])
        self.assertTrue(data.startswith(codecs.BOM_UTF8))
        self.assertEqual(data[3:].decode("utf-8"), '"相対パス","名前"\r\n')

    def test_every_field_is_quoted_and_lines_end_with_crlf(self):
        data = self.write([{"path": "a/b,c", "name": 'say "hi"'}])
        self.assertIn(b'"a/b,c","say ""hi"""\r\n', data)

    def test_missing_and_none_values_become_empty(self):
        data = self.write([{"path": None}])
        self.assertTrue(data.endswith(b'"",""\r\n'))

    def test_formulas_are_escaped_by_default(self):
        data = self.write([{"path": "=HYPERLINK(1)", "name": "x"}])
        self.assertIn(b'"\'=HYPERLINK(1)"', data)

    def test_escaping_can_be_turned_off(self):
        data = self.write([{"path": "=HYPERLINK(1)", "name": "x"}], csv_safe=False)
        self.assertIn(b'"=HYPERLINK(1)"', data)

    def test_a_name_with_a_lone_surrogate_does_not_break_the_row(self):
        data = self.write([{"path": "bad\udc80name", "name": "x"}])
        self.assertIn(b"bad\\udc80name", data)


class ReaderTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmp, "t.csv")

    def test_round_trip(self):
        values = ["=1+1", "'quoted", "改行\nあり", "カンマ,あり", '"引用"', "＠全角"]
        with open(self.path, "wb") as f:
            writer = csvio.RowWriter(f, COLUMNS)
            writer.write_header()
            for value in values:
                writer.write({"path": value, "name": value})
        rows = list(csvio.read_rows(self.path, COLUMNS))
        self.assertEqual([r["path"] for r in rows], values)

    def test_columns_are_found_by_header_not_by_position(self):
        with open(self.path, "w", encoding="utf-8-sig", newline="") as f:
            f.write("名前,メモ,相対パス\r\nn1,ignored,p1\r\n")
        self.assertEqual(list(csvio.read_rows(self.path, COLUMNS)), [{"path": "p1", "name": "n1"}])

    def test_missing_required_column_is_an_error(self):
        with open(self.path, "w", encoding="utf-8-sig", newline="") as f:
            f.write("名前\r\nn1\r\n")
        with self.assertRaisesRegex(csvio.CsvFormatError, "相対パス"):
            list(csvio.read_rows(self.path, COLUMNS, required=("path",)))

    def test_empty_file_is_an_error(self):
        open(self.path, "wb").close()
        with self.assertRaises(csvio.CsvFormatError):
            list(csvio.read_rows(self.path, COLUMNS))

    def test_shift_jis_file_is_an_error(self):
        with open(self.path, "wb") as f:
            f.write("相対パス,名前\r\n営業部,見積書\r\n".encode("cp932"))
        with self.assertRaisesRegex(csvio.CsvFormatError, "UTF-8"):
            list(csvio.read_rows(self.path, COLUMNS))


class SchemaTest(TempDirTest):
    def test_headers_are_unique_in_every_table(self):
        for columns in (schema.INVENTORY_COLUMNS, schema.SUMMARY_COLUMNS, schema.CHANGES_COLUMNS):
            headers = [header for _, header in columns]
            self.assertEqual(len(headers), len(set(headers)))

    def test_inventory_has_the_21_columns_of_the_spec(self):
        self.assertEqual(len(schema.INVENTORY_COLUMNS), 21)
