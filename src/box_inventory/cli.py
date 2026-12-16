"""引数の解釈と、処理の順序。"""

from __future__ import annotations

import argparse
import json
import logging
import os
import platform
import signal
import sys
import threading
import time
from dataclasses import asdict
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import (__version__, boxdb, config, csvio, differ, env_check, scanner, settle, summary,
               winfs)

EXIT_OK = 0
EXIT_USAGE = 1
EXIT_NO_ROOT = 2
EXIT_WITH_ERRORS = 3
EXIT_INTERRUPTED = 4
EXIT_UNEXPECTED = 5
EXIT_UNSETTLED = 6

STATE_FILE = "state.json"
STATE_FORMAT = 2

log = logging.getLogger("box_inventory")


class CliError(Exception):
    def __init__(self, message: str, exit_code: int = EXIT_USAGE):
        super().__init__(message)
        self.exit_code = exit_code


class _Unsettled(Exception):
    """読み直しても、フォルダの中身が落ち着かなかった。"""

    def __init__(self, folders: List[str]):
        super().__init__()
        self.folders = folders


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, "エラー: %s\n" % message)


def _non_negative(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("0 以上を指定してください")
    return value


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("1 以上を指定してください")
    return value


def _at_least_two(text: str) -> int:
    value = int(text)
    if value < 2:
        raise argparse.ArgumentTypeError("2 以上を指定してください（読み直して比べるため）")
    return value


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="python src/box_inventory",
        description="Box Drive のフォルダ構成を、ファイルの中身を読まずに CSV へ書き出します。",
        allow_abbrev=False,
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--check-env", action="store_true", help="環境を調べて表示し、終了する")
    mode.add_argument("--diff", nargs=2, metavar=("PREV", "CURR"),
                      help="走査せずに、2 つの inventory.csv を比べる")
    mode.add_argument("--resume", metavar="DIR", help="中断した実行を、出力フォルダを指定して再開する")

    p.add_argument("--root", metavar="PATH", help="Box フォルダ（省略時は自動検出）")
    p.add_argument("--subpath", metavar="REL", action="append", default=[],
                   help="走査するフォルダ。Box フォルダからの相対パス。複数指定可")
    p.add_argument("--exclude", metavar="GLOB", action="append", default=[],
                   help="除外するパターン。Box フォルダからの相対パスに対する glob。複数指定可")
    p.add_argument("--max-depth", metavar="N", type=_positive, help="出力する階層の上限")
    p.add_argument("--out-dir", metavar="DIR", help="出力先（省略時は ./output/<日時>/）")
    p.add_argument("--baseline", metavar="PATH",
                   help="比較する前回の inventory.csv。latest で、同じ条件の直近の実行")
    p.add_argument("--use-box-db", action="store_true",
                   help="Box Drive の sync.db から URL・ID・SHA1 を補完する")
    p.add_argument("--box-data-dir", metavar="DIR", help="sync.db のあるフォルダ")
    p.add_argument("--box-base-url", metavar="URL", default=config.DEFAULT_BASE_URL,
                   help="URL の先頭（既定: %(default)s）")
    p.add_argument("--use-attrs", action="store_true",
                   help="ファイル属性からオンライン状態を判定する（実機で検証してから使う）")
    p.add_argument("--no-csv-safe", action="store_true", help="数式インジェクション対策をしない")
    p.add_argument("--delay-ms", metavar="N", type=_non_negative, default=0,
                   help="フォルダごとに待つミリ秒数")
    p.add_argument("--retries", metavar="N", type=_non_negative, default=config.DEFAULT_RETRIES,
                   help="列挙に失敗したときの再試行回数（既定: %(default)s）")
    p.add_argument("--slow-dir-sec", metavar="N", type=_non_negative,
                   default=config.DEFAULT_SLOW_DIR_SEC,
                   help="列挙にこの秒数以上かかったら知らせる。0 で無効（既定: %(default)s）")
    p.add_argument("--settle-sec", metavar="N", type=_non_negative,
                   default=config.DEFAULT_SETTLE_SEC,
                   help="読み込み途中のフォルダを拾うため、読み直す前に待つ秒数（既定: %(default)s）")
    p.add_argument("--max-passes", metavar="N", type=_at_least_two,
                   default=config.DEFAULT_MAX_PASSES,
                   help="中身が落ち着くまでに走査する回数の上限（既定: %(default)s）")
    p.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    return p


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # cp932 に無い文字（絵文字など）がパスに含まれていても、表示で落ちないようにする
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")

    args = build_parser().parse_args(argv)
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(message)s"))
    console.setLevel(args.log_level)
    log.setLevel(logging.DEBUG)
    log.addHandler(console)
    try:
        if args.check_env:
            return _check_env(args)
        if args.diff:
            return _diff_only(args)
        if args.resume:
            return _resume(args.resume)
        return _scan(args)
    except CliError as exc:
        log.error("エラー: %s", exc)
        return exc.exit_code
    except csvio.CsvFormatError as exc:
        log.error("エラー: %s", exc)
        return EXIT_USAGE
    except KeyboardInterrupt:
        log.error("中断しました")
        return EXIT_INTERRUPTED
    except Exception:
        log.exception("予期しないエラーが起きました")
        return EXIT_UNEXPECTED
    finally:
        log.removeHandler(console)


def _check_env(args: argparse.Namespace) -> int:
    info = env_check.collect(args.box_data_dir or boxdb.default_data_dir(),
                             with_db_schema=args.use_box_db)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return EXIT_OK


def _new_output_dir(suffix: str = "") -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S") + suffix
    path = os.path.abspath(os.path.join(config.DEFAULT_OUTPUT_DIR, stamp))
    candidate, n = path, 2
    while os.path.exists(candidate):
        candidate, n = "%s_%d" % (path, n), n + 1
    return candidate


def _is_inside(path: str, root: str) -> bool:
    for resolve in (os.path.abspath, os.path.realpath):
        p, r = os.path.normcase(resolve(path)), os.path.normcase(resolve(root))
        try:
            if os.path.commonpath([p, r]) == r:
                return True
        except ValueError:  # ドライブが違う
            pass
    return False


def _resolve_root(value: Optional[str]) -> str:
    root = value or env_check.detect_root()
    if not root:
        raise CliError("Box フォルダが見つかりません。--root で場所を指定してください。", EXIT_NO_ROOT)
    root = os.path.abspath(root)
    if not os.path.isdir(winfs.extended_path(root)):
        raise CliError("Box フォルダがありません（Box Drive は起動していますか？）: %s" % root,
                       EXIT_NO_ROOT)
    return root


def _write_json(path: str, data: Dict[str, Any]) -> None:
    """書きかけのファイルが残らないように、別名で書いてから置き換える。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # ウイルス対策ソフトなどが一瞬つかんでいることがある
            if attempt == 4:
                raise
            time.sleep(0.2)


def _diff_only(args: argparse.Namespace) -> int:
    prev_path, curr_path = args.diff
    for path in (prev_path, curr_path):
        if not os.path.isfile(path):
            raise CliError("ファイルがありません: %s" % path)
    prev, curr = differ.load_baseline(prev_path), differ.load(curr_path)
    result = differ.compare(prev, curr, winfs.format_timestamp(time.time()))

    out_dir = os.path.abspath(args.out_dir) if args.out_dir else _new_output_dir("_diff")
    if curr.meta and _is_inside(out_dir, curr.meta.root):
        raise CliError("出力先は、Box フォルダの外にしてください: %s" % out_dir)
    target = os.path.join(out_dir, "changes.csv")
    missing = os.path.join(out_dir, differ.MISSING_FILE)
    for existing in (target, missing):
        if os.path.exists(existing):
            raise CliError("すでに %s があります。別の --out-dir を指定してください: %s"
                           % (os.path.basename(existing), out_dir))
    os.makedirs(out_dir, exist_ok=True)
    differ.write_changes(target, result, csv_safe=not args.no_csv_safe)
    differ.write_missing(missing, result, csv_safe=not args.no_csv_safe)
    for warning in result.warnings:
        log.warning("注意: %s", warning)
    _print_diff_counts(result.counts())
    log.info("出力: %s", target)
    return EXIT_OK


def _print_diff_counts(counts: Dict[str, int]) -> None:
    log.info("差分: CREATE %d / UPDATE %d / DELETE %d", counts["CREATE"], counts["UPDATE"],
             counts["DELETE"])
    if counts["candidates"]:
        log.info("削除候補 %d 件（今回見つからなかったもの。次の実行でも見つからなければ DELETE に"
                 "します。内容は missing.csv）", counts["candidates"])
    if counts["pending"]:
        log.warning("判定保留 %d 件（読めなかったフォルダの配下など。CREATE / DELETE には含めていません）",
                    counts["pending"])
    if counts["out_of_scope"]:
        log.info("比較対象外 %d 件（前回と今回で、走査した範囲が違う部分）", counts["out_of_scope"])
    if counts["uncomparable"]:
        log.info("比較不可 %d 件（更新日時かサイズが取れていないファイル）", counts["uncomparable"])


def _resolve_baseline(value: Optional[str], out_dir: str, opts: scanner.ScanOptions) -> Optional[str]:
    if not value:
        return None
    if value == "latest":
        scope = differ.Scope(opts.subpaths, opts.excludes, opts.max_depth)
        found = differ.find_latest(os.path.dirname(out_dir), opts.root, scope)
        if found:
            log.info("比べる相手（前回の結果）: %s", found)
        else:
            log.info("同じ条件の前回の結果が無いため、今回は差分を作りません")
        return found
    path = os.path.abspath(value)
    if not os.path.isfile(path):
        raise CliError("--baseline のファイルがありません: %s" % value)
    differ.load_baseline(path)  # 長い走査の後で気づくことにならないよう、先に読めるか確かめる
    return path


def _scan(args: argparse.Namespace) -> int:
    root = _resolve_root(args.root)
    try:
        subpaths = scanner.normalize_subpaths(args.subpath)
    except ValueError as exc:
        raise CliError(str(exc))
    opts = scanner.ScanOptions(
        root=root,
        subpaths=subpaths,
        excludes=scanner.normalize_excludes(args.exclude),
        max_depth=args.max_depth,
        csv_safe=not args.no_csv_safe,
        use_attrs=args.use_attrs,
        retries=args.retries,
        delay_ms=args.delay_ms,
        slow_dir_sec=args.slow_dir_sec,
    )

    out_dir = os.path.abspath(args.out_dir) if args.out_dir else _new_output_dir()
    if _is_inside(out_dir, root):
        raise CliError("出力先は、Box フォルダの外にしてください: %s" % out_dir)
    if os.path.isdir(out_dir) and os.listdir(out_dir):
        raise CliError("出力先が空ではありません。別の --out-dir を指定してください: %s" % out_dir)
    baseline = _resolve_baseline(args.baseline, out_dir, opts)

    os.makedirs(out_dir, exist_ok=True)
    state = {
        "format": STATE_FORMAT,
        "options": asdict(opts),
        "started_at": datetime.now().isoformat(timespec="microseconds"),
        "utc_offset_minutes": time.localtime().tm_gmtoff // 60,
        "baseline": baseline,
        "chain": bool(args.baseline),
        "settle": {"wait_sec": args.settle_sec, "max_passes": args.max_passes},
        "pass": 1,  # 何回目の走査の途中か
        "checkpoint": None,  # その回の再開位置。None は、まだ始めていない
        "box_db": {
            "enabled": args.use_box_db,
            "data_dir": os.path.abspath(args.box_data_dir or boxdb.default_data_dir()),
            "base_url": args.box_base_url,
        },
    }
    return _execute(out_dir, opts, state, resumed=False)


def _resume(value: str) -> int:
    out_dir = os.path.abspath(value)
    state_path = os.path.join(out_dir, STATE_FILE)
    try:
        with open(state_path, encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        raise CliError("再開できる実行がありません（%s が無い）: %s" % (STATE_FILE, out_dir))
    if state.get("format") != STATE_FORMAT:
        raise CliError("この state.json は、このバージョンでは再開できません: %s" % state_path)
    saved = dict(state["options"])
    saved["subpaths"] = tuple(saved["subpaths"])
    saved["excludes"] = tuple(saved["excludes"])
    opts = scanner.ScanOptions(**saved)
    _resolve_root(opts.root)
    return _execute(out_dir, opts, state, resumed=True)


def _install_stop_handler() -> "tuple[Callable[[], bool], Callable[[], None]]":
    """1 回目の Ctrl+C は区切りで止める。2 回目は、その場で止める。"""
    stop = threading.Event()
    if threading.current_thread() is not threading.main_thread():
        return stop.is_set, lambda: None

    def handler(signum: int, frame: Any) -> None:
        if stop.is_set():
            raise KeyboardInterrupt
        stop.set()
        log.warning("中断します。処理中のフォルダが終わるまで待ちます（すぐ止めるにはもう一度 Ctrl+C）")

    previous = signal.signal(signal.SIGINT, handler)
    return stop.is_set, lambda: signal.signal(signal.SIGINT, previous)


def _execute(out_dir: str, opts: scanner.ScanOptions, state: Dict[str, Any], resumed: bool) -> int:
    file_log = logging.FileHandler(os.path.join(out_dir, "run.log"), encoding="utf-8")
    file_log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(file_log)
    should_stop, restore_signal = _install_stop_handler()
    try:
        return _run_pipeline(out_dir, opts, state, resumed, should_stop)
    except KeyboardInterrupt:
        _log_resume_hint(out_dir)
        return EXIT_INTERRUPTED
    finally:
        restore_signal()
        log.removeHandler(file_log)
        file_log.close()


def _log_resume_hint(out_dir: str) -> None:
    log.warning('中断しました。続きから実行するには: python src/box_inventory --resume "%s"', out_dir)


def _log_unsettled(out_dir: str, folders: List[str]) -> None:
    log.warning("フォルダの中身が、読み直しても落ち着きませんでした。")
    log.warning("Box Drive の読み込みが続いているか、ファイルの追加や削除が続いています。")
    log.warning("途中の状態で比べると結果を間違えるので、一覧も差分も作っていません。")
    for folder in folders[:5]:
        log.warning("  まだ変わっているフォルダ: %s", folder or "(Box フォルダの直下)")
    if len(folders) > 5:
        log.warning("  ほか %d 個", len(folders) - 5)
    log.warning('時間をおいてから、続きを実行してください: python src/box_inventory --resume "%s"',
                out_dir)


def _wait(seconds: int, should_stop: Callable[[], bool]) -> bool:
    """seconds 秒待つ。待っている間に中断を頼まれたら False。"""
    deadline = time.monotonic() + seconds
    while True:
        if should_stop():
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(0.2, remaining))


def _scan_until_settled(
    out_dir: str, opts: scanner.ScanOptions, state: Dict[str, Any], should_stop: Callable[[], bool],
) -> Optional[Tuple[str, List[Tuple[str, float]]]]:
    """2 回続けて同じ中身になるまで、走査を繰り返す。

    返すのは (採用する回の CSV, 列挙が遅かったフォルダ)。中断したときは None。
    上限まで走査しても落ち着かなければ _Unsettled。
    """
    state_path = os.path.join(out_dir, STATE_FILE)

    def save_checkpoint(checkpoint: scanner.Checkpoint) -> None:
        state["checkpoint"] = asdict(checkpoint)
        _write_json(state_path, state)

    slowest: Dict[str, float] = {}
    passes_now = 0  # この起動で走査し終えた回数
    while True:
        number = state["pass"]
        path = settle.pass_path(out_dir, number)
        scan = scanner.Scanner(opts, path, save_checkpoint, should_stop)
        if state["checkpoint"] is None:
            if number > 1:
                wait_sec = state["settle"]["wait_sec"]
                log.info("読み込み途中のフォルダがないか、%d 秒待ってから読み直します", wait_sec)
                if not _wait(wait_sec, should_stop):
                    return None
            checkpoint = scan.start()
            save_checkpoint(checkpoint)
        else:
            checkpoint = scanner.Checkpoint(**state["checkpoint"])

        if not scan.run(checkpoint):
            return None
        for folder, seconds in scan.slowest_dirs:
            slowest[folder] = max(seconds, slowest.get(folder, 0.0))
        passes_now += 1

        listing = settle.read_listing(path, opts.csv_safe)
        log.info("%d 回目の走査: %d 件", number, len(listing))
        changed: List[str] = []
        if number > 1:
            previous = settle.read_listing(settle.pass_path(out_dir, number - 1), opts.csv_safe)
            changed = settle.changed_folders(previous, listing)
            if not changed:
                log.info("前の回と同じ中身だったので、読み込みは終わっているとみなします")
                ranked = sorted(slowest.items(), key=lambda item: item[1], reverse=True)
                return path, ranked[:10]
            log.info("前の回から、%d 個のフォルダで中身が変わりました", len(changed))

        # 次の回へ進んだことを先に記録してから、要らなくなった回のファイルを消す
        state["pass"] = number + 1
        state["checkpoint"] = None
        _write_json(state_path, state)
        if number > 1:
            os.remove(settle.pass_path(out_dir, number - 1))
        if passes_now >= state["settle"]["max_passes"]:
            raise _Unsettled(changed)


def _run_pipeline(out_dir: str, opts: scanner.ScanOptions, state: Dict[str, Any], resumed: bool,
                  should_stop: Callable[[], bool]) -> int:
    state_path = os.path.join(out_dir, STATE_FILE)
    inventory = os.path.join(out_dir, differ.INVENTORY_FILE)
    clock = time.monotonic()

    log.info("Box フォルダ: %s", opts.root)
    for sub in opts.subpaths:
        log.info("走査するフォルダ: %s", sub)
    log.info("出力先: %s", out_dir)

    slowest: List[Tuple[str, float]] = []
    # inventory.csv は、走査と補完が終わった時点で一度に現れる。
    # 再開時にすでに在れば、残っているのは集計から先だけ。
    if not (resumed and os.path.exists(inventory)):
        try:
            scanned = _scan_until_settled(out_dir, opts, state, should_stop)
        except scanner.RootUnreadable as exc:
            raise CliError("Box フォルダの中身を読めませんでした（Box Drive は起動していますか？）: %s" % exc,
                           EXIT_NO_ROOT)
        except _Unsettled as exc:
            _log_unsettled(out_dir, exc.folders)
            return EXIT_UNSETTLED
        if scanned is None:
            _log_resume_hint(out_dir)
            return EXIT_INTERRUPTED
        settled, slowest = scanned

        enriched = False
        if state["box_db"]["enabled"]:
            log.info("sync.db から URL などを補完しています")
            try:
                matches = boxdb.enrich(settled, inventory, state["box_db"]["data_dir"],
                                       state["box_db"]["base_url"], opts.csv_safe)
            except boxdb.BoxDbUnavailable as exc:
                log.warning("注意: DB 補完を行わずに続けます: %s", exc)
                state["box_db"]["result"] = {"status": "unavailable", "reason": str(exc)}
            else:
                state["box_db"]["result"] = {"status": "ok", "counts": matches}
                enriched = True
        if not enriched:
            os.replace(settled, inventory)
    settle.remove_pass_files(out_dir)

    counts = summary.summarize(inventory, os.path.join(out_dir, "folders_summary.csv"),
                               opts.csv_safe, include_root=not opts.subpaths)
    counts["excluded"] = state["checkpoint"]["excluded"]
    exit_code = EXIT_WITH_ERRORS if counts["errors"] else EXIT_OK

    run_summary: Dict[str, Any] = {
        "tool_version": __version__,
        "completed": True,
        "exit_code": exit_code,
        "started_at": state["started_at"],
        "finished_at": datetime.now().isoformat(timespec="microseconds"),
        "last_session_seconds": round(time.monotonic() - clock, 1),
        "passes": state["pass"],
        "chain": state["chain"],
        "scan": {
            "root": opts.root,
            "subpaths": list(opts.subpaths),
            "excludes": list(opts.excludes),
            "max_depth": opts.max_depth,
        },
        "csv_safe": opts.csv_safe,
        "utc_offset_minutes": state["utc_offset_minutes"],
        "counts": counts,
        "box_db": state["box_db"],
        "slowest_dirs": [{"path": p, "seconds": s} for p, s in slowest],
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "box_drive_version": env_check.file_version(config.BOX_EXE),
        },
    }

    if state["baseline"]:
        meta = differ.Meta.from_summary(run_summary)
        result = differ.compare(differ.load_baseline(state["baseline"]), differ.load(inventory, meta),
                                winfs.format_timestamp(time.time()))
        differ.write_changes(os.path.join(out_dir, "changes.csv"), result, opts.csv_safe)
        differ.write_missing(os.path.join(out_dir, differ.MISSING_FILE), result, opts.csv_safe)
        for warning in result.warnings:
            log.warning("注意: %s", warning)
        run_summary["diff"] = dict(result.counts(), baseline=state["baseline"])

    _write_json(os.path.join(out_dir, differ.RUN_SUMMARY_FILE), run_summary)
    os.remove(state_path)

    log.info("完了: ファイル %d 件、フォルダ %d 件、合計 %s バイト",
             counts["files"], counts["folders"], format(counts["total_size_bytes"], ","))
    if counts["errors"]:
        log.warning("読めなかった項目が %d 件あります。inventory.csv の「取得結果」列を見てください",
                    counts["errors"])
    if state["baseline"]:
        _print_diff_counts(run_summary["diff"])
    log.info("結果: %s", out_dir)
    return exit_code
