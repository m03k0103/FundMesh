# FundMesh プロジェクト固有開発ルール (AGENTS.md)

本ドキュメントは、政治資金フローネットワーク可視化アプリ（`d:\dev\FundMesh`）において作業を行うすべての AI Agent に対する、**本プロジェクト固有の責務境界・外部連携契約および運用ルール**を定めたものです。

> [!IMPORTANT]
> **共通行動規範・開発運用ルールの遵守**:
> コミュニケーション規範、Windows文字コード対策、**Implementation Plan の事前承認**、**コマンドの自律実行**、**Git ブランチ運用・即時リモート push**、**客観的表現の徹底**、**4段階 Design Quality Gate** 等の共通規範は、すべて [`GLOBAL_RULES.md`](file:///C:/Users/m03k0/.gemini/antigravity/rules/GLOBAL_RULES.md) を参照・遵守してください。

---

## 1. リポジトリの役割と親マスタードキュメント契約

1. **リポジトリ責務（`[FM]` 専用）**
   - 本リポジトリは **FundMesh**（React 19 + TypeScript + Sigma.js v3 + Cloudflare Workers / D1 による政治資金フロー可視化 Web アプリケーション）のみを管理します。
   - 政治資金データ収集・OCR・名寄せパイプライン（`[DP]`）や国会議員属性ダッシュボード（`[GI]`）のコード・DB 生成ロジックは本リポジトリに含めません。

2. **親マスタードキュメント（`Drops.md`）の一元管理**
   - `[DP]`・`[GI]`・`[FM]` の 3 領域を横断する Track / Drop ロードマップおよび開発履歴の親マスターは [`D:\dev\Giin\Drops.md`](file:///d:/dev/Giin/Drops.md) で一元管理します。
   - `[FM]` 領域で機能追加・仕様変更・計画着手または完了を行った際は、[`D:\dev\Giin\Drops.md`](file:///d:/dev/Giin/Drops.md) の該当 Track / Drop をあわせて更新してください。

---

## 2. Data Platform とのインターフェース契約（片方向 SSoT）

1. **参照対象（1 ファイル限定）**
   - `FundMesh` が Data Platform（`GIIN_DIR` または将来の独立データ基盤リポジトリ）から直接参照するファイルは、以下の **1 ファイルのみ** に限定します（`Giin` ダッシュボード側の JS ファイル `party_colors.js` 等は参照しない）：
     1. `data/political_funds_public.db`（公開用 SQLite DB：詳細住所カラム物理除外済み、政党カラー定義 `parties.color_hex` を内包）

2. **参照パスの疎結合指定（`GIIN_DIR` 環境変数）**
   - [`scripts/export_from_giin.py`](file:///d:/dev/FundMesh/scripts/export_from_giin.py) は、環境変数 `GIIN_DIR`（または CLI 引数 `--giin-dir`）でデータ基盤ディレクトリを指定できます。未設定時は兄弟ディレクトリ `../Giin` をデフォルト解決します（将来の 3 リポジトリ分離 `Track [Repo-Three-Way-Split]` に備えた疎結合契約）。
   - 政党カラーを `FundMesh` 側に重複ハードコードしたり、`Giin` の `party_colors.js` を参照してはならず、常に公開 DB `parties.color_hex` から取得します。

3. **ローカル起動時の `AbrGeocoder` 同時起動と Fail-Fast 原則（`CR-OQ-08` / Drop 63）**
   - ローカル起動経路（[`start.bat`](file:///d:/dev/FundMesh/start.bat), `npm run dev`, `npm run preview`）は [`scripts/ensure_abr_server.py`](file:///d:/dev/FundMesh/scripts/ensure_abr_server.py) を通じてデータ基盤配下のデジタル庁 `AbrGeocoder` REST サーバー（Port `8013`）を同時起動・死活検証します。
   - `AbrGeocoder`・`political_funds_public.db`（必須テーブル欠落および `parties.color_hex` 未設定含む）・`seed_batches_*`（0バッチ含む）等の必須ローカルサービス・ファイルが不在または異常な場合は、ルールベースや空データへフォールバックせず即時エラー停止します。

---

## 3. 個人情報保護およびローカル／公開分離規約

1. **ローカル実名 / 公開版全個人匿名化の分離（`CR-FM-01`）**
   - `npm run sync:giin:local`（`--target local` → `migrations/seed_batches_local/` + `public/data/`）はローカル検証用として全個人を実名保持します（`entity_search` へ全可視ノード、`0002_local_feedback.sql` により `ocr_feedback` を非破壊維持）。
   - `npm run sync:giin` / `npm run sync:giin:public`（`--target public` → `migrations/seed_batches_public/` + `public/data/`）は、100 万円以上寄附する個人および支出先個人を含め**全個人を匿名化**（`個人（<都道府県>・<職業>）` 等）し、本番 D1 は 1 日書込枠（`95,000 rows_written`）以内の Compact D1（`entity_search` + `node_bundles`）へ格納します。

2. **誤投入・誤配信防止ガードと本番デプロイ制限**
   - [`scripts/seed_d1.py`](file:///d:/dev/FundMesh/scripts/seed_d1.py) の `--remote` 実行時は `manifest.json` 検証により、[`scripts/verify_public_assets.py`](file:///d:/dev/FundMesh/scripts/verify_public_assets.py)（`npm run deploy` に統合）は静的アセット内の `individual` 全行を検証し、未匿名化データのリモート投入・公開配信を遮断します。
   - ローカル専用の目視レビュー記録（`/api/feedback`・`ocr_feedback`）はホスト名判定（`localhost` / `127.0.0.1`）で本番環境から遮断し、`0001_init.sql` 再適用時も破壊しません。
   - 本番環境（Cloudflare Workers + リモート D1）へのシード投入・デプロイ（`seed_d1.py --remote`, `wrangler deploy`）は、ユーザーの明示的な指示があるまで実行してはなりません。

---

## 4. 開発・品質検証コマンド

変更後は、目的に応じて以下の検証を実行しエラー 0 件を確認してください：

```bash
# データエクスポートスクリプト単体テスト
python -m unittest scripts/test_export_from_giin.py -v

# フロントエンド単体テスト (Vitest)
npm test

# TypeScript 型チェック + 本番ビルド
npm run build
```

UI・フロントエンドを変更した場合は、[`Design.md`](file:///D:/dev/Orchestration/Design.md) に定められた 4 段階の Design Quality Gate（静的検査・単体テスト・実ブラウザ動作/テーマ確認・認知負荷レビュー）を遵守してください。
