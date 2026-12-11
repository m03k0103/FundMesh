# FundMesh — 政治資金フロー ネットワーク可視化

総務省公表の政治資金収支報告書データ（`D:\dev\Giin\data\political_funds_public.db` 由来）をもとに、各政治団体の**収入（IN）と支出（OUT）の両方**を数万ノード規模で滑らかに可視化するスタンドアロン Web アプリケーションです。

## 主な特徴

- **WebGL 60fps 描画**: Sigma.js v3 + Graphology により、1万〜数万ノード規模の政治資金ネットワークを高速レンダリング。
- **Progressive LOD（段階的自動読み込み）**: 初期表示は `Tier 1`（政党ハブ・主要団体・大口資金フローの全体俯瞰）を即座に描画し、バックグラウンドで `Tier 2` → `Tier 3` を自動ストリーミングして詳細を展開。
- **収入・支出の双方向可視化**: 収入（青系矢印）・支出（赤系矢印）を色分けし、報告書サマリーと明細の差額は各団体ごとの「その他の収入 / その他の支出」サテライトノードで表現。**収入・支出ともに0円の団体は除外**。
- **政党公式カラー準拠**: 自民 `#3CA324`、立憲 `#004098`、維新 `#6FBA2C`、国民 `#F8BC00`、公明 `#F55881`、参政 `#D85D0F`、みらい `#66FFCC`、共産 `#DB001C`、いのち `#E4027E`、社民 `#01A8EC`、保守 `#0A82DC`、中道 `#0073BD`、無所属 `#64748B`。
- **個人情報保護**: 個人寄附者の詳細住所は D1・API・UI のいずれにも含めず、都道府県・職業カテゴリのみ表示。
- **Cloudflare Workers + Static Assets + D1**: 静的フロントエンドと D1 SQLite API を単一 Worker で配信。

## 構成

- `scripts/export_from_giin.py`: `D:\dev\Giin\data\political_funds_public.db` および `party_colors.js`（環境変数 `GIIN_DIR` または `--giin-dir` で参照元変更可・未指定時は `../Giin`）から `migrations/seed_batches_{local,public}/seed_*.sql` を生成（座標・LOD Tier 事前計算含む）。
- `scripts/seed_d1.py`: `migrations/0001_init.sql` および全 SQL バッチをローカルまたは本番 D1 へ投入。
- `worker/index.ts`: Cloudflare Worker API（`/api/meta`, `/api/graph`, `/api/search`, `/api/node/:id/neighbors`）＋ Static Assets SPA フォールバック。
- `src/`: React 19 + TypeScript + Tailwind CSS v4 + Sigma.js フロントエンド。

## ローカル開発

`start.bat`、`npm run dev`、`npm run preview` の実行時は、前段で [`scripts/ensure_abr_server.py`](file:///d:/dev/FundMesh/scripts/ensure_abr_server.py) が `Giin` 側のデジタル庁 `AbrGeocoder` REST サーバー（Port `8013`, `mt_town_all.csv.zip` 基盤）を同時起動・死活確認します（未構築・起動失敗時はフォールバックせず即時停止します）。

```bash
npm install
npm run sync:giin          # Giin DB から SQL バッチを生成 (必要時は GIIN_DIR=/path/to/Giin で指定可)
npm run d1:seed:local      # ローカル D1 にスキーマ＋データを投入
npm run build              # フロントエンドビルド
start.bat                  # AbrGeocoder (Port 8013) + FundMesh (Port 8012) を同時起動
```

## 本番デプロイ（Cloudflare Workers + D1）

D1 無料プランの書込上限（1 日あたり `100,000 rows_written`）を超過しないよう、`npm run d1:seed:remote` は自動的に `95,000 rows_written/日` 未満で安全停止し、進捗を `migrations/seed_batches_public/.remote_seed_state.json` へ保存します（翌日 UTC 00:00 / JST 09:00 以降に同コマンドで続きから自動再開）。

```bash
npx wrangler login
npx wrangler d1 create fundmesh-db
# 出力された database_id を wrangler.jsonc に設定
npm run deploy                 # Worker + 静的JSONスナップショット (<25 MiB分割) を先に公開
npm run d1:seed:remote:reset   # Day 1: スキーマ初期化 + 95,000 writes 上限まで Tier 1 優先投入
npm run d1:seed:status         # 分割投入の累計進捗・残バッチ数を確認
npm run d1:seed:remote         # Day 2以降: 完了まで毎日 1 回再実行（自動レジューム）
```

## テスト

```bash
npm test
npm run build
```
