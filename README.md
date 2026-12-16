# BoxUtil: Box Drive インベントリ出力ツール

Box Drive のフォルダ構成を CSV に書き出します。前回との差分（CREATE / UPDATE / DELETE）も出せます。

- **ファイルの中身は開きません。** 読むのは、名前・サイズ・更新日時などのメタデータだけです。
- **Box フォルダには何も書き込みません。** 結果は Box の外に出力します。
- Box API、`pip install`、DB ソフトは要りません。

> [!IMPORTANT]
> Box Drive のある PC での動作は、まだ確認していません。初めて使うときは、[初回の手順](#初めて使うときの手順) に沿って小さいフォルダから試してください。

## 必要なもの

- Windows
- Python 3.8 以降（3.12 以降を推奨）
- Box Drive（起動し、ログインしていること）

## 使い方

このリポジトリのフォルダで、PowerShell から実行します。

```powershell
# フォルダを 1 つ書き出す（パスは Box フォルダからの相対パス）
python src/box_inventory --subpath "営業部/2026年度"

# 前回との差分も出す（同じ条件で実行した、直近の結果と比べる）
python src/box_inventory --subpath "営業部/2026年度" --baseline latest

# Box の URL も付ける（Box Drive の内部 DB を読む。社内で許可されている場合のみ）
python src/box_inventory --subpath "営業部/2026年度" --baseline latest --use-box-db
```

Box フォルダは自動で探します（`%USERPROFILE%\Box` など）。見つからないときは `--root "D:\Box"` のように指定してください。

## 出力されるもの

`output\<日時>\` に作られます。

| ファイル | 内容 |
|---|---|
| `inventory.csv` | ファイルとフォルダの一覧。パス、名前、サイズ、更新日時、（`--use-box-db` 時は）Box の URL |
| `folders_summary.csv` | フォルダごとの集計。件数、合計サイズ、最新の更新日時、多い拡張子 |
| `changes.csv` | 前回との差分。`--baseline` を付けたときだけ |
| `run_summary.json` | 実行条件と件数 |
| `run.log` | ログ |

列の詳しい定義は [仕様書の 7 章](docs/box-drive-inventory-spec.md#7-出力仕様) にあります。

## 差分の読み方

| 変更種別 | 意味 |
|---|---|
| `CREATE` | 前回は無く、今回ある |
| `UPDATE` | 両方にあり、更新日時かサイズが違う（ファイルだけ） |
| `DELETE` | 前回はあり、今回は無い |

- 名前の変更や移動は、`DELETE` と `CREATE` の 2 行になります。
- **読めなかったフォルダの中身は、`DELETE` にしません。** 「判定保留」として件数だけ表示します。Box フォルダが空に見えたとき（未ログインなど）も同じです。
- `--baseline latest` は、Box フォルダ・`--subpath`・`--exclude`・`--max-depth` がすべて同じ実行どうしで比べます。初回は比べる相手がないので、`changes.csv` は作られません。

## オプション

| オプション | 内容 |
|---|---|
| `--subpath REL` | 書き出すフォルダ。複数指定できる。省略すると Box フォルダ全体 |
| `--baseline latest` / `--baseline PATH` | 差分を出す。`PATH` は前回の `inventory.csv` |
| `--diff 前回.csv 今回.csv` | 走査せずに、2 つの `inventory.csv` を比べる |
| `--use-box-db` | `sync.db` から URL・アイテム ID・SHA1 を付ける。読めなくても一覧は出る |
| `--box-base-url URL` | URL の先頭。会社のドメインなら `https://<会社名>.app.box.com` |
| `--exclude GLOB` | 除外するパターン。例: `--exclude "営業部/一時*"`。複数指定できる |
| `--max-depth N` | 書き出す階層の上限 |
| `--out-dir DIR` | 出力先。Box フォルダの外で、空のフォルダ |
| `--resume DIR` | 中断した実行を、出力フォルダを指定して続きから再開する |
| `--delay-ms N` | フォルダごとに N ミリ秒待つ。Box Drive が重くなるときに |
| `--use-attrs` | 「オンラインのみ」かどうかをファイル属性から判定する（実機で未検証） |
| `--check-env` | Box Drive と Python の状況を表示する |

すべてのオプションは `python src/box_inventory --help` で確認できます。

## 途中で止めたいとき

`Ctrl+C` を 1 回押すと、区切りのよいところで止まり、再開用のコマンドが表示されます。PC が落ちた場合も、同じコマンドで続きから実行できます。

```powershell
python src/box_inventory --resume output\20261217_093000
```

完走するまでは `inventory.csv` は作られません（`inventory.csv.partial` のままです）。

## Excel で開くとき

- ダブルクリックで開けます（UTF-8、BOM 付き）。
- **比較に使う `inventory.csv` は、Excel で上書き保存しないでください。** 日時の書式が変わり、差分を取れなくなります。編集したいときは、コピーを開いてください。
- `=` `+` `-` `@` などで始まる名前には、先頭に `'` が付きます。Excel に数式として実行させないためです。
- アイテム ID や SHA1 が指数表記になるときは、「データ」→「テキストまたは CSV から」で、その列を文字列として読み込んでください。

## 初めて使うときの手順

Box Drive のある PC で、この順に試してください。

1. **環境を確認する。** `python src/box_inventory --check-env`
2. **小さいフォルダで、ダウンロードが起きないことを確かめる。** 「オンラインのみ」のファイルが 100 件ほどのフォルダを `--subpath` で指定して実行します。実行後も、ファイルのアイコンが「オンラインのみ」のままで、Box Drive にダウンロードの履歴がなければ合格です。**ダウンロードが始まったら、`Ctrl+C` で止めてください。**
3. **件数を見る。** `inventory.csv` の件数が、エクスプローラーで見える件数と合っているか。
4. **何も変えずに、もう一度実行する。** `--baseline latest` を付けて実行し、`changes.csv` がヘッダーだけ（変更 0 件）なら合格です。
5. **変更が検出されるか試す。** Box の Web 画面で、テスト用のファイルを 1 つ更新・追加・削除します。Box Drive に反映されてから、4 と同じコマンドを実行します。
6. **範囲を広げる。**

2・4・5 のどれかが想定と違ったら、対象を広げる前に教えてください。詳しい合格基準は [仕様書の 11.2](docs/box-drive-inventory-spec.md#112-実行-pc-での受入テスト) にあります。

## 終了コード

| コード | 意味 |
|---|---|
| 0 | 完了 |
| 1 | 引数や入力ファイルの間違い |
| 2 | Box フォルダが見つからない、または読めない |
| 3 | 完了したが、読めない項目があった（`inventory.csv` の「取得結果」列を参照） |
| 4 | 中断した（`--resume` で再開できる） |
| 5 | 予期しないエラー |

## 開発

テストは標準ライブラリの `unittest` です。

```powershell
python -m unittest discover -s tests -t . -v
```

| 文書 | 内容 |
|---|---|
| [仕様書](docs/box-drive-inventory-spec.md) | 何を作るか |
| [設計](docs/design.md) | どう作るか、その理由 |
| [テスト方針](docs/test-plan.md) | 何をどう確かめるか |
| [調査レポート](docs/box-drive-research.md) | Box Drive の仕様と挙動 |
| [Kanban](Kanban.md) | タスクの状況 |
