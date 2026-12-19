-- FundMesh D1 (SQLite) スキーマ (Hybrid Spatial Tiles + 1-Day Compact D1)
-- 注意: ローカル専用の ocr_feedback テーブルは 0002_local_feedback.sql で管理するため、ここでは DROP しない

DROP TABLE IF EXISTS graph_edges;
DROP TABLE IF EXISTS graph_nodes;
DROP TABLE IF EXISTS entity_search;
DROP TABLE IF EXISTS node_bundles;
DROP TABLE IF EXISTS meta_years;

CREATE TABLE IF NOT EXISTS meta_years (
    fiscal_year TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    org_count INTEGER NOT NULL DEFAULT 0,
    node_count INTEGER NOT NULL DEFAULT 0,
    edge_count INTEGER NOT NULL DEFAULT 0,
    total_income INTEGER NOT NULL DEFAULT 0,
    total_expense INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- セカンダリインデックス 0 本・金額降順物理整列の検索テーブル (1.0 write / 行)
CREATE TABLE IF NOT EXISTS entity_search (
    fiscal_year TEXT NOT NULL,
    neg_volume INTEGER NOT NULL,
    node_id TEXT NOT NULL,
    node_type TEXT NOT NULL,
    label TEXT NOT NULL,
    party_name TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '#64748B',
    x REAL NOT NULL DEFAULT 0,
    y REAL NOT NULL DEFAULT 0,
    size REAL NOT NULL DEFAULT 4,
    total_in INTEGER NOT NULL DEFAULT 0,
    total_out INTEGER NOT NULL DEFAULT 0,
    total_volume INTEGER NOT NULL DEFAULT 0,
    lod_tier INTEGER NOT NULL DEFAULT 3,
    org_category TEXT NOT NULL DEFAULT '',
    is_fund_management_org INTEGER NOT NULL DEFAULT 0,
    is_diet_member_related_org INTEGER NOT NULL DEFAULT 0,
    law_clause TEXT NOT NULL DEFAULT '',
    prefecture TEXT NOT NULL DEFAULT '',
    occupation TEXT NOT NULL DEFAULT '',
    diet_member_id TEXT NOT NULL DEFAULT '',
    house TEXT NOT NULL DEFAULT '',
    source_pdf_name TEXT NOT NULL DEFAULT '',
    source_pdf_url TEXT NOT NULL DEFAULT '',
    report_uid INTEGER NOT NULL DEFAULT 0,
    leaf_bundle_json TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (fiscal_year, neg_volume, node_id)
) WITHOUT ROWID;

-- セカンダリインデックス 0 本の事前パック 1-hop 近傍 JSON テーブル (1.0 write / 行)
CREATE TABLE IF NOT EXISTS node_bundles (
    fiscal_year TEXT NOT NULL,
    node_id TEXT NOT NULL,
    bundle_json TEXT NOT NULL,
    PRIMARY KEY (fiscal_year, node_id)
) WITHOUT ROWID;
