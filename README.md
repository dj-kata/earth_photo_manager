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

1. リリースするコミットの `version.txt` を更新し、そのコミットの [Desktop CI](https://github.com/dj-kata/earth_photo_manager/actions/workflows/desktop-ci.yml) を通す。
2. 成功した実行の **Artifacts** から `earth_photo_manager_win64.zip` を取得し、別フォルダに展開して実機確認する。
3. 確認に使った ZIP を、同じコミットのタグに対応する GitHub Release に手動で添付する。移行期間は同じ ZIP を `earth_photo_manager.zip` の名前でも添付する。旧版は最新リリースで旧名だけを探すため、移行版を飛ばした利用者も更新できるよう旧名はしばらく残す。

新しい Windows 版の自動更新は新名を優先し、なければ旧名を探します。更新先は GitHub Releases のままで、Actions Artifacts から直接更新することはありません。タグを作っても Release や ZIP の公開は自動では行われません。

### Linux / macOS の実験的な CI

[Desktop CI](https://github.com/dj-kata/earth_photo_manager/actions/workflows/desktop-ci.yml) は Ubuntu 22.04 x64 と macOS 15 (Apple Silicon) で、ロックされた依存関係のインストール、テスト、ソース版と cx_Freeze ビルドの起動・終了を確認します。いずれも画面を表示しない自動テストです。

成功した実行の Artifacts から試験ビルドを取得できます。正式な配布・サポート対象は引き続き Windows です。Linux / macOS では自動更新は無効です。別フォルダに展開して試してください。macOS の試験ビルドは公証済みの .app ではありません。Finder からの初回起動や OS のアクセス権限は CI の確認対象外です。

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
