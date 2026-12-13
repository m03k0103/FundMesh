# FundMesh — 政治資金フロー ネットワーク可視化

総務省公表の政治資金収支報告書データ（`D:\dev\Giin\data\political_funds_public.db` 由来）をもとに、各政治団体の**収入（IN）と支出（OUT）の両方**を可視化するスタンドアロン Web アプリケーションです。

## アーキテクチャ（空間タイル静的配信 ＋ 1日完結 Compact D1 ＋ ローカル目視レビュー）

- **WebGL 60fps 描画 & ビューポート連動空間タイル**:
  - 初期表示は `overview_{fy}.json`（Tier 1 骨格）を即座に読み込み、カメラ移動・拡大（`z=1` 4×4 / `z=2` 8×8）に応じて表示矩形内の空間タイルのみをオンデマンド取得・画面外を破棄します。
- **1 日完結 Compact D1 (`entity_search` + `node_bundles`)**:
  - Cloudflare D1 にはセカンダリインデックス `0` 本の `WITHOUT ROWID` 2 テーブルのみを格納し、Free プラン日次書込上限（`100,000 rows_written/日`）の範囲内（公開版 R7 約 `8.6万 writes`）で **1 日・1 回の実行で全件投入** が完了します（2 回目以降は `d1_ledger.py --diff` で差分更新）。
- **ローカル専用 目視レビュー蓄積 (`ocr_feedback`)**:
  - `localhost` / `127.0.0.1` でのみ詳細ポップアップに「目視レビュー記録」を表示し、本番環境では UI 非表示・`/api/feedback` HTTP `403` で遮断します。記録内容は `npm run feedback:export` で JSON / 2行ヘッダ CSV へ出力できます。
- **個人情報保護**: 公開用（`--target public`）は全個人を匿名化（`個人（都道府県・職業）` 等）し、`npm run deploy` 時に `verify_public_assets.py` が未匿名化実名の混入を自動検査・遮断します。

## 構成

- `scripts/export_from_giin.py`: 静的 `overview`・空間タイル JSON 群および Compact D1 用 SQL バッチ・差分台帳を生成。
- `scripts/verify_public_assets.py`: 本番デプロイ前の公開アセット匿名化・ファイルサイズ上限（`< 25 MiB`）検査ガード。
- `scripts/seed_d1.py` / `scripts/d1_ledger.py`: D1 スキーマ初期化（`0001_init.sql`）・ローカル専用レビュー表（`0002_local_feedback.sql`）・SQL バッチ適用および差分ハッシュ台帳管理。
- `scripts/export_ocr_feedback.py`: ローカル D1 の `ocr_feedback` を `data/ocr_feedback_queue.json` / `.csv` へエクスポート。
- `scripts/bench_static_no_db.py`: 実データを用いたアーキテクチャ比較ベンチマーク。
- `worker/index.ts`: Cloudflare Worker API（`/api/meta`, `/api/search`, `/api/node/:id/neighbors`, localhost 限定 `/api/feedback`）。
- `src/`: React 19 + TypeScript + Tailwind CSS v4 + Sigma.js フロントエンド。

## ローカル開発

```bash
npm install
npm run sync:giin:local    # ローカル用（個人実名含む）タイル・SQLバッチ生成
npm run d1:seed:local      # ローカル D1 高速投入 (0001_init + 0002_local_feedback)
npm run build              # フロントエンドビルド
start.bat                  # AbrGeocoder (Port 8013) + FundMesh (Port 8012) 起動
npm run feedback:export    # ローカル目視レビュー記録を JSON / CSV へ出力
```

## 本番デプロイ（Cloudflare Workers + Compact D1）

```bash
npm run sync:giin          # 公開用（全個人匿名化）タイル・SQLバッチ生成
npm run deploy             # build + verify:public（匿名化検査）+ wrangler deploy
npm run d1:seed:remote:reset  # Compact D1 全件投入（1日枠内で完了）
# 2回目以降の差分更新:
npm run sync:giin:public:diff
npm run d1:seed:remote:diff
```

## テスト

```bash
python -m unittest scripts/test_export_from_giin.py -v
npm test
npm run build
```
