[English](README.md) · [简体中文](README.zh-CN.md) · **日本語** ·
[한국어](README.ko.md) · [Français](README.fr.md) · [Español](README.es.md)

[起動方法](#起動方法) · [ソースコード](https://github.com/REDNIGHT/FreeHand/tree/local-dev) ·
[Microsoft Freehand](https://github.com/microsoft/FreeHand)

# Freehand · REDNIGHT 版

AI との会話を話題ごとにツリーにまとめ、数百ターン前の質問に戻ったり、別々の作業ディレクトリで複数のタスクを並行して進めたりできます。
Microsoft Freehand をベースにコミュニティが開発した派生版で、Microsoft の公式リリースではありません。

> **以下の機能を使うには [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) を選んでください。**
> 既定の `main` ブランチには、このガイドと上流の基本コードが置かれています。
> `main` をダウンロードしたり、Microsoft の配布版をインストールしたりしても、ここで紹介する機能の一部は使えません。

![会話ツリーとタイムライン、返信内に SVG で表示したキャッシュミス時の処理の流れ](docs/assets/rednight/conversations-en.png)

## この版でできること

| 機能 | 使い方 |
| --- | --- |
| [01 会話ツリーと引用](#01-会話ツリーと引用) | 会話に親子関係を付け、プロジェクトを並べ替え、別の会話を参照する |
| [02 履歴とタイムライン](#02-履歴とタイムライン) | 質問をプレビューし、前後のやり取りを読み、生成中の返信に戻る |
| [03 作業ツリー](#03-作業ツリー) | 会話を続けたまま作業ディレクトリを切り替える |
| [04 Git と Mercurial](#04-git-と-mercurial) | 変更、コミット、ブランチ、Hg のブックマークを確認する |
| [05 タスクの予約](#05-タスクの予約) | 時刻やファイルの状態を指定して会話を再開し、次回の予約を AI に任せる |
| [06 SVG プレビュー](#06-svg-プレビュー) | ローカルの図を拡大し、ソースを確認して元のファイルを保存する |

## 01 会話ツリーと引用

**サイドバーでタスクを整理し、参照したい会話を入力欄にドラッグします。**

<table>
<tr>
<td width="30%" valign="top"><img src="docs/assets/rednight/tree-en.png" alt="展開した 2 つの会話ツリー"></td>
<td valign="top">

一覧表示（List）とツリー表示（Tree）を切り替えられます。図では、画像配信（Image delivery）の下に
*Request path*、*Cache policy*、*WebP and AVIF* の 3 つの会話があり、
*Cache policy* の下にさらに *Stale responses* があります。

プロジェクトをドラッグすると表示順を、会話をドラッグすると親子関係を変更できます。ツリーは折りたたんだ箇所を記憶します。
たとえば *Cache policy* を *Request path* の入力欄にドラッグすれば、履歴を丸ごとコピーせずに次のメッセージで参照できます。

![入力欄に追加した Cache policy への参照](docs/assets/rednight/reference-en.png)

</td>
</tr>
</table>

## 02 履歴とタイムライン

**タイムラインには会話全体が表示されますが、本文は必要な部分だけを読み込みます。**

点にポインターを合わせると質問のプレビューが表示され、クリックするとそのターンに移動します。
長い会話ではグループを開いてターンを選べます。上下にスクロールすると前後のメッセージが読み込まれます。
返信の生成中でも過去のやり取りを読み、ワンクリックで最新の出力に戻れます。

![全 34 ターンのうち 18 番目の質問をプレビューし、回答に移動してから最新の図に戻る様子](docs/assets/rednight/timeline-en.gif)

最初に直近の数ターンを表示します。質問の開始位置をログから取得して索引に逐次追加し、コマンドの出力は展開したときに分割して読み込みます。
表示を速くするために履歴を削除したり、モデルに送るコンテキストを短くしたりすることはありません。

<details>
<summary>ローカルでの実測：3,520 件のイベントを含む会話の初回表示が 39.47 秒から 174 ミリ秒に短縮</summary>

Intel Mac の Chrome で、短い会話とツール呼び出しを 1,600 回含むテスト用の会話を交互に開きました。
サイドバーをクリックしてから履歴の描画後 2 フレーム目までを計測し、繰り返し切り替える場合は 3 回の中央値を取りました。

| 指標 | 最適化前 | 第 1 段階の最適化後 |
| --- | ---: | ---: |
| 初回表示 | 39.47 秒 | 174 ミリ秒 |
| 再切り替えの中央値 | 40.18 秒 | 62.5 ミリ秒 |
| 初回レスポンスのサイズ | 11.83 MB | 13.16 KB |

増分索引の別のテストでは、それぞれ 50,000 件のイベントを含む 2 つの模擬会話を 500 回切り替え、中央値は **46.7 ミリ秒** でした。
いずれも 1 台の端末で開発段階ごとに計測した値で、現行版や他の環境での性能を保証するものではありません。

</details>

## 03 作業ツリー

**会話をやり直さずに作業ディレクトリを切り替えられます。** たとえば、一方の会話で `cache-policy` のキャッシュ設定を調整しながら、
もう一方で `image-formats` の画像変換をテストできます。変更するファイルは作業コピーごとに独立しています。

- Git の worktree や Mercurial の Share を作成できます。作成しただけでは会話の作業先は変わりません。
- 同じリポジトリの別の作業コピーに切り替えても、会話の履歴は残ります。
- 会話の Bash ツールで `freehand worktree list` を実行すると一覧を、`freehand worktree current` で現在の作業先を確認できます。

<img src="docs/assets/rednight/worktrees-en.png" width="480" alt="Git の作業ツリー一覧と切り替えボタン">

## 04 Git と Mercurial

**どちらの操作パネルにも「変更」「履歴」「ブランチ」「リモート」「作業ツリー」の 5 つのタブがあります。**
リポジトリに応じて `git` または `hg` をインストールしてください。

| Git · ブランチとマージ | Mercurial · ブックマークと名前付きブランチ |
| --- | --- |
| ![Git のブランチ一覧](docs/assets/rednight/git-en.png) | ![Hg のブックマークとブランチ](docs/assets/rednight/hg-en.png) |

リポジトリの種類に合わせて操作項目が変わります。差分や履歴の確認、ブランチの切り替えに加え、Hg ではブックマークや名前付きブランチを管理できます。
既存の Hg Share も検出します。同じディレクトリでブランチを切り替える操作と、会話を別の作業コピーに移す操作は別です。

## 05 タスクの予約

**同じ会話を後で再開できます。** たとえば、30 分後に負荷テストのレポートを確認したり、明日の午前 9 時に変更点をまとめたりできます。

信頼済みのプロジェクトで予約画面を開き、再開時に送るメッセージを入力します。設定できる予約は会話ごとに 1 件です。

- **一定時間後または指定時刻に再開：** 履歴、モデル、作業コピーを引き継ぎます。既定では、会話が処理中の場合や、
  作業ディレクトリが他の処理と重なる場合はその回をスキップします。
- **ファイルの状態を検出（macOS のみ）：** 制限付きの Python スクリプトでファイルの有無、サイズ、更新日時を確認できます。内容は読めません。
- **AI に次の操作を任せる：** 許可すると、モデルは次回の再開を予約したり、予約を一時停止したり、終了したりできます。
  自分で権限を広げたり、呼び出し上限を増やしたりすることはできません。

<img src="docs/assets/rednight/schedule-en.png" width="500" alt="再開メッセージ、実行条件、ファイル操作の権限">

> **保存前に権限を確認してください。** 新規予約ではファイルの編集を許可する **Allow project file edits** にチェックが入っています。
> 読み取り専用にするにはチェックを外します。無人実行が有効になるのは **Save and enable** で保存してからです。
> 予約によるモデルの呼び出しには料金がかかる場合があります。上限は 1 会話につき 1 日（UTC）30 回です。
> 作業ツリーを切り替えると予約は一時停止します。
> [予約ガイド（中国語）](https://github.com/REDNIGHT/FreeHand/blob/local-dev/docs/scheduler.zh-CN.md)

## 06 SVG プレビュー

**ビットマップに変換せずに返信内で図を確認できます。** 下の 2 枚は同じ Markdown の返信と同じローカル SVG ファイルを使っています。

| 上流版 `31462c9` · パスのみ | REDNIGHT 版 · 図を直接表示 |
| --- | --- |
| ![ファイルパスのみ](docs/assets/rednight/before-en.png) | ![返信内の図](docs/assets/rednight/after-en.png) |

サムネイルやローカルファイルのリンクをクリックすると、拡大・縮小、ドラッグによる移動、ウィンドウに合わせた表示ができます。
背景は自動、白、ダーク、市松模様から選べます。ソースの表示とコピー、PNG としてのコピー、元の SVG の保存にも対応しています。

<details>
<summary>SVG ビューアーの画面を見る</summary>

![背景とソース表示を切り替えられる SVG ビューアー](docs/assets/rednight/viewer-en.png)

</details>

プレビューできるのは対応する形式の 2 MB 以下の静的 SVG です。モデルが受け取れる画像形式は変わりません。
[上流への PR #758](https://github.com/microsoft/FreeHand/pull/758) では、この機能の一部を提案しています。

## 信頼性と実験的な取り組み

- **ツール呼び出しと結果の整合性。** OpenAI Responses の会話を編集したり巻き戻したりするとき、呼び出しと結果の対応を双方向に確認します。
  対応が崩れる編集は拒否し、破損した記録はツールを再実行せずにバックアップします。これにより、対応する呼び出しのない結果が原因で
  HTTP 400 が繰り返し発生するのを防ぎます。
- **リソースの制限。** 直近の 2 件の会話ではメモリ上の索引を再利用できます。大きすぎる索引は保持せず、折りたたんだツールの出力ファイルも丸ごとは先読みしません。
- **独立した実験。** [Rust + GPUI ビューアー](https://github.com/REDNIGHT/FreeHand/tree/feature/gpui-desktop/desktop-native)
  は最近の会話を閲覧するためのネイティブ UI の試作です。`local-dev` には含まれていません。

## 起動方法

Git と [uv](https://docs.astral.sh/uv/) を用意し、macOS、Linux または WSL2 で次のコマンドを実行します。

```bash
git clone --branch local-dev https://github.com/REDNIGHT/FreeHand.git freehand-rednight
cd freehand-rednight
uv sync --frozen
export FREEHAND_HOME="$HOME/.freehand-rednight"
uv run --frozen freehand web
```

ターミナル版を使う場合は最後の行を `uv run --frozen freehand` に置き換えてください。初回にモデルを設定します。
新しいターミナルでも同じ `FREEHAND_HOME` を設定してください。この変数で分離できるのは設定と会話だけです。
**プロジェクトのファイルは分離されず、通常の会話で実行するコマンドもサンドボックス化されません。** 信頼できるプロジェクトだけを開いてください。

[デスクトップ版](desktop/README.md)の対象は macOS と Linux x64 です。ソースからの起動には Node 22.12 以降と、
端末から実行できる `freehand` も必要です。Windows ネイティブ版は今後の対応予定です。

| ブランチ | 用途 |
| --- | --- |
| `main` | この派生版のトップページと上流の基本コード |
| [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) | 日常の利用に向けて変更を統合した版 |
| `feature/*`、`fix/*`、`refactor/*` | 機能開発、修正、リファクタリング |
| `pr/*` | 上流のレビューに向けて切り出したパッチ |

## 上流プロジェクトについて

Microsoft Freehand とその開発に参加した皆さんに感謝します。画面例には架空のプロジェクト `edge-atlas` と模擬会話を使用しています。

[上流の日本語版 README](https://github.com/microsoft/FreeHand/blob/main/README.ja.md) ·
[公式ドキュメント](https://microsoft.github.io/FreeHand/) · [全ブランチ](https://github.com/REDNIGHT/FreeHand/branches/all) ·
[MIT ライセンス](LICENSE)
