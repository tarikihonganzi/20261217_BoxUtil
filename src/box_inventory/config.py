"""既定値と、Box Drive 固有の仮定。

Box Drive の内部仕様に関する値（特に DB_*）は非公式で、実機で違っていれば
ここを直す。根拠は docs/box-drive-research.md の 5 章。
"""

# ---- Box フォルダの場所
ROOT_FOLDER_NAME = "Box"  # 既定は %USERPROFILE%\Box
REGISTRY_KEY = r"SOFTWARE\Box\Box"  # HKLM
REGISTRY_ROOT_VALUE = "CustomBoxLocation"

# ---- Box Drive 本体
BOX_EXE = r"C:\Program Files\Box\Box\Box.exe"
BOX_CLOUD_FILES_DIR = r"C:\Program Files\Box\Box\FS\cf"  # 新方式にだけある

# ---- ローカル DB（非公式）
DB_DIR_PARTS = ("Box", "Box", "data")  # %LOCALAPPDATA% からの相対
DB_FILE = "sync.db"
DB_COPY_SUFFIXES = ("", "-wal", "-journal")  # -shm は SQLite が作り直す
DB_TABLE = "box_item"
DB_COL_ID = "box_id"
DB_COL_PARENT = "parent_item_id"
DB_COL_NAME = "name"
DB_ROOT_ID = "0"
DB_COPY_ATTEMPTS = 3
DB_COPY_RETRY_SEC = 1.0

# ---- URL
DEFAULT_BASE_URL = "https://app.box.com"
BOX_NOTE_SUFFIX = ".boxnote"

# ---- 走査
DEFAULT_OUTPUT_DIR = "output"
DEFAULT_RETRIES = 2
DEFAULT_SLOW_DIR_SEC = 30
CHECKPOINT_EVERY_DIRS = 50
CHECKPOINT_EVERY_SEC = 30
PROGRESS_EVERY_SEC = 30

# ---- 警告のしきい値
LARGE_DIR_THRESHOLD = 15000
PATH_TOO_LONG_CHARS = 260
NAME_TOO_LONG_CHARS = 255
RESERVED_CHARS = frozenset('<>:"|?*')
