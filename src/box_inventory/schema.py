"""CSV の列と区分値の定義。

プログラムの中では内部名（英語）で扱い、CSV には日本語のヘッダーで書く。
列の意味は docs/box-drive-inventory-spec.md の 7 章。
"""

INVENTORY_COLUMNS = (
    ("item_type", "種別"),
    ("relative_path", "相対パス"),
    ("parent_path", "親フォルダ"),
    ("name", "名前"),
    ("extension", "拡張子"),
    ("depth", "階層"),
    ("size_bytes", "サイズ(バイト)"),
    ("modified_at", "更新日時"),
    ("created_at_local", "作成日時(ローカル)"),
    ("box_url", "BoxのURL"),
    ("box_id", "BoxアイテムID"),
    ("sha1", "SHA1"),
    ("local_state", "オンライン状態"),
    ("local_state_source", "状態の判定元"),
    ("attrs_hex", "ファイル属性(16進)"),
    ("path_length", "パス長"),
    ("warnings", "警告"),
    ("db_match", "DB突合結果"),
    ("scan_status", "取得結果"),
    ("error_detail", "エラー内容"),
    ("scanned_at", "取得日時"),
)

SUMMARY_COLUMNS = (
    ("relative_path", "相対パス"),
    ("depth", "階層"),
    ("direct_file_count", "直下ファイル数"),
    ("direct_folder_count", "直下フォルダ数"),
    ("total_file_count", "配下ファイル数(合計)"),
    ("total_folder_count", "配下フォルダ数(合計)"),
    ("direct_size_bytes", "直下サイズ(バイト)"),
    ("total_size_bytes", "配下サイズ(バイト)"),
    ("newest_modified_at", "最新の更新日時"),
    ("top_extensions", "主な拡張子(上位3)"),
    ("large_dir", "大規模フォルダ"),
    ("scan_status", "取得結果"),
)

CHANGES_COLUMNS = (
    ("change_type", "変更種別"),
    ("item_type", "種別"),
    ("relative_path", "相対パス"),
    ("parent_path", "親フォルダ"),
    ("name", "名前"),
    ("extension", "拡張子"),
    ("prev_modified_at", "前回の更新日時"),
    ("curr_modified_at", "今回の更新日時"),
    ("prev_size_bytes", "前回のサイズ(バイト)"),
    ("curr_size_bytes", "今回のサイズ(バイト)"),
    ("reason", "判定理由"),
    ("box_url", "BoxのURL"),
    ("prev_scanned_at", "前回の取得日時"),
    ("curr_scanned_at", "今回の取得日時"),
)

# 前回までにあって、今回見つからなかったもの。次の実行が DELETE かどうかを決めるのに使う
MISSING_COLUMNS = (
    ("item_type", "種別"),
    ("relative_path", "相対パス"),
    ("size_bytes", "サイズ(バイト)"),
    ("modified_at", "更新日時"),
    ("box_url", "BoxのURL"),
    ("scan_status", "取得結果"),
    ("scanned_at", "取得日時"),
    ("missing_state", "状態"),
    ("missing_in", "見つからなかったフォルダ"),
)

# 見つからなかったものの状態
MISSING_CANDIDATE = "削除候補"  # フォルダは読めたが、その中に無かった
MISSING_UNCHECKED = "確認できず"  # フォルダを読めず、有るか無いか分からない

# 種別
FILE = "ファイル"
FOLDER = "フォルダ"

# 取得結果
OK = "正常"
ERROR = "エラー"
NOT_SCANNED = "未走査"

# オンライン状態
ONLINE_ONLY = "オンラインのみ"
PINNED = "オフライン指定"
UNKNOWN = "不明"
SOURCE_ATTRS = "ファイル属性"
SOURCE_NONE = "なし"

# DB 突合結果
DB_MATCHED = "一致"
DB_UNMATCHED = "不一致"
DB_AMBIGUOUS = "複数一致"
DB_NOT_APPLICABLE = "対象外"

# 警告コード
W_PATH_TOO_LONG = "PATH_TOO_LONG"
W_NAME_TOO_LONG = "NAME_TOO_LONG"
W_TRAILING_DOT_OR_SPACE = "NAME_TRAILING_DOT_OR_SPACE"
W_LEADING_SPACE = "NAME_LEADING_SPACE"
W_RESERVED_CHAR = "NAME_RESERVED_CHAR"
W_LARGE_DIR = "LARGE_DIR"
W_LINK = "LINK"

# 変更種別と判定理由
CREATE = "CREATE"
UPDATE = "UPDATE"
DELETE = "DELETE"
REASON_NEW = "新規"
REASON_GONE = "消滅"
REASON_TYPE_CHANGED = "種別変更"
REASON_MTIME = "更新日時"
REASON_SIZE = "サイズ"
REASON_MTIME_AND_SIZE = "更新日時+サイズ"
