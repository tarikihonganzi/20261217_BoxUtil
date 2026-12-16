"""入口。リポジトリのルートで `python src/box_inventory` と実行する。"""

import os
import sys

if not __package__:
    # インストールせずに、ソースのまま実行できるようにする。
    # https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from box_inventory.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
