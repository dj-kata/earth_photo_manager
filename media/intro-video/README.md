# Earth Photo Manager 紹介動画

日本語テロップとオリジナルBGMで構成した、約2分03秒の紹介動画です。1920 × 1080、24 fps、全2,940フレーム。ナレーションはありません。

## プレビューと書き出し

リポジトリを取得して media/intro-video に移動します。Node.js と npm が必要です。制作時の Node.js は 24 系、Remotion は 4.0.550 です。

    cd media/intro-video
    npm ci
    npm start

Remotion Studio で EarthPhotoManager を開くと、タイムラインを見ながら編集できます。素材はすべて public フォルダーに同梱しています。初回はパッケージやレンダリング用ブラウザーのダウンロードにインターネット接続が必要です。

    npm run render

out/earth-photo-manager.mp4 に H.264 / AAC の動画を書き出します。

- npm run still : 表紙の画像を out/cover.png に保存
- npm run check : TypeScript の型チェック
- Checkpoints : 全17場面の前半と後半を各1フレームずつ確認するためのコンポジション
- 公式の書き出しオプション : https://www.remotion.dev/docs/cli/render

## 編集のポイント

- src/film.tsx : 見出し、本文、画像の位置、動き。各場面は Opening、Install、Folders、Organize、Related、Search、Beyond、Watermark、PostSetup、XCompose、Posted、Edit、Slideshow、Article、Raw、PairDelete、End。
- ファイル末尾の parts で場面の順番と長さを変更できます。1小節は2.5秒 = 60フレーム。長さを変える場合はBGMの長さにも注意してください。
- **画像編集機能の公開後**は、Edit の「開発版の機能  ／  v0.1.7 には未収録」と、End の「画面は一部開発版」を見直してください。制作時点では公開版と開発版を区別しています。
- src/index.tsx : 解像度、フレームレート、BGM。Audio を外すと無音で出力できます。BGMを差し替える場合は public/score.mp3 を差し替えてください。
- PostSetup、XCompose、Posted の3場面に X 投稿の流れを収録。投稿欄の図は、撮影日とタグの作例を使った説明用の再現です。写真の添付例は公開 Wiki の写真を使用しています。
- public/download.png : GitHub の最新版リリース画面へのQRコードです。自動でファイルをダウンロードするリンクではありません。
- public/edit-*.webp は開発版の画像編集部品に写真を渡し、画面を出力したものです。public/page-*.webp はアプリの実際の記事画像生成処理で作った作例です。どちらも完成画像が同梱済みで、動画の再編集時に Python やアプリ本体は不要です。
- tools/score.py はBGMの再生成用です。必要な場合のみ、Python、NumPy、SciPy、FFmpeg のある環境でプロジェクトのルートから python tools/score.py を実行します。public/score.mp3 が更新されます。

## タイムライン

| 開始 | 内容 |
| :-- | :-- |
| 00:00.0 | 平川動物公園のスミレ |
| 00:05.0 | ZIP のダウンロード、展開、起動、日本語化 |
| 00:12.5 | 写真フォルダーの登録 |
| 00:17.5 | カテゴリーからタグを選び、複数の写真に一括で追加 |
| 00:25.0 | 個体名から関連タグを設定 |
| 00:32.5 | 複数のタグを組み合わせて検索 |
| 00:40.0 | コアラのテンプレートと旅行写真への応用 |
| 00:45.0 | 投稿用の画像コピー、ウォーターマークの設定 |
| 00:52.5 | 投稿文に使うタグと撮影日の設定 |
| 01:00.0 | 「ツイート画面を開く」、画像を貼り付けて X で投稿 |
| 01:07.5 | 「投稿済み」の記録と除外、自作タグで管理する場合 |
| 01:15.0 | 画像編集。開発版の機能 |
| 01:22.5 | スライドショー |
| 01:30.0 | 記事画像の作成と4種類のレイアウト |
| 01:40.0 | JPG に対応する RAW の簡易現像 |
| 01:47.5 | RAW と JPG の同時削除、削除前の確認 |
| 01:55.0 | 配布ページへのQRコード |

## 参照先・素材

- 製品 : https://github.com/dj-kata/earth_photo_manager
- 配布ページ : https://github.com/dj-kata/earth_photo_manager/releases/latest
- 公開版 0.1.7 : https://github.com/dj-kata/earth_photo_manager/releases/tag/0.1.7
- X への投稿手順 : https://dj-kata.github.io/earth_photo_manager/#share
- ユーザーガイド : https://dj-kata.github.io/earth_photo_manager/
- 使い方・写真・画面 : https://github.com/dj-kata/earth_photo_manager/wiki/使い方
- タグ例 : https://github.com/dj-kata/earth_photo_manager/blob/25105177328ceba52519431b847ae65cbce43f1e/sample/koala.csv
- 開発版の画像編集 : https://github.com/dj-kata/earth_photo_manager/blob/25105177328ceba52519431b847ae65cbce43f1e/src/image_editor_window.py
- 記事画像生成 : https://github.com/dj-kata/earth_photo_manager/blob/25105177328ceba52519431b847ae65cbce43f1e/src/photo_editorial_renderer.py

写真と基本操作の画面は、Earth Photo Manager の公開 Wiki にある説明用画像とその一部を切り出したものです。元のウォーターマークを含む写真は署名を保持しています。アイコンは上記リポジトリの docs/icon.png。素材の内訳・出典は [ASSETS.md](ASSETS.md)、アプリのライセンスはリポジトリの [LICENSE](../../LICENSE) を参照してください。この動画用に書いた記事文は作例であり、元の撮影者の記述ではありません。

動画は Windows 版の操作を録画したものではありません。Wiki の画面、開発版の部品から出力した画面や記事画像、操作説明の図解を組み合わせています。検索例・関連タグの内容はサンプルCSVとアプリの処理に基づいています。X の投稿画面・投稿済みの記録と除外、スライドショー、RAW 現像の一部は動画用の図解です。実際の X への投稿は行っていません。フォントは Fontsource の Noto Sans JP、Noto Serif JP、Manrope を依存パッケージから読み込みます。各フォントのライセンスは licenses/ に同梱しています。音楽はこの動画用のオリジナルで、市販音源・外部サンプルは使っていません。
