-- ローカル環境専用: 目視レビュー・OCR不整合記録テーブル (案 H3)
-- 0001_init.sql による再初期化でも消去されないよう独立ファイルで非破壊定義する

CREATE TABLE IF NOT EXISTS ocr_feedback (
    feedback_id INTEGER PRIMARY KEY AUTOINCREMENT,
    fiscal_year TEXT NOT NULL DEFAULT 'R7',
    report_uid INTEGER,
    node_id TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    node_type TEXT NOT NULL DEFAULT '',
    issue_type TEXT NOT NULL DEFAULT 'amount_error',
    note TEXT,
    source_pdf_name TEXT,
    source_pdf_url TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_ocr_feedback_node ON ocr_feedback(fiscal_year, node_id);
CREATE INDEX IF NOT EXISTS idx_ocr_feedback_status ON ocr_feedback(status, created_at DESC);
