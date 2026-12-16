# 設計

「何を作るか」は [仕様書](box-drive-inventory-spec.md)、「どう確かめるか」は [テスト方針](test-plan.md) に書く。本書は「どう作るか」と、その理由を書く。

## 1. 守ること（優先順）

判断に迷ったら、上にあるものを優先する。

1. **Box に何もしない。** Box フォルダ配下には書き込まず、ファイルの中身も開かない（開くとダウンロードされる）。
2. **間違った DELETE を出さない。** 1 回見えなかっただけでは、消えたことにしない。
3. **途中の結果を、完成した結果に見せない。** 完走するまで `inventory.csv` という名前を付けない。
4. **付加機能の失敗で、一覧を失わない。** DB 補完や属性判定が失敗しても、パスの一覧は出す。
5. **実行 PC に Python 以外を要求しない。** 標準ライブラリのみ、`pip install` なしで動く。

## 2. ディレクトリ構成

```
20261217_BoxUtil/
├── README.md                 使い方
├── Kanban.md                 タスク状況
├── .gitignore
├── docs/
│   ├── box-drive-inventory-spec.md   何を作るか
│   ├── design.md                     どう作るか（本書）
│   ├── test-plan.md                  どう確かめるか
│   └── box-drive-research.md         背景の調査
├── src/
│   └── box_inventory/
│       ├── __init__.py       バージョン
│       ├── __main__.py       入口。`python src/box_inventory` で起動する
│       ├── cli.py            引数、処理の順序、終了コード
│       ├── config.py         既定値と、Box 固有の仮定（パス、DB のテーブル名、URL 形式）
│       ├── schema.py         CSV の列定義（内部名、日本語ヘッダー、区分値）
│       ├── csvio.py          CSV の読み書きとエスケープ
│       ├── winfs.py          Windows 固有の処理（長いパス、リパースポイント、属性）
│       ├── scanner.py        走査、チェックポイント、再開
│       ├── settle.py         読み直し（回ごとの作業ファイルと、回どうしの比較）
│       ├── boxdb.py          sync.db からの URL・ID・SHA1 の補完
│       ├── summary.py        フォルダ集計
│       ├── differ.py         前回との差分
│       └── env_check.py      環境確認（--check-env）
└── tests/                    unittest。モジュールごとに test_*.py
```

### なぜこの形か

| 選んだこと | 理由 | 採らなかった案 |
|---|---|---|
| src layout | 開発中のコードを意図せず import する事故を防げる（PyPA）。文書・テストとコードの境界も明確 | flat layout（ルート直下にパッケージ）。起動は楽だが、ルートが散らかる |
| `python src/box_inventory` で起動 | PyPA が案内している、インストールなしで src layout の CLI を動かす方法。`__main__.py` に数行足すだけ | ルートに `run.py` を置く（ファイルが 1 つ増える）、`pip install -e .`（実行 PC に手順が増える） |
| 環境確認は `--check-env` | 実行 PC には Python があるので、同じツールで済む | `scripts/check_env.ps1` を別に持つ（二重管理になり、実行ポリシーで止まることもある） |
| `pyproject.toml` を置かない | 依存がなく、パッケージとして配布もしない。必要になった時点で足せる | 最初から置く |
| テストは `unittest` | 標準ライブラリなので、実行 PC でもそのまま回せる | pytest（書きやすいが、依存が増える） |

## 3. モジュールの依存の向き

```
                      cli
                       │  処理の順序を決めるのはここだけ
    ┌────────┬────────┬┴───────┬────────┬──────────┐
    ▼        ▼        ▼        ▼        ▼          ▼
 scanner   settle   boxdb   summary   differ   env_check
    └────────┴────────┼────────┴────────┴──────────┘
                      ▼
          config / schema / csvio / winfs           ← 土台
```

中段のモジュールの間の受け渡しは CSV で行う（`differ` が、パスの扱いを揃えるために `scanner` の関数を使うのが唯一の例外）。これにより、差分だけ（`--diff`）の実行や、モジュール単体のテストができる。

## 4. 処理の流れ

```
1. 引数を検証する（Box ルートの存在、出力先が Box の外であること）
2. 走査する                         → inventory.pass1.partial（＋ state.json に再開位置）
3. 待って、読み直す                 → inventory.pass2.partial …（2 回続けて同じ中身になるまで）
4. [--use-box-db] sync.db を補完する → 採用した回の CSV に列を埋める
5. 完成させる                       → inventory.csv
6. フォルダ集計                     → folders_summary.csv
7. [--baseline] 前回と比べる         → changes.csv、missing.csv
8. サマリを書き、state.json を消す   → run_summary.json
```

DB 補完を走査の**後**に置くのは、Box Drive がフォルダの中身を取得するのは、そのフォルダに初めてアクセスした時だから。走査前にコピーした `sync.db` には、今回初めて開いたフォルダの中身が入っていない。

## 5. 間違えやすい点と、採った方法

### 5.1 辿るフォルダと、辿らないフォルダ

Windows では、ジャンクションも Cloud Files のプレースホルダーも「リパースポイント」である。

| 種類 | リパースタグの例 | name surrogate ビット（`0x20000000`） | 扱い |
|---|---|---|---|
| ジャンクション | `0xA0000003` | 立っている | 辿らない（別の場所を指す） |
| シンボリックリンク | `0xA000000C` | 立っている | 辿らない |
| Cloud Files のフォルダ | `0x9000001A` など | 立っていない | **辿る**（そのフォルダ自身） |

「リパースポイントなら辿らない」と書くと、新方式の Box Drive で何も出なくなる恐れがある。name surrogate ビットだけで判断する。

Box ルート自体は、ジャンクションでも辿る（旧方式の Box フォルダはボリュームのマウントポイントのことがある）。

### 5.2 メタデータの取り方

常に `DirEntry.stat(follow_symlinks=False)` を使う。Windows では、これはディレクトリ列挙で得た情報をそのまま返す。`follow_symlinks=True` は、リパースポイントに対してファイルを開きに行くシステムコールになるので使わない。

### 5.3 長いパスと、末尾がピリオドの名前

Python が 260 文字超のパスを扱うには、管理者によるレジストリ設定が要る。また通常のパスでは、Win32 が `報告.` を `報告` に正規化してしまう。ファイルシステムに渡すパスには常に `\\?\` を付けて、両方を避ける。CSV に書くパスやパス長には付けない。

### 5.4 中断と再開

チェックポイントとして、「何回目の走査か」「未処理フォルダのスタック」「その時点の CSV のバイト数」を組で保存する。再開時は、その回の CSV をそのバイト数に切り詰めてから続ける。どこで落ちても、行の重複も欠けも起きず、重複排除の処理も要らない。

次の回へ進むときは、**進んだことを `state.json` に書いてから、要らなくなった回のファイルを消す**。逆の順にすると、間で落ちたときに、比べる相手のない状態で再開することになる。

### 5.5 `sync.db` のコピー

- コピーするのは `sync.db` と、あれば `-wal`・`-journal`。`-shm` は SQLite が作り直すのでコピーしない。
- コピーの前後で元ファイルのサイズと更新時刻を比べ、コピー後に `PRAGMA quick_check` を通す。どちらかに失敗したら再試行し、それでもだめなら DB 補完を諦める（一覧は出す）。
- コピーは自分のものなので読み書きで開く（WAL の回復と索引の作成に必要）。元のファイルは SQLite では開かない。

### 5.6 CSV のエスケープ

- 全フィールドを `"` で囲む（`QUOTE_ALL`）。
- 先頭が `= + - @`、全角の `＝ ＋ － ＠`、タブ、CR、LF の値には `'` を前置する（OWASP。全角は日本語環境向け）。
- 元から `'` で始まる値にも `'` を前置する。こうすると「先頭の `'` を 1 つ外す」だけで必ず元の値に戻り、差分の比較で取り違えない。

### 5.7 読み込み途中のフォルダ

Box Drive は、フォルダの中身を取得している間も列挙に答える。`os.scandir` は**成功して**、0 件や一部だけを返す。エラーにならないので、1 回の結果からは、空のフォルダと区別できない。区別できるのは時間だけである。守りは 2 段にした。

| 読み込みが終わるまで | 守り | 結果 |
|---|---|---|
| その実行の間に終わる | 走査を繰り返し、2 回続けて同じ中身になった回を採用する | その回の一覧が、もう正しい |
| その実行より長い | 見えなかったものを `missing.csv` で次の実行へ渡し、DELETE は次の実行で決める | 誤った DELETE が出ない。解けた後に誤った CREATE も出ない |
| 2 回の実行にまたがる | なし | 誤った DELETE が出る（README に記載） |

- **読み直しは、フォルダ単位ではなく走査全体を繰り返す。** フォルダごとに待つと、待ち時間がフォルダ数倍になる。また、親の読み込みが終わって初めて現れるサブフォルダも、全体を繰り返せば自然に拾える。
- **比べるのは、何が見えたかだけ**（種別・パス・取得結果）。サイズや更新日時まで比べると、誰かが編集しているだけで終わらなくなる。
- **落ち着かなかった実行は、中断と同じ扱いにする。** `inventory.csv` という名前を付けないので、次の実行の比較元にも自然にならない。

### 5.8 DELETE を出してよい条件

前回あって今回ないアイテムは、次のすべてを満たすときに DELETE にする。

1. 今回、残っている一番近い祖先フォルダを列挙できている
2. 前回の実行でも、**同じ祖先フォルダ**の中に無かった（`missing.csv` に `削除候補` として残っている）
3. 走査の起点が空ではない（Box Drive が未起動・未ログインのときに、全件 DELETE になるのを防ぐ）

「同じ祖先フォルダ」まで見るのは、「前回はフォルダごと見えず、今回はフォルダは見えたが中身が途中」のときに、2 回目と数えないため。

CREATE の判定では、`missing.csv` のものも「前回ある」に含める。含めないと、ラグが解けた回に、見えるようになったファイルがすべて CREATE になる。

## 6. 参考資料（2026-12-17 に確認）

| 資料 | 設計に使った点 |
|---|---|
| [PyPA: src layout vs flat layout](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/) | ディレクトリ構成、`python src/<package>` で起動する方法 |
| [Python: os.scandir / os.DirEntry](https://docs.python.org/3/library/os.html#os.scandir) | Windows でのシステムコールの発生条件、`st_reparse_tag`（3.8〜）、`st_birthtime`（Windows は 3.12〜） |
| [Python: Using Python on Windows](https://docs.python.org/3/using/windows.html) | MAX_PATH 制限の解除には管理者の設定が必要 |
| [Microsoft: Reparse Point Tags](https://learn.microsoft.com/en-us/windows/win32/fileio/reparse-point-tags) | name surrogate ビットの意味 |
| [SQLite: Write-Ahead Logging](https://sqlite.org/wal.html) / [WAL-mode File Format](https://sqlite.org/walformat.html) | `-wal` は一緒にコピーが必要、`-shm` は内容を持たない |
| [SQLite: How To Corrupt An SQLite Database File](https://sqlite.org/howtocorrupt.html) | 書き込み中のファイルコピーは壊れうる |
| [OWASP: CSV Injection](https://owasp.org/www-community/attacks/CSV_Injection) | 危険な先頭文字（日本語環境の全角を含む）、引用符で囲む対策 |

Box Drive 自体の挙動に関する根拠は [調査レポート](box-drive-research.md) にまとめている。
