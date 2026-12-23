# earth_photo_manager
写真管理アプリ。  
強力なタグ付け機能やTweet向け機能などユニークな機能を多数搭載している。

[使い方を見る（ユーザーガイド）](https://dj-kata.github.io/earth_photo_manager/)

## for developers
### 実行

```sh
uv run python earth_photo_manager.pyw
```

### ローカルビルド（Windows）

`.env.sample` を `.env` にコピーして `WUV` を設定したあと、以下を実行します。

```sh
make
```

### Windows 版のリリース

1. `version.txt` を次のバージョンに更新して `main` に取り込む。
2. そのコミットの [Desktop CI](https://github.com/dj-kata/earth_photo_manager/actions/workflows/desktop-ci.yml) で Windows・Linux と Windows ZIP の検証が成功したら、**Artifacts** の `earth_photo_manager_win64.zip` を必要に応じて実機で確認する。
3. ブラウザーで公開する場合は **Actions → Desktop CI → Run workflow** で `main` を選び、`release_version` に `version.txt` と一致するバージョン（例: `0.1.10`）を入力して実行する。Gitで同じコミットにバージョンタグを付けてpushする方法も引き続き使える。

いずれも、Windows・Linux のテスト、ZIPからの起動・終了、バージョン照合が成功した場合だけ公開する。ブラウザーで公開する場合は、CIが検証したコミットにタグを作成する。同名タグがすでにある場合は上書きせず停止する。公開失敗後にタグだけ残った場合は、該当する実行を確認し、GitHub Releasesから同じCI成果物を添付して復旧できる。旧版向けに同じZIPを `earth_photo_manager.zip` の名前でも添付する。通常のブランチpushと、バージョン欄を空にした手動実行では公開しない。

新しい Windows 版の自動更新は新名を優先し、なければ旧名を探します。更新先は GitHub Releases のままで、Actions Artifacts から直接更新することはありません。Linux / macOS は Release の公開対象外です。

### Linux / macOS の実験的な CI

[Desktop CI](https://github.com/dj-kata/earth_photo_manager/actions/workflows/desktop-ci.yml) は `main` へのpushと `main` 宛てのPRで実行します。作業ブランチへのpush単体では実行しません。Ubuntu 22.04 x64 ではテスト、ソース版と cx_Freeze ビルドの起動・終了まで確認します。macOS 15 (Apple Silicon) の通常CIはテストとソース版の起動・終了までです。

macOS の検証は独立しており、待機中や失敗時も Windows 版の公開を妨げません。タグの push とバージョンを指定した手動公開では、通常は macOS をスキップします。

macOSの試験ビルドが必要な場合は **Actions → Desktop CI → Run workflow** で `build_macos` をオンにして実行します。成功した実行の **Artifacts** からダウンロードできます。公開せず試すだけなら `release_version` は空にします。正式な配布・サポート対象は引き続き Windows です。Linux / macOS では自動更新は無効です。別フォルダに展開して試してください。macOS の試験ビルドは公証済みの .app ではありません。Finder からの初回起動や OS のアクセス権限は CI の確認対象外です。

## 現在の機能

- 複数のルートフォルダ登録
- 登録ルート配下のサブフォルダ閲覧
- 選択中フォルダ直下の画像ファイル一覧
- サムネイル付きファイル一覧（「表示」→「サムネイルサイズ」で小・中・大を選択）
- バックグラウンドで生成されるサムネイルキャッシュ
  - 既定の保存先はアプリルート内の `data/thumbnail/`
  - 「ファイル」→「設定」→「一般」で保存先を変更可能。既存のキャッシュを移行するかも選べます。
  - 未完了分は次回起動後にバックグラウンドで再開
- 同一ウィンドウ内プレビュー
- 別ウィンドウプレビュー切り替え
- 選択中画像のファイル情報表示
- タグ・タグカテゴリ・画像へのタグ付け
  - アプリルート内の `data/earth_photo_manager.db` に保存
- 前回選択していたフォルダ・画像の復元
- 前回のウィンドウサイズ・最大化状態・分割位置の復元
- 簡単な現像機能
