# Box Drive フォルダ構成インベントリ出力スクリプト 仕様書（v0.5）

- 作成日: 2026-12-15
- ステータス: 実装済み。実行 PC での受入テスト待ち（§11.2。未確定事項は §14 に集約）
- 改訂履歴:
  - v0.5（2026-12-17）: 実装前の設計見直しを反映。DB からの状態判定は v1 では行わない（D-13）、`sync.db` のコピーは走査の後、name surrogate による辿り分け、CSV は全フィールド引用符＋全角の数式文字も対象、完走前は `inventory.csv.partial`。設計は [design.md](design.md)、テスト方針は [test-plan.md](test-plan.md)
  - v0.4（2026-12-17）: リポジトリのフォルダ構成を決定（§12、D-12）。文書は `docs/`、コードは `src/`
  - v0.3（2026-12-15）: **差分出力（CREATE / UPDATE / DELETE）を追加**（FR-17〜FR-21、§7.6）。UPDATE は更新日時またはサイズの違い、フォルダは CREATE と DELETE のみ、名前変更・移動は DELETE + CREATE、差分は `changes.csv` に出力
  - v0.2（2026-12-15）: 確認事項の回答を反映。Python 3.8 以降で .py 配布（exe 化なし）、DB 補完はオプションで実装、CSV のヘッダーと区分値は日本語、走査は特定フォルダ中心で数万ファイル以上の規模を想定
  - v0.1（2026-12-15）: 初版
- 関連資料: [box-drive-research.md](box-drive-research.md)（調査レポート。本書の「§R○」は同レポートの章番号）

---

## 1. 目的と背景

Box Drive 配下のフォルダ構成とファイルの概要を **CSV** にまとめる。Box は大量のファイルを保管でき、Box Drive はファイルをすぐには読み込めず、全件のダウンロードもできない。

そこで本スクリプトは **ファイルの内容を取得せず、メタデータだけ**で一覧を作る（理由は §3.3）。

さらに、**前回の一覧と比べて、何が増え（CREATE）、変わり（UPDATE）、無くなったか（DELETE）** を `changes.csv` に出力できる。

## 2. スコープ

### 2.1 スコープ内（v1）

- Box Drive のマウント先（Box フォルダ）を走査し、**フォルダ・ファイルごとの一覧 CSV**を出力する。
- **フォルダ単位の集計 CSV**（件数・サイズ・拡張子の内訳など）を出力する。
- オプションで、Box Drive の**ローカル DB（`sync.db`）から Box の URL・ID・sha1 を補完**する（§8）。
- 中断・再開、エラー記録、実行サマリの出力。
- **前回の `inventory.csv` との差分**（CREATE / UPDATE / DELETE）を `changes.csv` に出力（FR-17〜FR-21）。

### 2.2 スコープ外（v1 では実装しない）

- **ファイルの内容の取得**（先頭 n 文字の抜粋、ハッシュ計算、内容に基づく要約など）。将来拡張（§13）。
- Box API / Box CLI の利用（この環境では使えない）。
- macOS 対応（`~/Library/CloudStorage/Box-Box`）。
- Box Drive の設定変更、キャッシュの削除、ログアウト、Box 上のデータの変更・削除。

## 3. 前提と制約

### 3.1 環境

| 項目 | 内容 |
|---|---|
| 開発 PC（この PC） | Windows 11、Python 3.12.6。**Box Drive は未インストール**（実機での動作確認は不可） |
| 実行 PC | Windows（想定）。Box Drive インストール済み。**Box Drive のバージョンと新旧アーキテクチャは未確認**（§R3.3） |
| Python | 実行 PC では **Python を使える（または導入できる）**（§14 Q1）。標準ライブラリのみで実装し、**Python 3.8 以降で動作**させる（推奨 3.12）。exe 化は行わない |
| 実行 PC に入れるもの | **DB ソフトは不要**。`sync.db` は Box Drive 自身が作るファイルで、Python の `sqlite3` は標準搭載 |

### 3.2 利用できない手段

- Box API / Box CLI（URL・ID・sha1 は API からは取れない）。
- Windows 検索・エクスプローラー検索は Box Drive 配下を返さない（§R6.3）。

### 3.3 内容を取得しない理由（設計上の最重要制約）

- Box の **Fair Use Policy は 1 ユーザー月 1TB**（Box Drive 経由の転送も対象。§R7）。ファイルを開くとファイル全体がダウンロードされる。
- Windows Search・サムネイル・ウイルス対策が読むだけで転送量を消費した事例がある（§R7）。
- よって v1 は **ファイルを開かない**。コード上も `open()` 等を使わない（FR-13）。

### 3.4 Box Drive の特性（設計への影響）

- 初回のフォルダ展開はネットワーク取得で待たされる。1 フォルダ 15,000 ファイル超で Explorer が固まる事例がある（§R6.3、§R7）。
- 名前に使えない文字は下線に置換される。非表示アイテムはローカルに出てこない（§R6.1、§R6.4）。
- ローカルの作成日時は Box 上の作成日時ではなく、**同期した時刻の可能性**がある（§R5.3）。
- 走査ツールが過剰に巡回すると「Unable to open folder」通知が出たり、管理者が `BannedProcessNames` で遮断することがある（§R5.2、§R7）。

## 4. 用語

| 用語 | 意味 |
|---|---|
| Box ルート | Box Drive のマウント先フォルダ（既定 `%USERPROFILE%\Box`） |
| 相対パス | Box ルートからのパス（区切りは `/`） |
| オンラインのみ | ローカルに実体がなく、開くとダウンロードされる状態 |
| `sync.db` | Box Drive が `%LOCALAPPDATA%\Box\Box\data\` に持つ内部 DB。Box のアイテム ID を含む（非公式。§R5.3） |

## 5. 処理フロー

```
 1. 引数・設定の検証（Box ルートの存在、出力先が Box の外であること）
 2. 走査: ディレクトリごとに os.scandir（メタデータのみ）→ inventory.csv.partial に逐次書き出し
 3. [任意] DB 補完: 走査の後に sync.db をコピー → 検証 → 相対パスで box_item と突き合わせて box_id / URL / sha1 を付与
 4. inventory.csv.partial を inventory.csv に改名（ここで初めて完成扱い）
 5. フォルダ集計 CSV の作成
 6. [任意] 差分の作成: 前回の inventory.csv と今回の inventory.csv を比較して changes.csv を出力（--baseline 指定時）
 7. 実行サマリ（run_summary.json）、後始末（state.json の削除）
```

---

## 6. 機能要件

| ID | 要件 |
|---|---|
| FR-01 | **ルートの決定**: `--root` 指定 > 自動検出（`%USERPROFILE%\Box`、なければ `HKLM\SOFTWARE\Box\Box` の `CustomBoxLocation` を**読み取り**）。見つからなければ終了コード 2。 |
| FR-02 | **走査範囲の指定**: `--subpath`（Box ルートからの相対パス、複数可）で一部のフォルダだけを走査できる。未指定ならルート全体。 |
| FR-03 | **走査方式**: `os.scandir` による**反復処理**（再帰呼び出しに頼らない）。1 ディレクトリ内は名前（casefold）順に処理し、**出力順を決定的**にする。単一スレッド。 |
| FR-04 | **取得するのはメタデータのみ**: `DirEntry` の名前・種別・`stat()`（サイズ、更新・作成日時、`st_file_attributes`）。**ファイルの内容を読まない**（FR-13）。 |
| FR-05 | **追跡しない対象**: シンボリックリンクとジャンクション（行は出力し、`warnings` に `LINK` を付け、`取得結果` は `未走査`）。判定はリパースタグの **name surrogate ビット**で行い、Cloud Files のプレースホルダー（これもリパースポイント）は**辿る**。Box ルート自体はジャンクションでも辿る。 |
| FR-06 | **除外**: `--exclude`（Box ルートからの相対パスに対する glob、大文字小文字を区別しない、複数可）。除外したものは行を出さず、サマリに件数だけ記録する。 |
| FR-07 | **診断フラグ（`warnings`）**: `PATH_TOO_LONG`（ローカル絶対パス 260 文字以上）、`NAME_TOO_LONG`（名前 255 文字超）、`NAME_TRAILING_DOT_OR_SPACE`、`NAME_LEADING_SPACE`、`NAME_RESERVED_CHAR`（`< > : " \| ? *`）、`LARGE_DIR`（直下 15,000 件超）、`LINK`。 |
| FR-08 | **オンライン状態の判定（`local_state`）**: `--use-attrs` を付けたときだけ、ファイル属性から判定する。`RECALL_ON_DATA_ACCESS` または `OFFLINE` → `オンラインのみ`、`PINNED` → `オフライン指定`、それ以外と `--use-attrs` なし → `不明`。根拠のない `キャッシュ済み` は出さない。DB からの状態判定は v1 では行わない（D-13）。`attrs_hex` は診断用に常に出力する（§R8.3 のとおり Python では属性が見えない可能性がある）。 |
| FR-09 | **DB 補完**（任意、既定オフ）: §8。失敗しても**パスのみで続行**する。 |
| FR-10 | **フォルダ集計**: `folders_summary.csv` を出力（§7.3）。 |
| FR-11 | **エラー処理**: ディレクトリ・エントリ単位で `OSError` を捕捉して記録し**続行**する。列挙失敗は指数バックオフで再試行（`--retries`、既定 2 回、1 秒・2 秒）。 |
| FR-12 | **中断・再開**: 「未処理ディレクトリのスタック」と「その時点の CSV のバイト数」を組にして `state.json` に保存する（50 ディレクトリごと、および Ctrl+C 時）。`--resume <出力フォルダ>` で、CSV をそのバイト数に切り詰めてから続きを追記する（重複も欠けも起きない）。走査条件は中断前のものを使う。 |
| FR-13 | **内容を読まないことの保証**: Box ルート配下に対する `open()`・読み取り・ハッシュ計算・`os.access` を使わない。テストで静的検査と実行時ガード（§11.1）を行う。 |
| FR-14 | **進捗と遅延の可視化**: 走査中は 30 秒ごとに進捗ログを出す。1 ディレクトリの列挙が `--slow-dir-sec`（既定 30 秒）を超えたら警告ログ（"still scanning ..."）。 |
| FR-15 | **実行サマリ**: `run_summary.json` と標準出力に、件数・合計サイズ・エラー数・大規模フォルダ一覧・DB 補完の状態・所要時間・環境情報を出す。 |
| FR-16 | **環境チェックのみの実行**: `--check-env` で走査せず、OS・Python・Box ルート・Box Drive のバージョンと新旧方式・レジストリ値・`data` フォルダの中身（名前とサイズ）を JSON で出して終了する。`--use-box-db` を併せて付けると、`sync.db` のコピーからテーブル名と `box_item` の列名も出す（行の中身は出さない）。 |
| FR-17 | **差分出力**: `--baseline <前回の inventory.csv>` を指定すると、走査の完了後に前回との差分を `changes.csv`（§7.6）に出力する。指定しなければ差分は作らない。`--baseline latest` は、出力先の親フォルダ（既定 `./output/`）にある、**同じ Box ルート・同じ走査条件で完走した**直近の実行の `inventory.csv` を使う。該当がなければ（初回など）、その旨を表示して差分なしで終わる。差分の有無は終了コードに影響しない。 |
| FR-18 | **判定ルール**: 比較のキーは `relative_path`（Unicode NFC 正規化し、大文字小文字を区別しない。Windows の挙動に合わせる）。<br>・**CREATE**: 今回あり・前回なし（ファイル・フォルダ）<br>・**UPDATE**: 両方にあり、**ファイル**で、**更新日時（秒単位）またはサイズが違う**。フォルダには出さない<br>・**DELETE**: 前回あり・今回なし（FR-19 の範囲内。ファイル・フォルダ）<br>・変更なし: 行を出さない<br>・**名前変更・移動**: 旧パスが DELETE、新パスが CREATE になる（仕様。§13）<br>・種別が変わった（ファイル ⇄ フォルダ）: 前回の種別で DELETE、今回の種別で CREATE<br>・前回の行の更新日時またはサイズが空欄（前回エラー行など）: UPDATE 判定をせず、サマリの「比較不可」に数える |
| FR-19 | **DELETE の判定範囲**: 前回あって今回ないアイテムは、**今回残っている一番近い祖先フォルダを最後まで列挙できている**ときだけ DELETE にする。<br>・今回の `--subpath` / `--exclude` / `--max-depth` の範囲外の前回の行は**比較しない**（「比較対象外」に数える）<br>・祖先が列挙エラー、または未走査（リンクなど）なら**判定保留**（DELETE にしない。件数をサマリに出す）<br>・**走査の起点が空だったときは、その配下を判定保留**にする（Box Drive の未起動・未ログインで全件 DELETE になるのを防ぐ）<br>・列挙できている祖先の下でフォルダごと消えた場合、配下の前回の行は**すべて DELETE**（行ごとに出す）<br>・CREATE も対称に扱う（前回列挙できなかったフォルダの配下は CREATE にせず、判定保留） |
| FR-20 | **前回データの検証**: 前回の CSV に必須列（相対パス・種別・更新日時・サイズ）が無い、または更新日時が `YYYY-MM-DD HH:MM:SS` の形でない（Excel で上書き保存した等）ときは、終了コード 1。同じフォルダの `run_summary.json` があれば、走査範囲・除外・階層の上限・CSV 安全化の設定・UTC オフセットを読み、**今回と前回の走査範囲の共通部分だけ**を比較する。UTC オフセットが違うときは、UTC に換算して比較する。`run_summary.json` が無いときは「同じ範囲・同じ設定」と仮定して警告する。 |
| FR-21 | **単体比較モード**: `--diff <前回の inventory.csv> <今回の inventory.csv>` で、走査せずに 2 つの CSV を比較して `changes.csv` を出力する。Box Drive は不要（この PC でのテストにも使う）。 |

---

## 7. 出力仕様

### 7.1 出力ファイル

出力先は `--out-dir`（既定: `./output/<YYYYMMDD_HHMMSS>/`）。

| ファイル | 内容 |
|---|---|
| `inventory.csv` | 1 行 = 1 アイテム（ファイルとフォルダの両方）。完走するまでは `inventory.csv.partial` という名前 |
| `folders_summary.csv` | 1 行 = 1 フォルダの集計 |
| `changes.csv` | 前回との差分（CREATE / UPDATE / DELETE）。`--baseline` または `--diff` 指定時のみ（§7.6） |
| `run_summary.json` | 実行サマリ |
| `run.log` | 実行ログ（パスを含む） |
| `state.json` | 再開用の状態（正常完了時は削除） |

### 7.2 `inventory.csv` の列

列は**固定**（取得できない値は空欄）。**ヘッダーと区分値は日本語**（Excel でそのまま読めるように）。プログラム内部・本書の他の章では「内部名」（英語）で呼ぶ。

| # | 内部名 | ヘッダー（CSV の 1 行目） | 内容・値 | 取得元 |
|---|---|---|---|---|
| 1 | `item_type` | 種別 | `ファイル` / `フォルダ` | scandir |
| 2 | `relative_path` | 相対パス | Box ルートからの相対パス（`/` 区切り） | scandir |
| 3 | `parent_path` | 親フォルダ | 親フォルダの相対パス（ルート直下は空） | 算出 |
| 4 | `name` | 名前 | 名前 | scandir |
| 5 | `extension` | 拡張子 | 小文字、ドットなし（フォルダは空） | 算出 |
| 6 | `depth` | 階層 | ルート直下 = 1 | 算出 |
| 7 | `size_bytes` | サイズ(バイト) | ファイルサイズ（フォルダは空） | stat |
| 8 | `modified_at` | 更新日時 | `YYYY-MM-DD HH:MM:SS`（実行 PC のローカル時刻） | stat |
| 9 | `created_at_local` | 作成日時(ローカル) | `st_birthtime`、なければ `st_ctime`。**Box 上の作成日時ではない可能性あり** | stat |
| 10 | `box_url` | BoxのURL | DB 補完時のみ | DB |
| 11 | `box_id` | BoxアイテムID | DB 補完時のみ | DB |
| 12 | `sha1` | SHA1 | DB に列がある場合のみ | DB |
| 13 | `local_state` | オンライン状態 | `オンラインのみ` / `オフライン指定` / `不明`（フォルダは空） | FR-08 |
| 14 | `local_state_source` | 状態の判定元 | `ファイル属性` / `なし`（フォルダは空） | FR-08 |
| 15 | `attrs_hex` | ファイル属性(16進) | `st_file_attributes`（例 `0x00400020`）。診断用 | stat |
| 16 | `path_length` | パス長 | ローカル絶対パスの文字数 | 算出 |
| 17 | `warnings` | 警告 | 下の警告コード（`;` 区切り） | 算出 |
| 18 | `db_match` | DB突合結果 | `一致` / `不一致` / `複数一致` / `対象外` | DB |
| 19 | `scan_status` | 取得結果 | `正常` / `エラー` / `未走査`。**フォルダの場合は「配下の列挙を最後まで終えたか」**。`未走査` は、リンクや `--max-depth` のために中を見ていないフォルダ（FR-19 で使う） | scandir |
| 20 | `error_detail` | エラー内容 | エラー番号と短いメッセージ（`取得結果=エラー` のとき） | 例外 |
| 21 | `scanned_at` | 取得日時 | `YYYY-MM-DD HH:MM:SS` | 実行時 |

**警告コード**（`警告` 列の値。識別子は英語のまま、意味は下表）:

| コード | 意味 |
|---|---|
| `PATH_TOO_LONG` | ローカル絶対パスが 260 文字以上 |
| `NAME_TOO_LONG` | 名前が 255 文字超 |
| `NAME_TRAILING_DOT_OR_SPACE` | 名前の末尾がピリオドまたは空白 |
| `NAME_LEADING_SPACE` | 名前の先頭が空白 |
| `NAME_RESERVED_CHAR` | Windows で使えない文字（`< > : " \| ? *`）を含む |
| `LARGE_DIR` | 直下の件数が 15,000 超のフォルダ |
| `LINK` | シンボリックリンクまたはジャンクション（辿らない） |

### 7.3 `folders_summary.csv` の列

| 内部名 | ヘッダー | 内容 |
|---|---|---|
| `relative_path` | 相対パス | フォルダの相対パス（ルートは空） |
| `depth` | 階層 | 深さ |
| `direct_file_count` | 直下ファイル数 | 直下のファイル数 |
| `direct_folder_count` | 直下フォルダ数 | 直下のフォルダ数 |
| `total_file_count` | 配下ファイル数(合計) | 配下すべて（再帰）のファイル数 |
| `total_folder_count` | 配下フォルダ数(合計) | 配下すべて（再帰）のフォルダ数 |
| `direct_size_bytes` | 直下サイズ(バイト) | 直下のファイルの合計サイズ |
| `total_size_bytes` | 配下サイズ(バイト) | 配下すべての合計サイズ |
| `newest_modified_at` | 最新の更新日時 | 配下で最も新しい更新日時 |
| `top_extensions` | 主な拡張子(上位3) | 例 `pdf:120;xlsx:30;docx:12` |
| `large_dir` | 大規模フォルダ | 直下が 15,000 件超なら `はい`、そうでなければ空 |
| `scan_status` | 取得結果 | `正常` / `エラー` / `未走査` |

### 7.4 CSV の書式規則

- 文字コードは **UTF-8（BOM 付き、`utf-8-sig`）**。改行は CRLF。Python の `csv` モジュールで、`newline=''` と `QUOTE_ALL`（全フィールドを `"` で囲む）。
- 日時は `YYYY-MM-DD HH:MM:SS`（実行 PC のローカル時刻。Excel が日付として認識する形式）。タイムゾーンのオフセットは `run_summary.json` に記録する。
- **数式インジェクション対策**（既定オン、`--no-csv-safe` で無効化）: セルの先頭が `=` `+` `-` `@`、全角の `＝` `＋` `－` `＠`、タブ、CR、LF のときは、先頭に `'` を付ける。元から `'` で始まる値にも `'` を付ける（先頭の `'` を 1 つ外せば必ず元に戻る）。
- 出力は 1 行ずつ追記し、ディレクトリ単位でフラッシュする（途中で止まっても失われないように）。

### 7.5 `run_summary.json` の主な内容

実行開始・終了時刻、引数、Box ルート、Box Drive のバージョン（取得できれば）、アーキテクチャの推定（`cfctl.exe` の有無）、DB 補完の状態（`enabled` / `disabled(理由)`）、ファイル数・フォルダ数・合計サイズ、`error` 件数、`LARGE_DIR` のフォルダ一覧、`excluded` 件数、`unmatched` 件数、最も遅かったディレクトリ上位 10 件。差分比較の材料として、**走査範囲（`--subpath` / `--exclude` / `--max-depth`）、CSV 安全化の有無、UTC オフセット、完了状態（終了コード）**も記録する。差分を作った場合は、前回の CSV のパス、CREATE / UPDATE / DELETE の件数、判定保留・比較対象外・比較不可の件数も記録する。

### 7.6 `changes.csv`（差分）

`--baseline` または `--diff` を指定したときに出力する。1 行 = 1 件の変更。**変更のないアイテムは出さない。** 書式は §7.4 と同じ。並び順は `相対パス`（大文字小文字を区別しない）の昇順。

| # | 内部名 | ヘッダー | 内容・値 |
|---|---|---|---|
| 1 | `change_type` | 変更種別 | `CREATE` / `UPDATE` / `DELETE` |
| 2 | `item_type` | 種別 | `ファイル` / `フォルダ`（DELETE は前回の種別） |
| 3 | `relative_path` | 相対パス | Box ルートからの相対パス |
| 4 | `parent_path` | 親フォルダ | 親フォルダの相対パス |
| 5 | `name` | 名前 | 名前 |
| 6 | `extension` | 拡張子 | 小文字、ドットなし（フォルダは空） |
| 7 | `prev_modified_at` | 前回の更新日時 | CREATE は空 |
| 8 | `curr_modified_at` | 今回の更新日時 | DELETE は空 |
| 9 | `prev_size_bytes` | 前回のサイズ(バイト) | CREATE は空 |
| 10 | `curr_size_bytes` | 今回のサイズ(バイト) | DELETE は空 |
| 11 | `reason` | 判定理由 | UPDATE: `更新日時` / `サイズ` / `更新日時+サイズ`。CREATE: `新規`。DELETE: `消滅`。種別が変わったときは `種別変更` を付ける |
| 12 | `box_url` | BoxのURL | DB 補完があれば今回の値（DELETE は前回の値）。なければ空 |
| 13 | `prev_scanned_at` | 前回の取得日時 | CREATE は空 |
| 14 | `curr_scanned_at` | 今回の取得日時 | DELETE は「消滅を確認した時刻」（今回の実行時刻） |

注意:

- **UPDATE の根拠は、Box Drive 上の更新日時とサイズ**。これが Box 側の更新と連動し、オンライン／キャッシュ状態の切り替えで変わらないことは**実機で未確認**（§14 Q10、AT-10 / AT-11）。
- 前回の取得範囲と今回の範囲が違うときは、共通部分だけを比べる（FR-19、FR-20）。範囲外の分は変更として出ない。

---

## 8. DB 補完仕様（オプション）

### 8.1 位置づけ

- **目的**: API なしで Box の **URL・ID・sha1** を得る。公式の手段はなく、技術ブログに実例がある（§R5.3）。
- **非公式の内部仕様**で、旧アーキテクチャ（CBFS 版）の情報。**新アーキテクチャで同じ DB があるかは未確認**。
- **既定はオフ**。`--use-box-db` を付けたときだけ動作する。社内ポリシーの確認が前提（§14 Q3）。
- **DB が無い・読めない・形が違う場合は、自動で無効化して警告を出し、パスのみで続行する**。

### 8.2 安全規則

- **元の DB は SQLite で開かない**。`sync.db` と、あれば `sync.db-wal`・`sync.db-journal` を**一時フォルダへコピー**し、**コピーだけを開く**（`sync.db-shm` は SQLite が作り直すのでコピーしない）。コピーは自分のものなので読み書きで開く（WAL の回復と索引の作成に必要）。
- 書き込み中のコピーは壊れうる。**コピーの前後で元ファイルのサイズと更新時刻を比べ、コピー後に `PRAGMA quick_check` を通す**。失敗（ロックを含む）したら 1 秒間隔で 3 回試し、だめなら DB 補完を無効化して続行する。
- `metrics.db`（アカウント情報）には**触れない**。`streemsfs.db` も v1 では扱わない。
- 終了時（異常終了時も）、一時コピーを削除する。
- 名前は SQL に直接埋め込まず、**必ずパラメータ（`?`）で渡す**。

### 8.3 手順

1. `--box-data-dir`（既定 `%LOCALAPPDATA%\Box\Box\data`）に `sync.db` があるか確認。
2. **走査の完了後に**、§8.2 の手順で `sync.db` を一時フォルダへコピーする。
3. `sqlite_master` に `box_item` があり、`PRAGMA table_info(box_item)` に `box_id`・`parent_item_id`・`name` があることを確認。無ければ無効化。サイズ・sha1 に当たる列があれば検出して使う（列名は未確認。§14 Q7）。
4. **ルート ID の決定**: まず Box のルートフォルダ ID `0` を仮定し、Box ルート直下の既知フォルダ名が `parent_item_id = '0'` にあるかを確認。合わなければ「親が表に存在しない行」をルート候補とし、一意に決まらなければ無効化。
5. **突合**: 相対パスを階層に分割し、ルートから `parent_item_id` を辿って各階層の名前を探す。名前は **Unicode NFC に正規化して casefold** で比較。
6. **URL の組み立て**: `<base>/file/<box_id>`、フォルダは `/folder/<box_id>`、`.boxnote` は `/notes/<box_id>`。`<base>` の既定は `https://app.box.com`（`--box-base-url` で `https://<テナント>.app.box.com` に変更可）。
7. 突合結果を `db_match` に記録（内部値は `matched` / `unmatched` / `ambiguous` / `n/a`。CSV では順に `一致` / `不一致` / `複数一致` / `対象外`）。見つからなければ `unmatched`（下線置換や、Box Drive がまだ取得していないフォルダが原因の可能性）、同名が複数なら `ambiguous`。

### 8.4 注意点

- DB に載るのは、Box Drive が**既に取得したアイテムのみ**と考えられる（§R5.3）。そのため、走査でフォルダを展開し終えてからコピーする。
- メモリ使用量: 数万件以上を想定するため、DB を一括でメモリに展開しない。**コピーした DB** に `parent_item_id` の索引を作成し（コピー側なので Box Drive には影響しない）、**ディレクトリ単位で問い合わせる**。
- Box Drive のアップデートで DB の構造が変わる可能性がある。スキーマ検証で検知して無効化する。

---

## 9. コマンドライン仕様

起動は、リポジトリのルートで `python src/box_inventory [引数]`（インストール不要）。

| 引数 | 既定 | 内容 |
|---|---|---|
| `--root PATH` | 自動検出 | Box ルート |
| `--subpath REL` | なし | 走査するサブフォルダ（相対パス、複数可） |
| `--out-dir DIR` | `./output/<日時>/` | 出力先 |
| `--exclude GLOB` | なし | 除外パターン（複数可） |
| `--max-depth N` | 無制限 | 深さの上限 |
| `--delay-ms N` | 0 | ディレクトリ間の待機（Box Drive への負荷を抑える） |
| `--retries N` | 2 | 列挙失敗時の再試行回数 |
| `--slow-dir-sec N` | 30 | 遅いディレクトリの警告しきい値 |
| `--use-box-db` | オフ | DB 補完を有効化（§8） |
| `--box-data-dir DIR` | `%LOCALAPPDATA%\Box\Box\data` | DB の場所 |
| `--box-base-url URL` | `https://app.box.com` | URL の基準 |
| `--use-attrs` | オフ | ファイル属性によるオンライン状態判定（検証後に使用） |
| `--no-csv-safe` | （オン） | 数式インジェクション対策を無効化 |
| `--resume DIR` | なし | 中断した実行を再開 |
| `--baseline PATH` | なし | 前回の `inventory.csv`（または `latest`）。指定すると走査後に `changes.csv` を出力（FR-17） |
| `--diff PREV CURR` | — | 走査せずに、2 つの `inventory.csv` を比較して `changes.csv` を出力（FR-21） |
| `--check-env` | — | 環境チェックのみ実行して終了 |
| `--log-level` | `INFO` | ログレベル |

**終了コード**: `0` 正常 / `1` 引数・設定エラー / `2` Box ルートが見つからない / `3` 完走したがエラー行あり / `4` 中断（再開可能）/ `5` 予期しない例外。

---

## 10. 非機能要件

| 区分 | 要件 |
|---|---|
| **読み取り専用** | Box ルート配下に**一切書き込まない**。レジストリは読み取りのみ。DB は**コピーを**読み取り専用で開く。Box Drive の設定・キャッシュ・ログに触れない。プロセスを停止しない。 |
| **ダウンロード回避** | FR-04・FR-13。実行中にダウンロードが発生しないことを受入テストで確認する（§11.2）。 |
| **負荷** | 単一スレッド。`--delay-ms` で調整。ディレクトリの遅延を可視化（FR-14）。 |
| **規模** | **数万ファイル以上**を想定（§14 Q2）。行は逐次書き出しで、全件をメモリに保持しない（保持するのはフォルダ集計用のカウンタと再開用のキューのみ）。DB 補完はディレクトリ単位の問い合わせ（§8.4）。 |
| **再現性** | 出力順は決定的（名前順）。同じ状態なら同じ CSV になる（`scanned_at` を除く）。 |
| **依存** | **Python 標準ライブラリのみ**。**Python 3.8 以降で動作**（推奨 3.12）。3.12 未満では、`DirEntry.is_junction()` の代わりに `st_file_attributes` と `st_reparse_tag` で判定し、作成日時は `st_ctime`（Windows では作成日時）を使う。3.9 以降限定の構文・関数（`removeprefix`、`dict \| dict`、実行時に評価される `list[str]` 型ヒント等）は使わない。 |
| **セキュリティ・プライバシー** | CSV とログには**パスと Box の URL が含まれる**ので機密として扱う。外部へ送信しない。テレメトリなし。DB のアカウント情報を読まない。 |
| **保守性** | Box 固有の仮定（パス、DB のテーブル・列、URL 形式）は、1 か所の設定・定数にまとめる。 |

---

## 11. テストと受入基準

優先順位、テストの層、実行方法、完了の基準は [test-plan.md](test-plan.md) に書く。本章はテスト項目の一覧。

### 11.1 開発 PC でのテスト（Box Drive なしで可能）

| ID | 内容 |
|---|---|
| T-01 | **合成ツリー**を生成して走査（日本語名、深い階層、空フォルダ、大量ファイル）。件数・サイズ・順序・集計が期待どおりか。 |
| T-02 | **モック `sync.db`**（`box_item` のみ。WAL ファイル付き）を生成し、突合・URL 組み立て・`unmatched` / `ambiguous` を検証。スキーマ不一致時に自動で無効化されること。 |
| T-03 | **ロック模擬**: 別接続で DB を掴んだ状態でも、コピー経由で読めること。コピー失敗時のフォールバック。 |
| T-04 | **読み取り専用の保証**: 監査フック（`sys.addaudithook`）を仕掛けて CLI を実行し、Box ルート配下への `open` と書き込み系の操作が 1 回もないこと。フックが実際に読み取りを捕まえることも、対照テストで確かめる。 |
| T-05 | CSV: 日本語・カンマ・引用符、数式インジェクション（`=cmd` 等）、`utf-8-sig`、Excel で開いて文字化けしないこと。 |
| T-06 | **中断・再開**: 途中で強制終了 → `--resume` → 重複なしで最終件数が一致。 |
| T-07 | 性能・メモリ: 10 万ファイル規模の合成ツリーで、所要時間とメモリ使用量。 |
| T-08 | **差分の判定**: 合成ツリーを 2 時点作り（`os.utime` で更新日時を変更）、CREATE / UPDATE（更新日時のみ・サイズのみ・両方）/ DELETE / 変更なし / 名前変更（DELETE + CREATE）/ 種別変更 / フォルダごと消滅（配下がすべて DELETE）/ フォルダの更新日時だけの変化（出ない）が期待どおりか。`--baseline` 経由と `--diff` 経由の結果が同じこと。 |
| T-09 | **差分の範囲**: 前回と `--subpath` を変えた場合に、範囲外が DELETE / CREATE にならないこと。`--exclude`・`--max-depth` も同様。列挙エラー（権限拒否を模擬）のフォルダ配下が「判定保留」になること。前回がエラー行のとき「比較不可」になること。 |
| T-10 | **前回データの検証**: 必須列の欠落（終了コード 1）、`run_summary.json` なし（警告）、UTC オフセット違い、CSV 安全化の設定違い、前回が中断（警告）。日本語名・`=` で始まる名前・BOM 付きの読み込み。 |
| T-11 | **差分の性能・メモリ**: 前回・今回とも 20 万行規模で、比較の所要時間とメモリ使用量。上限を超えるなら、出力フォルダ内の一時 SQLite（標準ライブラリ）に切り替える。 |

### 11.2 実行 PC での受入テスト

| ID | 内容 | 合格基準 |
|---|---|---|
| AT-01 | `--check-env` を実行（または付録 A のコマンド） | アーキテクチャ（旧/新）・DB の有無・バージョンが分かる |
| AT-02 | **ダウンロードが発生しないこと**: オンラインのみのファイル約 100 件のフォルダを `--subpath` で走査 | 実行前後で、Box Drive の転送メニュー・`cache` フォルダの容量（旧アーキ）・マウント先の使用量（新アーキ）に変化なし。アイコンが「オンラインのみ」のまま。ログ `Box_Streem_*.log` にスクリプトのプロセスによる `onOpenFile` がない |
| AT-03 | 件数の照合 | `Get-ChildItem -Recurse` の件数と CSV の件数が一致 |
| AT-04 | URL の抜き取り（DB 補完を使う場合） | 5 件以上をブラウザで開き、同じファイルである |
| AT-05 | 状態判定（`local_state`） | 「オンラインのみ」と「オフライン指定」のファイルを正しく区別できる（できなければ `unknown` のまま運用） |
| AT-06 | 大規模フォルダ | 15,000 件超のフォルダで `LARGE_DIR` が出て、完走する |
| AT-07 | 特殊な名前 | 長いパス・禁止文字・末尾ピリオドを含む項目で、エラーを記録して続行する |
| AT-08 | 全体走査（本番範囲） | 完走し、`error` 件数が許容範囲。所要時間を記録 |
| AT-09 | 転送量（任意） | 管理者が「Bandwidth Usage by User」で、実行前後の差が実質ゼロであることを確認 |
| AT-10 | **更新日時の安定性**（差分の前提）: 小さなテスト用フォルダで走査を 2 回続けて実行し、`--baseline` で比較する。さらに、**小さなテストファイル 1 つだけ**を開いてキャッシュ済みにし（その後オンラインのみに戻せるなら戻し）、もう一度走査する | どの比較でも変更が 0 件（更新日時とサイズが、キャッシュ状態の切り替えで変わらない） |
| AT-11 | **変更の検出**: Box の Web 画面で、テストファイルの更新・新規作成・削除・名前変更を行い、Box Drive の同期完了（アイコン）を待ってから走査して `--baseline` で比較する | UPDATE・CREATE・DELETE が検出され、名前変更は DELETE + CREATE になる。判定理由が正しい |

---

## 12. フォルダ構成

```
20261217_BoxUtil/
├── README.md        使い方
├── Kanban.md        タスク状況の管理
├── docs/            仕様書、設計書、テスト方針、調査レポート
├── src/
│   └── box_inventory/   本体のコード
├── tests/           unittest
└── output/          実行結果（パスや URL を含むため Git 管理外）
```

各モジュールの役割、依存の向き、この形を選んだ理由は [design.md](design.md) に書く。

置き場所のルール:

- ルート直下には、入口になるファイル（`README.md`、`Kanban.md`、設定ファイル）だけを置く。
- 文書は `docs/`、本体のコードは `src/box_inventory/`、テストは `tests/` に置く。
- `output/` と `box_env_check.txt` はコミットしない（`.gitignore` に入れる）。

---

## 13. 将来拡張

- **ファイル内容の抜粋**（先頭 n 文字）: **既定オフのオプション**として、対象拡張子の限定・1 ファイルのサイズ上限・**合計バイト数の上限**・同一ファイルの再読み禁止を付けて追加する（Fair Use の消費を管理するため。§R11.4、§R11.5）。
- **名前変更・移動の検出**: DB 補完の `box_id` が前回と一致するアイテムは、DELETE + CREATE ではなく RENAME / MOVE として出す。
- **UPDATE 判定の強化**: DB 補完で SHA1 が取れる場合は、SHA1 の違いも見る（更新日時が当てにならない場合の代替にもなる）。
- Box API / CLI が使えるようになった場合の API 版（ID・sha1・所有者・テキスト表現／Box AI による概要）。
- macOS 対応。
- 英語ヘッダーへの切り替え（`--header-lang en`）。Excel 向けの書式整形（テーブル化、列幅）。

---

## 14. 確認事項と決定事項

### 14.1 確認が必要な事項

| ID | 内容 | 影響 |
|---|---|---|
| Q1 | **解決**: 実行 PC で Python を使える（導入できる）。exe 化は行わない。バージョンが 3.8 以上であることは付録 A で確認 | 配布形態 |
| Q2 | **一部解決**: 範囲は**特定のフォルダ**、規模は**数万ファイル以上**の可能性。**未確認**: 対象フォルダの一覧（`--subpath` に渡す値）、ファイル数・フォルダ数のおおよその上限、直下が 15,000 件超のフォルダの有無 | 所要時間、`--subpath` の運用 |
| Q3 | **方針は決定**: オプションとして実装（既定オフ）。**未確認**: 実行 PC で実際に使ってよいか（社内ポリシー、セキュリティ製品との兼ね合い）。使う段階で確認する | URL 列の有無 |
| Q4 | **解決**: ヘッダーと区分値は日本語。Excel で開く前提 | 出力仕様 |
| Q5 | 実行 PC の **OS は Windows か** | スコープ |
| Q6 | 実行 PC の **Box Drive のバージョンと新旧アーキテクチャ**（付録 A で確認） | 状態判定、DB の有無 |
| Q7 | **`sync.db` の実際の構造**（`box_item` の全列、サイズ・sha1 の列名、`streemsfs.db` との対応）。v1 では `box_id`・`parent_item_id`・`name` だけを前提にする | DB 補完の範囲 |
| Q8 | `os.scandir` / `stat` が**ダウンロードを起こさないこと**（AT-02） | 設計全体の前提 |
| Q9 | Python から**ファイル属性でオンライン状態が見えるか**（AT-05）。見えなければ DB 頼み、またはなし | `local_state` |
| Q10 | **Box Drive 上の更新日時が、Box 側の更新と連動し、オンライン／キャッシュ状態の切り替えで変わらないか**（AT-10 / AT-11）。変わるなら UPDATE が誤検出になるため、判定をサイズ中心に変える、または SHA1（DB 補完）に頼る | 差分の信頼性 |
| Q11 | **差分の運用**: 前回の `inventory.csv` をどこに保管するか、どのくらいの頻度で実行するか（`--baseline latest` の挙動に影響） | 差分の運用 |

### 14.2 決定事項（現時点）

| ID | 決定 |
|---|---|
| D-1 | v1 は **Windows のみ**。Python 標準ライブラリのみ。 |
| D-2 | **ファイルの内容は取得しない**（v1）。メタデータとフォルダ集計のみ。 |
| D-3 | 出力は `inventory.csv` + `folders_summary.csv` + `run_summary.json`。UTF-8（BOM 付き）。 |
| D-4 | DB 補完は**オプション（既定オフ）**。使えない場合はパスのみで続行する。 |
| D-5 | 単一スレッド。`--delay-ms` で負荷を調整。 |
| D-6 | 実行 PC では `.py` を実行する（Python 3.8 以降、標準ライブラリのみ）。exe 化はしない。 |
| D-7 | CSV のヘッダーと区分値は日本語。Excel を前提に、日時は `YYYY-MM-DD HH:MM:SS`（ローカル時刻）。内部名は英語。 |
| D-8 | 走査は特定フォルダ（`--subpath`）を主な使い方とし、数万ファイル以上の規模を想定する。まず小さなフォルダでダウンロードが起きないこと（AT-02）を確認してから広げる。 |
| D-9 | 差分は **`changes.csv` だけ**に出力する（`inventory.csv` の列は変えない）。 |
| D-10 | **UPDATE は、ファイルの更新日時（秒単位）またはサイズが違うとき**。判定理由を列に出す。 |
| D-11 | フォルダは **CREATE と DELETE のみ**（UPDATE は出さない）。名前変更・移動は **DELETE + CREATE** として扱う。 |
| D-12 | リポジトリは `docs/`・`src/`・`tests/` に分ける（§12）。`output/` は Git 管理外。 |
| D-13 | **v1 では DB からのオンライン状態判定をしない**（2026-12-17 決定）。状態の情報は `streemsfs.db` にあり、非公式な依存を増やさないため。 |

### 14.3 主なリスク

| ID | リスク | 対策 |
|---|---|---|
| R-1 | 走査がダウンロードを起こす | AT-02 で最初に確認。`--subpath` で小さく始める |
| R-2 | 新アーキテクチャで DB が無い・形が違う | スキーマ検証で自動無効化。URL 列は空欄 |
| R-3 | Box Drive のアップデートで DB の構造が変わる | 同上。サマリに状態を記録 |
| R-4 | 巨大フォルダで Explorer・Box Drive が固まる | `LARGE_DIR` の警告、`--delay-ms`、`--exclude` |
| R-5 | 管理者設定や EDR による遮断 | 事前に IT 部門へ周知。`BannedProcessNames`（§R5.2）に注意 |
| R-6 | 実行 PC の Python が古い（3.8 未満）、または導入が制限される | 付録 A で確認。必要なら exe 化に切り替える |
| R-7 | 他のツール（検索インデクサ等）が同じツリーを読んで転送量を消費する | 除外設定の確認（§R7） |
| R-8 | Excel で開くと、Box のアイテム ID（11 桁以上の数字）が指数表記になったり、SHA1 が数値と誤認されたりする | URL 列があれば ID は補助情報。ID・SHA1 の列は、Excel の「テキストファイルから」取り込みで文字列列として読む手順を README に書く |
| R-9 | Box Drive 上の更新日時が Box 側と連動しない、または状態の切り替えで変わると、UPDATE の誤検出・検出漏れが起きる | AT-10 / AT-11 を最初に確認。判定理由（更新日時／サイズ）を出して原因を追えるようにする。将来は SHA1 比較（§13） |
| R-10 | 前回と今回で走査範囲や設定が違うと、CREATE / DELETE の誤検出が起きる | FR-19・FR-20 で共通範囲だけを比較。`run_summary.json` を前回の CSV と一緒に保管する |

---

## 付録 A: 実行 PC の環境確認コマンド（読み取り専用）

**通常は `python src/box_inventory --check-env` を使う**（FR-16）。以下は、Python を入れる前に状況を知りたい場合の代替。

Box Drive を使っているユーザーで、PowerShell から実行する。**ファイルの中身は開かない**（名前・サイズ・更新日時・存在確認のみ）。結果（`box_env_check.txt`）を持ち帰って確認する。

```powershell
$ErrorActionPreference = 'SilentlyContinue'
$out = @()
$out += "OS: " + [Environment]::OSVersion.VersionString
$out += "Box.exe version: " + (Get-Item 'C:\Program Files\Box\Box\Box.exe').VersionInfo.FileVersion
$out += "cfctl.exe (new architecture marker): " + (Test-Path 'C:\Program Files\Box\Box\FS\cf\cfctl.exe')
$out += "streem.exe under FS\cf: " + (Test-Path 'C:\Program Files\Box\Box\FS\cf\streem.exe')
$out += "FS dir: " + ((Get-ChildItem 'C:\Program Files\Box\Box\FS' -Name) -join ', ')
$out += "Box process running: " + [bool](Get-Process -Name Box -ErrorAction SilentlyContinue)
$out += "Box folder exists: " + (Test-Path "$env:USERPROFILE\Box")
$out += "Box folder attributes: " + (Get-Item "$env:USERPROFILE\Box" -Force).Attributes
$out += "EnableCloudFiles (HKLM): " + (Get-ItemProperty 'HKLM:\SOFTWARE\Box\Box').EnableCloudFiles
$out += "CustomBoxLocation (HKLM): " + (Get-ItemProperty 'HKLM:\SOFTWARE\Box\Box').CustomBoxLocation
$out += "BannedProcessNames (HKLM): " + ((Get-ItemProperty 'HKLM:\SOFTWARE\Box\Box').BannedProcessNames -join ', ')
$out += "data dir:"
$out += (Get-ChildItem "$env:LOCALAPPDATA\Box\Box\data" -Force | Select-Object Name, Length, LastWriteTime | Format-Table -AutoSize | Out-String)
$out += "cache dir exists: " + (Test-Path "$env:LOCALAPPDATA\Box\Box\cache")
$out += "python: " + ((Get-Command python -ErrorAction SilentlyContinue).Source)
$out += "py launcher: " + ((Get-Command py -ErrorAction SilentlyContinue).Source)
$out += "python version: " + ((& python --version 2>&1) -join ' ')
$out | Out-File -Encoding utf8 .\box_env_check.txt
$out
```

読み取り方の目安:

- `cfctl.exe` が **True** → 新アーキテクチャ（推定）。**False** → 旧アーキテクチャ（推定）。
- `data dir` に `sync.db` があれば DB 補完の候補。**無ければ URL は取れない**（新アーキテクチャでは別の形式の可能性）。
- `EnableCloudFiles` が `0` ならオプトアウト、`1` ならオプトイン（未設定なら Box の既定の展開に従う）。
- `Box folder attributes` に `ReparsePoint` が含まれるか（ジャンクションかどうか。WSL2 から使うと問題になる事例がある。§R5.4）。

## 付録 B: DB 補完で使うクエリの形（参考）

名前は**必ずパラメータで渡す**（名前に `'` が含まれても壊れない）。

```sql
-- スキーマ確認
SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'box_item';
PRAGMA table_info(box_item);

-- 子アイテムの取得（コピーした DB に対して）
SELECT box_id, parent_item_id, name
FROM box_item
WHERE parent_item_id = ?;
```

参考: Qiita の実装例（旧アーキテクチャ）は、ファイル名から親方向へ `box_item` を自己結合（`t0.parent_item_id = t1.box_id` …）して `box_id` を引いている。本書では、ルートから名前で辿る方式にしている（走査の順序と相性が良く、同名ファイルの取り違えが起きにくい）。

## 付録 C: 調査レポートとの対応

| 本書の論点 | 調査レポートの章 |
|---|---|
| Box Drive の仕組み、新旧アーキテクチャ | §R3 |
| オンラインのみ・キャッシュ・オフライン | §R4 |
| パス・ログ・DB・レジストリ | §R5 |
| 名前・パス・ファイル種別・件数の制限 | §R6 |
| 性能問題、Fair Use、インデクサの影響 | §R7 |
| ダウンロードの発生条件、属性の検出 | §R8 |
| Box API / CLI（参考） | §R10 |
| 設計上の論点、CSV 項目の実現可否 | §R11 |
| 実機検証リスト | §R12 |
