"""テストで共通に使う道具。"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

from box_inventory import csvio, scanner, schema, winfs

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_DIR, "src")
PACKAGE_DIR = os.path.join(SRC_DIR, "box_inventory")

windows_only = unittest.skipUnless(winfs.IS_WINDOWS, "Windows のファイルシステムでだけ確かめられる")


def _force_remove(func, path, _exc_info):
    os.chmod(path, stat.S_IWRITE)
    func(path)


class TempDirTest(unittest.TestCase):
    """テストごとに空の一時フォルダを用意する。"""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="box-inventory-test-"))
        self.addCleanup(shutil.rmtree, winfs.extended_path(self.tmp), onerror=_force_remove)
        self.root = os.path.join(self.tmp, "Box")
        os.mkdir(self.root)

    def make_file(self, relative, content=b""):
        path = winfs.join_relative(winfs.extended_path(self.root), relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
        return path

    def make_dir(self, relative):
        path = winfs.join_relative(winfs.extended_path(self.root), relative)
        os.makedirs(path, exist_ok=True)
        return path

    def scan(self, **options):
        """self.root を走査して、inventory の行を返す。"""
        partial = os.path.join(self.tmp, "scan.partial")
        options.setdefault("retries", 0)
        options.setdefault("slow_dir_sec", 0)
        if "subpaths" in options:
            options["subpaths"] = scanner.normalize_subpaths(options["subpaths"])
        s = scanner.Scanner(scanner.ScanOptions(root=self.root, **options), partial, lambda cp: None)
        self.assertTrue(s.run(s.start()))
        return read_inventory(partial, options.get("csv_safe", True))


def read_inventory(path, csv_safe=True):
    return list(csvio.read_rows(path, schema.INVENTORY_COLUMNS, csv_safe))


def by_path(rows):
    return {row["relative_path"]: row for row in rows}


def run_cli(*args, cwd=None):
    """実際の起動方法（python src/box_inventory）で実行する。"""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    return subprocess.run(
        [sys.executable, "-B", PACKAGE_DIR] + list(args),
        cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", timeout=120,
    )
