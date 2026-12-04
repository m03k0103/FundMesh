-- FundMesh D1 (SQLite) スキーマ
-- 個人情報保護のため個人の詳細住所は一切格納しない

DROP TABLE IF EXISTS graph_edges;
DROP TABLE IF EXISTS graph_nodes;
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

CREATE TABLE IF NOT EXISTS graph_nodes (
    fiscal_year TEXT NOT NULL,
    node_id TEXT NOT NULL,
    node_type TEXT NOT NULL, -- party | politician | organization | corp | individual | other_income | other_expense
    label TEXT NOT NULL,
    party_name TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '#64748B',
    x REAL NOT NULL DEFAULT 0,
    y REAL NOT NULL DEFAULT 0,
    size REAL NOT NULL DEFAULT 4,
    total_in INTEGER NOT NULL DEFAULT 0,
    total_out INTEGER NOT NULL DEFAULT 0,
    total_volume INTEGER NOT NULL DEFAULT 0,
    lod_tier INTEGER NOT NULL DEFAULT 3, -- 1=俯瞰(初期表示), 2=中詳細, 3=全詳細(個人・小口)
    org_category TEXT NOT NULL DEFAULT '',
    prefecture TEXT NOT NULL DEFAULT '',
    occupation TEXT NOT NULL DEFAULT '',
    diet_member_id TEXT NOT NULL DEFAULT '',
    house TEXT NOT NULL DEFAULT '',
    source_pdf_name TEXT NOT NULL DEFAULT '',
    source_pdf_url TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (fiscal_year, node_id)
);

CREATE TABLE IF NOT EXISTS graph_edges (
    fiscal_year TEXT NOT NULL,
    edge_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    edge_type TEXT NOT NULL, -- income | expense | affiliation
    amount INTEGER NOT NULL DEFAULT 0,
    tx_count INTEGER NOT NULL DEFAULT 1,
    lod_tier INTEGER NOT NULL DEFAULT 3,
    category TEXT NOT NULL DEFAULT '',
    source_pdf_name TEXT NOT NULL DEFAULT '',
    source_pdf_url TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (fiscal_year, edge_id)
);

CREATE INDEX IF NOT EXISTS idx_nodes_fy_lod ON graph_nodes(fiscal_year, lod_tier, total_volume DESC);
CREATE INDEX IF NOT EXISTS idx_nodes_fy_party ON graph_nodes(fiscal_year, party_name);
CREATE INDEX IF NOT EXISTS idx_nodes_fy_type ON graph_nodes(fiscal_year, node_type);
CREATE INDEX IF NOT EXISTS idx_nodes_fy_label ON graph_nodes(fiscal_year, label);

CREATE INDEX IF NOT EXISTS idx_edges_fy_lod ON graph_edges(fiscal_year, lod_tier, amount DESC);
CREATE INDEX IF NOT EXISTS idx_edges_fy_src ON graph_edges(fiscal_year, source_id);
CREATE INDEX IF NOT EXISTS idx_edges_fy_tgt ON graph_edges(fiscal_year, target_id);
CREATE INDEX IF NOT EXISTS idx_edges_fy_type ON graph_edges(fiscal_year, edge_type, amount DESC);
