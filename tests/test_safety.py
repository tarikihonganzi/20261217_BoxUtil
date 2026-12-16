"""Box フォルダに何もしないこと（テスト方針の優先度 1・2、T-04、FR-13）。

CLI を、監査フック（sys.addaudithook）を仕掛けたプロセスで実行する。Box フォルダ配下への
open と、書き込み系の操作を、どのモジュールから呼ばれたかに関係なく捕まえられる。
"""

import os
import subprocess
import sys

from .support import SRC_DIR, TempDirTest

RUNNER = r"""
import os, sys

src, root, mode = sys.argv[1], os.path.normcase(sys.argv[2]), sys.argv[3]
sys.path.insert(0, src)
from box_inventory import cli

watched = {
    "open", "os.remove", "os.rmdir", "os.mkdir", "os.rename", "os.truncate", "os.utime",
    "os.chmod", "os.link", "os.symlink", "shutil.copyfile", "shutil.move", "shutil.rmtree",
}
violations = []

def inside(value):
    if isinstance(value, bytes):
        value = os.fsdecode(value)
    elif isinstance(value, os.PathLike):
        value = os.fspath(value)
    if not isinstance(value, str):
        return False
    if value.startswith("\\\\?\\"):
        value = value[4:]
    path = os.path.normcase(os.path.abspath(value))
    return path == root or path.startswith(root + os.sep)

def hook(event, args):
    if event in watched:
        for value in args:
            if inside(value):
                violations.append("%s %s" % (event, value))
                break

sys.addaudithook(hook)
if mode == "control":
    open(os.path.join(sys.argv[2], "sub", "data.bin"), "rb").close()
    code = 0
else:
    code = cli.main(sys.argv[4:])

for v in violations:
    print("VIOLATION:", v)
sys.exit(99 if violations else code)
"""


class SafetyTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.make_file("sub/data.bin", b"do not read me" * 100)
        self.make_file("sub/deeper/日本語.docx", b"do not read me")
        self.make_file("=formula.csv", b"do not read me")

    def run_watched(self, *args, mode="cli"):
        return subprocess.run(
            [sys.executable, "-B", "-c", RUNNER, SRC_DIR, self.root, mode] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", timeout=120,
            env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        )

    def snapshot(self):
        result = {}
        for folder, dirs, files in os.walk(self.root):
            for name in dirs + files:
                path = os.path.join(folder, name)
                st = os.stat(path)
                result[os.path.relpath(path, self.root)] = (st.st_size, st.st_mtime_ns)
        return result

    def test_the_watcher_really_catches_a_read(self):
        """このテストが落ちるなら、下のテストが通っても何の証明にもならない。"""
        result = self.run_watched(mode="control")
        self.assertEqual(result.returncode, 99, result.stderr)
        self.assertIn("VIOLATION: open", result.stdout)

    def test_full_scan_opens_no_file_in_the_box_folder(self):
        result = self.run_watched("--root", self.root, "--settle-sec", "0",
                                  "--out-dir", os.path.join(self.tmp, "out"))
        self.assertNotIn("VIOLATION", result.stdout)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_scan_with_attributes_and_diff_opens_no_file_in_the_box_folder(self):
        first = os.path.join(self.tmp, "out1")
        self.run_watched("--root", self.root, "--settle-sec", "0", "--out-dir", first)
        result = self.run_watched("--root", self.root, "--settle-sec", "0",
                                  "--out-dir", os.path.join(self.tmp, "out2"),
                                  "--use-attrs", "--baseline", os.path.join(first, "inventory.csv"))
        self.assertNotIn("VIOLATION", result.stdout)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_box_folder_is_identical_afterwards(self):
        before = self.snapshot()
        result = self.run_watched("--root", self.root, "--settle-sec", "0",
                                  "--out-dir", os.path.join(self.tmp, "out"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
