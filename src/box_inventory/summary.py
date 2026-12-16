"""inventory.csv から、フォルダ単位の集計と全体の件数を作る。"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict

from . import csvio, schema


class _Folder:
    __slots__ = ("depth", "status", "large", "direct_files", "direct_folders",
                 "total_files", "total_folders", "direct_size", "total_size",
                 "newest", "extensions")

    def __init__(self, depth: int, status: str, large: bool):
        self.depth = depth
        self.status = status
        self.large = large
        self.direct_files = 0
        self.direct_folders = 0
        self.total_files = 0
        self.total_folders = 0
        self.direct_size = 0
        self.total_size = 0
        self.newest = ""
        self.extensions: Counter = Counter()


def summarize(
    inventory_path: str,
    summary_path: str,
    csv_safe: bool = True,
    include_root: bool = True,
) -> Dict[str, Any]:
    """folders_summary.csv を書き、run_summary.json に載せる件数を返す。"""
    folders: Dict[str, _Folder] = {}  # 挿入順 = CSV の順。親は必ず子より前にある
    if include_root:
        folders[""] = _Folder(0, schema.OK, False)

    counts = {"files": 0, "folders": 0, "total_size_bytes": 0, "errors": 0}
    warning_counts: Counter = Counter()
    large_dirs = []

    for row in csvio.read_rows(inventory_path, schema.INVENTORY_COLUMNS, csv_safe):
        path, parent = row["relative_path"], row["parent_path"]
        warnings = row["warnings"].split(";") if row["warnings"] else []
        warning_counts.update(warnings)
        if row["scan_status"] == schema.ERROR:
            counts["errors"] += 1

        owner = folders.get(parent)
        if row["item_type"] == schema.FOLDER:
            counts["folders"] += 1
            large = schema.W_LARGE_DIR in warnings
            if large:
                large_dirs.append(path)
            folders[path] = _Folder(int(row["depth"]), row["scan_status"], large)
            if owner is not None:
                owner.direct_folders += 1
        else:
            counts["files"] += 1
            size = int(row["size_bytes"] or 0)
            counts["total_size_bytes"] += size
            if owner is not None:
                owner.direct_files += 1
                owner.direct_size += size
                owner.newest = max(owner.newest, row["modified_at"])
                if row["extension"]:
                    owner.extensions[row["extension"]] += 1

    # 子から親へ、合計を積み上げる
    for path in reversed(list(folders)):
        folder = folders[path]
        folder.total_files += folder.direct_files
        folder.total_folders += folder.direct_folders
        folder.total_size += folder.direct_size
        if not path:
            continue
        parent = folders.get(path.rpartition("/")[0])
        if parent is not None:
            parent.total_files += folder.total_files
            parent.total_folders += folder.total_folders
            parent.total_size += folder.total_size
            parent.newest = max(parent.newest, folder.newest)
            parent.extensions.update(folder.extensions)

    with open(summary_path, "wb") as f:
        writer = csvio.RowWriter(f, schema.SUMMARY_COLUMNS, csv_safe)
        writer.write_header()
        for path, folder in folders.items():
            top = sorted(folder.extensions.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
            writer.write({
                "relative_path": path,
                "depth": folder.depth,
                "direct_file_count": folder.direct_files,
                "direct_folder_count": folder.direct_folders,
                "total_file_count": folder.total_files,
                "total_folder_count": folder.total_folders,
                "direct_size_bytes": folder.direct_size,
                "total_size_bytes": folder.total_size,
                "newest_modified_at": folder.newest,
                "top_extensions": ";".join("%s:%d" % kv for kv in top),
                "large_dir": "はい" if folder.large else "",
                "scan_status": folder.status,
            })

    counts["warnings"] = dict(sorted(warning_counts.items()))
    counts["large_dirs"] = large_dirs
    return counts
