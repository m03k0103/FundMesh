#!/usr/bin/env python3
"""Unit & contract tests for scripts/export_from_giin.py and scripts/keys.py (Stage 3 SSoT keys)."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_BASE_DIR = os.path.dirname(_SCRIPT_DIR)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import d1_ledger
import export_from_giin
import export_ocr_feedback
import keys as fm_keys
import verify_public_assets


def _valid_corp(base12: str) -> str:
    return fm_keys.compute_corporate_check_digit(base12) + base12


UID_PARTY_JIMIN = 'D000000009001'
UID_PARTY_ISHIN = 'D000000009002'
UID_PARTY_RIKKEN = 'D000000009003'
UID_PARTY_IND = 'D000000009004'

UID_ORG_1 = 'D000000000001'
UID_ORG_2 = 'D000000000002'
UID_ORG_3 = 'D000000000003'
UID_ORG_4 = 'D000000000004'

UID_POL_10 = 'M000000000010'
UID_POL_20 = 'M000000000020'
UID_POL_30 = 'M000000000030'

UID_INDIV_OVER1M = 'P000000000001'
UID_INDIV_UNDER1M = 'P000000000002'
UID_INDIV_EMPTY = 'P000000000003'
UID_INDIV_PAYEE = 'P000000000004'

UID_CORP_FUNDER = 'U000000000004'
UID_POLORG_FUNDER = 'D000000000105'
UID_CORP_PRINT = 'U000000000011'
UID_CORP_OSAKA = 'U000000000012'
UID_EXTORG_X = 'D000000000113'

UID_CORP_VALID = _valid_corp('234567890123')
UID_CORP_OLD = 'U000000000091'
UID_INDIV_99 = 'P000000000099'


def _init_ssot_public_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        '''
        CREATE TABLE prefectures (pref_code TEXT PRIMARY KEY, pref_name TEXT);
        CREATE TABLE unique_entity_redirects (
            old_unique_entity_id TEXT PRIMARY KEY,
            new_unique_entity_id TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            merged_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE entities (
            unique_entity_id TEXT PRIMARY KEY,
            entity_type TEXT NOT NULL,
            canonical_name TEXT NOT NULL,
            prefecture TEXT NOT NULL DEFAULT '',
            occupation TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE parties (
            unique_entity_id TEXT PRIMARY KEY,
            party_name TEXT UNIQUE NOT NULL,
            official_name TEXT NOT NULL DEFAULT '',
            color_hex TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE organizations (
            unique_entity_id TEXT PRIMARY KEY,
            org_name TEXT NOT NULL,
            org_category TEXT NOT NULL DEFAULT '',
            pref_code TEXT NOT NULL DEFAULT '00',
            source_pdf_name TEXT NOT NULL DEFAULT '',
            org_source_pdf_name TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE politicians (
            unique_entity_id TEXT PRIMARY KEY,
            diet_member_id TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            house TEXT NOT NULL DEFAULT '',
            party TEXT NOT NULL DEFAULT '',
            pref_code TEXT NOT NULL DEFAULT '00'
        );
        CREATE TABLE org_politician_links (
            org_unique_entity_id TEXT NOT NULL,
            politician_unique_entity_id TEXT NOT NULL,
            fiscal_year TEXT NOT NULL,
            PRIMARY KEY (org_unique_entity_id, politician_unique_entity_id, fiscal_year)
        );
        CREATE TABLE org_party_links (
            org_unique_entity_id TEXT NOT NULL,
            party_unique_entity_id TEXT NOT NULL,
            is_headquarters INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (org_unique_entity_id, party_unique_entity_id)
        );
        CREATE TABLE reports (
            report_uid INTEGER PRIMARY KEY,
            org_unique_entity_id TEXT NOT NULL,
            fiscal_year TEXT NOT NULL,
            fiscal_year_label TEXT NOT NULL DEFAULT '令和7年',
            income_current_year INTEGER NOT NULL DEFAULT 0,
            total_expense INTEGER NOT NULL DEFAULT 0,
            pdf_url TEXT NOT NULL DEFAULT '',
            source_pdf_name TEXT NOT NULL DEFAULT '',
            org_source_pdf_name TEXT NOT NULL DEFAULT '',
            dues_amount INTEGER,
            donation_individual INTEGER,
            donation_corp INTEGER,
            donation_political_org INTEGER,
            donation_anonymous INTEGER,
            business_income_total INTEGER,
            loan_income_total INTEGER,
            grant_income_total INTEGER,
            other_income_total INTEGER,
            ordinary_expense_total INTEGER,
            political_expense_total INTEGER
        );
        CREATE TABLE income_lines (
            line_uid TEXT PRIMARY KEY,
            report_uid INTEGER NOT NULL,
            donor_unique_entity_id TEXT NOT NULL DEFAULT '',
            donor_type TEXT NOT NULL,
            payer_name TEXT NOT NULL,
            payer_prefecture TEXT NOT NULL DEFAULT '',
            payer_occupation TEXT NOT NULL DEFAULT '',
            occupation_category TEXT NOT NULL DEFAULT '',
            amount INTEGER NOT NULL,
            is_other_aggregate INTEGER NOT NULL DEFAULT 0,
            source_pdf_name TEXT NOT NULL DEFAULT '',
            org_source_pdf_name TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE expense_lines (
            line_uid TEXT PRIMARY KEY,
            report_uid INTEGER NOT NULL,
            expense_group TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT '',
            purpose TEXT NOT NULL DEFAULT '',
            payee_name TEXT NOT NULL,
            payee_prefecture TEXT NOT NULL DEFAULT '',
            recipient_type TEXT NOT NULL,
            recipient_org_unique_entity_id TEXT NOT NULL DEFAULT '',
            payee_unique_entity_id TEXT NOT NULL DEFAULT '',
            is_other_aggregate INTEGER NOT NULL DEFAULT 0,
            amount INTEGER NOT NULL,
            source_pdf_name TEXT NOT NULL DEFAULT '',
            org_source_pdf_name TEXT NOT NULL DEFAULT ''
        );
        '''
    )


def _create_mock_giin_db() -> sqlite3.Connection:
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    _init_ssot_public_schema(conn)

    conn.executemany(
        'INSERT INTO prefectures VALUES (?, ?)',
        [('13', '東京都'), ('27', '大阪府'), ('40', '福岡県'), ('01', '北海道')],
    )
    conn.executemany(
        'INSERT INTO parties VALUES (?, ?, ?, ?)',
        [
            (UID_PARTY_JIMIN, '自民', '自由民主党', '#D32F2F'),
            (UID_PARTY_ISHIN, '維新', '日本維新の会', '#6FBA2C'),
            (UID_PARTY_RIKKEN, '立憲', '立憲民主党', '#1565C0'),
            (UID_PARTY_IND, '無所属', '無所属', '#64748B'),
        ],
    )
    conn.executemany(
        'INSERT INTO entities VALUES (?, ?, ?, ?, ?)',
        [
            (UID_PARTY_JIMIN, 'party', '自民', '', ''),
            (UID_PARTY_ISHIN, 'party', '維新', '', ''),
            (UID_PARTY_RIKKEN, 'party', '立憲', '', ''),
            (UID_PARTY_IND, 'party', '無所属', '', ''),
            (UID_ORG_1, 'political_org', '自由民主党東京都支部', '東京都', ''),
            (UID_ORG_2, 'political_org', '日本維新の会大阪府支部', '大阪府', ''),
            (UID_ORG_3, 'political_org', '立憲民主党福岡県支部', '福岡県', ''),
            (UID_ORG_4, 'political_org', '無所属市民の会', '北海道', ''),
            (UID_POL_10, 'politician', '山田 太郎', '東京都', ''),
            (UID_POL_20, 'politician', '鈴木 花子', '大阪府', ''),
            (UID_POL_30, 'politician', '佐藤 次郎', '福岡県', ''),
            (UID_INDIV_OVER1M, 'individual', '高橋 一郎', '東京都', '会社役員'),
            (UID_INDIV_UNDER1M, 'individual', '秘密 太郎', '東京都', '会社員'),
            (UID_INDIV_EMPTY, 'individual', '匿名 花子', '', ''),
            (UID_INDIV_PAYEE, 'individual', '個人 講師', '東京都', ''),
            (UID_CORP_FUNDER, 'unidentified_corp', '株式会社テスト商事', '東京都', ''),
            (UID_POLORG_FUNDER, 'political_org', 'テスト後援会', '東京都', ''),
            (UID_CORP_PRINT, 'unidentified_corp', '株式会社印刷センター', '東京都', ''),
            (UID_CORP_OSAKA, 'unidentified_corp', '大阪印刷株式会社', '大阪府', ''),
            (UID_EXTORG_X, 'political_org', '受取政治団体X', '東京都', ''),
        ],
    )
    conn.executemany(
        'INSERT INTO organizations VALUES (?, ?, ?, ?, ?, ?)',
        [
            (UID_ORG_1, '自由民主党東京都支部', '政党の支部', '13', 'o1.pdf', 'org1.pdf'),
            (UID_ORG_2, '日本維新の会大阪府支部', '政党の支部', '27', 'o2.pdf', 'org2.pdf'),
            (UID_ORG_3, '立憲民主党福岡県支部', '政党の支部', '40', 'o3.pdf', 'org3.pdf'),
            (UID_ORG_4, '無所属市民の会', 'その他の政治団体', '01', 'o4.pdf', 'org4.pdf'),
        ],
    )
    conn.executemany(
        'INSERT INTO politicians VALUES (?, ?, ?, ?, ?, ?)',
        [
            (UID_POL_10, 'd10', '山田 太郎', '衆議院', '自民', '13'),
            (UID_POL_20, 'd20', '鈴木 花子', '参議院', '維新', '27'),
            (UID_POL_30, 'd30', '佐藤 次郎', '衆議院', '立憲', '40'),
        ],
    )
    conn.executemany(
        'INSERT INTO org_politician_links VALUES (?, ?, ?)',
        [(UID_ORG_1, UID_POL_10, 'R7'), (UID_ORG_2, UID_POL_20, 'R7'), (UID_ORG_3, UID_POL_30, 'R7')],
    )
    conn.executemany(
        'INSERT INTO org_party_links VALUES (?, ?, ?)',
        [
            (UID_ORG_1, UID_PARTY_JIMIN, 0),
            (UID_ORG_2, UID_PARTY_ISHIN, 0),
            (UID_ORG_3, UID_PARTY_RIKKEN, 0),
            (UID_ORG_4, UID_PARTY_IND, 0),
        ],
    )
    conn.executemany(
        '''INSERT INTO reports(
            report_uid, org_unique_entity_id, fiscal_year, fiscal_year_label,
            income_current_year, total_expense, pdf_url, source_pdf_name, org_source_pdf_name,
            dues_amount, donation_individual, donation_corp, donation_political_org,
            donation_anonymous, business_income_total, loan_income_total,
            grant_income_total, other_income_total, ordinary_expense_total, political_expense_total
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        [
            (101, UID_ORG_1, 'R7', '令和7年', 5_000_000, 4_000_000, 'https://example.com/101.pdf', 'r101.pdf', 'org101.pdf',
             100_000, 1_000_000, 2_000_000, 1_500_000, 0, 400_000, None, 0, 0, 1_200_000, 2_800_000),
            (102, UID_ORG_2, 'R7', '令和7年', 3_000_000, 2_000_000, 'https://example.com/102.pdf', 'r102.pdf', 'org102.pdf',
             None, None, None, None, None, None, None, None, None, None, None),
            (103, UID_ORG_3, 'R7', '令和7年', 2_000_000, 1_500_000, 'https://example.com/103.pdf', 'r103.pdf', 'org103.pdf',
             None, None, None, None, None, None, None, None, None, None, None),
            (104, UID_ORG_4, 'R7', '令和7年', 1_000_000, 800_000, 'https://example.com/104.pdf', 'r104.pdf', 'org104.pdf',
             None, None, None, None, None, None, None, None, None, None, None),
        ],
    )
    conn.executemany(
        'INSERT INTO income_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [
            ('101-07-1', 101, UID_INDIV_OVER1M, '個人', '高橋 一郎', '東京都', '会社役員', '役員', 600_000, 0, 'r101.pdf', 'org101.pdf'),
            ('102-07-2', 102, UID_INDIV_OVER1M, '個人', '高橋 一郎', '東京都', '会社役員', '役員', 500_000, 0, 'r102.pdf', 'org102.pdf'),
            ('101-07-3', 101, UID_INDIV_UNDER1M, '個人', '秘密 太郎', '東京都', '会社員', '会社員', 400_000, 0, 'r101.pdf', 'org101.pdf'),
            ('103-07-4', 103, UID_INDIV_EMPTY, '個人', '匿名 花子', '', '', '', 200_000, 0, 'r103.pdf', 'org103.pdf'),
            ('101-07-5', 101, UID_CORP_FUNDER, '法人その他の団体', '株式会社テスト商事', '東京都', '', '', 2_000_000, 0, 'r101.pdf', 'org101.pdf'),
            ('101-07-6', 101, UID_POLORG_FUNDER, '政治団体', 'テスト後援会', '東京都', '', '', 1_500_000, 0, 'r101.pdf', 'org101.pdf'),
        ],
    )
    conn.executemany(
        '''INSERT INTO expense_lines(
            line_uid, report_uid, expense_group, category, payee_name, payee_prefecture,
            recipient_type, recipient_org_unique_entity_id, payee_unique_entity_id,
            is_other_aggregate, amount, source_pdf_name, org_source_pdf_name
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        [
            ('101-15-1', 101, '政治活動費', '寄附・交付金', '株式会社印刷センター', '東京都', '法人その他の団体', '', UID_CORP_PRINT, 0, 500_000, 'r101.pdf', 'org101.pdf'),
            ('101-14-2', 101, '経常経費', '事務所費', '株式会社印刷センター', '東京都', '法人その他の団体', '', UID_CORP_PRINT, 0, 300_000, 'r101.pdf', 'org101.pdf'),
            ('102-15-3', 102, '政治活動費', '組織活動費', '大阪印刷株式会社', '大阪府', '法人その他の団体', '', UID_CORP_OSAKA, 0, 450_000, 'r102.pdf', 'org102.pdf'),
            ('101-15-4', 101, '政治活動費', '寄附・交付金', '受取政治団体X', '東京都', '政治団体', '', UID_EXTORG_X, 0, 800_000, 'r101.pdf', 'org101.pdf'),
            ('101-15-5', 101, '政治活動費', '組織活動費', '個人 講師', '東京都', '個人', '', UID_INDIV_PAYEE, 0, 120_000, 'r101.pdf', 'org101.pdf'),
        ],
    )
    conn.commit()
    return conn


class ExportFromGiinTest(unittest.TestCase):
    def setUp(self):
        self.conn = _create_mock_giin_db()
        self.meta, self.nodes, self.edges = export_from_giin.build_graph_for_year(
            self.conn, 'R7', anonymize_individuals=True
        )
        self.node_map = {n['node_id']: n for n in self.nodes}

    def tearDown(self):
        self.conn.close()

    def test_all_node_and_edge_ids_match_unified_key_contract(self):
        for nid in self.node_map:
            self.assertTrue(fm_keys.is_valid_node_id(nid), f'Invalid node_id: {nid}')
        for e in self.edges:
            expected_eid = fm_keys.make_edge_id('R7', e['source_id'], e['target_id'], e['edge_type'], e['category'])
            self.assertEqual(e['edge_id'], expected_eid)

    def test_public_mode_anonymizes_all_individuals(self):
        self.assertEqual(self.node_map[UID_INDIV_OVER1M]['label'], '個人（東京都・会社役員）')
        self.assertEqual(self.node_map[UID_INDIV_UNDER1M]['label'], '個人（東京都・会社員）')
        self.assertEqual(self.node_map[UID_INDIV_EMPTY]['label'], '個人（不明・職業未記載）')
        self.assertEqual(self.node_map[UID_INDIV_PAYEE]['label'], '個人（東京都）')

        all_labels = [n['label'] for n in self.nodes]
        for real_name in ('高橋 一郎', '秘密 太郎', '匿名 花子', '個人 講師'):
            self.assertNotIn(real_name, all_labels)

    def test_local_mode_keeps_all_individual_names(self):
        _, local_nodes, _ = export_from_giin.build_graph_for_year(
            self.conn, 'R7', anonymize_individuals=False
        )
        local_map = {n['node_id']: n for n in local_nodes}
        self.assertEqual(local_map[UID_INDIV_OVER1M]['label'], '高橋 一郎')
        self.assertEqual(local_map[UID_INDIV_UNDER1M]['label'], '秘密 太郎')
        self.assertEqual(local_map[UID_INDIV_EMPTY]['label'], '匿名 花子')
        self.assertEqual(local_map[UID_INDIV_PAYEE]['label'], '個人 講師')

    def test_cr_fm_02_three_column_layout(self):
        # Party hubs sit on X = 0.0; Left donors < Center contour < Right recipients
        for nid in (UID_PARTY_JIMIN, UID_PARTY_ISHIN, UID_PARTY_RIKKEN):
            self.assertEqual(self.node_map[nid]['x'], 0.0)

        center_ids = (UID_PARTY_JIMIN, UID_PARTY_ISHIN, UID_ORG_1, UID_POL_10, UID_POLORG_FUNDER, UID_EXTORG_X)
        center_min_x = min(self.node_map[nid]['x'] - self.node_map[nid]['size'] for nid in center_ids)
        center_max_x = max(self.node_map[nid]['x'] + self.node_map[nid]['size'] for nid in center_ids)

        for nid in (UID_CORP_FUNDER, UID_INDIV_OVER1M):
            self.assertLess(self.node_map[nid]['x'], 0.0)
            self.assertLess(self.node_map[nid]['x'], center_min_x)

        for nid in (UID_CORP_PRINT, UID_CORP_OSAKA):
            self.assertGreater(self.node_map[nid]['x'], 0.0)
            self.assertGreater(self.node_map[nid]['x'], center_max_x)

        for nid in (UID_POLORG_FUNDER, UID_EXTORG_X):
            self.assertGreater(self.node_map[nid]['x'], self.node_map[UID_CORP_FUNDER]['x'])
            self.assertLess(self.node_map[nid]['x'], self.node_map[UID_CORP_PRINT]['x'])

    def test_cr_fm_03_party_vertical_lane_order(self):
        self.assertGreater(self.node_map[UID_PARTY_JIMIN]['y'], self.node_map[UID_PARTY_ISHIN]['y'])
        self.assertGreater(self.node_map[UID_PARTY_ISHIN]['y'], self.node_map[UID_PARTY_RIKKEN]['y'])
        self.assertNotIn(UID_PARTY_IND, self.node_map)
        self.assertGreater(self.node_map[UID_PARTY_RIKKEN]['y'], self.node_map[UID_ORG_4]['y'])

    def test_cr_fm_04_no_exact_node_overlaps(self):
        coords = [(n['x'], n['y']) for n in self.nodes]
        self.assertEqual(len(coords), len(set(coords)))

    def test_cr_fm_05_expense_categories_preserved(self):
        print_edges = [
            e for e in self.edges
            if e['edge_type'] == 'expense' and e['target_id'] == UID_CORP_PRINT
        ]
        cats = {e['category'] for e in print_edges}
        self.assertEqual(cats, {'政治活動費/寄附・交付金', '経常経費/事務所費'})

    def test_resolve_giin_dir_priority(self):
        expected_sibling = os.path.abspath(os.path.join(os.path.dirname(export_from_giin.BASE_DIR), 'Giin'))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(export_from_giin.resolve_giin_dir(), expected_sibling)

        with tempfile.TemporaryDirectory() as env_dir, tempfile.TemporaryDirectory() as arg_dir:
            with mock.patch.dict(os.environ, {'GIIN_DIR': env_dir}, clear=False):
                self.assertEqual(export_from_giin.resolve_giin_dir(), os.path.abspath(env_dir))
                self.assertEqual(export_from_giin.resolve_giin_dir(arg_dir), os.path.abspath(arg_dir))

    def test_resolve_public_db_path_and_load_party_colors_from_db(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with mock.patch.dict(os.environ, {'GIIN_DIR': tmpdir}, clear=False):
                db_path = export_from_giin.resolve_public_db_path()
                self.assertEqual(db_path, os.path.join(os.path.abspath(tmpdir), 'data', 'political_funds_public.db'))

            conn = sqlite3.connect(':memory:')
            conn.row_factory = sqlite3.Row
            try:
                _init_ssot_public_schema(conn)
                conn.executemany(
                    'INSERT INTO parties VALUES (?, ?, ?, ?)',
                    [
                        (UID_PARTY_JIMIN, '自民', '自由民主党', '#112233'),
                        (UID_PARTY_RIKKEN, '立憲', '立憲民主党', '#445566'),
                    ],
                )
                colors = export_from_giin.load_party_colors_from_db(conn)
                self.assertEqual(colors.get('自民'), '#112233')
                self.assertEqual(colors.get('自由民主党'), '#112233')
                self.assertEqual(colors.get('立憲'), '#445566')
                self.assertEqual(colors.get('立憲民主党'), '#445566')
            finally:
                conn.close()

    def test_write_static_snapshots_excludes_other_and_anonymizes_public(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            other_in_id = fm_keys.make_node_id(UID_ORG_1, 'other_in')
            other_out_id = fm_keys.make_node_id(UID_ORG_1, 'other_out')
            nodes_with_other = list(self.nodes) + [
                {
                    **self.nodes[0],
                    'node_id': other_in_id,
                    'node_type': 'other_income',
                    'label': 'その他の収入 (test)',
                    'lod_tier': 2,
                },
                {
                    **self.nodes[0],
                    'node_id': other_out_id,
                    'node_type': 'other_expense',
                    'label': 'その他の支出 (test)',
                    'lod_tier': 2,
                },
            ]
            edges_with_other = list(self.edges) + [
                {
                    **self.edges[0],
                    'edge_id': fm_keys.make_edge_id('R7', other_in_id, UID_ORG_1, 'income', 'その他の収入'),
                    'source_id': other_in_id,
                    'target_id': UID_ORG_1,
                    'lod_tier': 2,
                },
                {
                    **self.edges[0],
                    'edge_id': fm_keys.make_edge_id('R7', UID_ORG_1, other_out_id, 'expense', 'その他の支出'),
                    'source_id': UID_ORG_1,
                    'target_id': other_out_id,
                    'lod_tier': 2,
                },
            ]
            export_from_giin.write_static_snapshots(
                [self.meta],
                nodes_with_other,
                edges_with_other,
                static_dir=tmpdir,
                target='public',
                anonymize_individuals=True,
            )

            expected_files = {
                'meta.json',
                'overview_R7.json',
                'search_index_R7.json',
                'tiles_R7_index.json',
                'manifest.json',
            }
            top_json = {fn for fn in os.listdir(tmpdir) if fn.endswith('.json')}
            self.assertEqual(top_json, expected_files)

            with open(os.path.join(tmpdir, 'manifest.json'), 'r', encoding='utf-8') as f:
                manifest = json.load(f)
            self.assertEqual(manifest['target'], 'public')
            self.assertTrue(manifest['anonymize_individuals'])
            self.assertEqual(manifest['architecture'], 'hybrid-tiles-compact-d1')

            with open(os.path.join(tmpdir, 'meta.json'), 'r', encoding='utf-8') as f:
                meta_json = json.load(f)
            self.assertEqual(len(meta_json['years']), 1)
            self.assertGreaterEqual(len(meta_json['parties']), 1)

            with open(os.path.join(tmpdir, 'overview_R7.json'), 'r', encoding='utf-8') as f:
                ov_json = json.load(f)
            self.assertIn('report_uid', ov_json['node_cols'])
            self.assertIn('report_uid', ov_json['edge_cols'])

            with open(os.path.join(tmpdir, 'tiles_R7_index.json'), 'r', encoding='utf-8') as f:
                tidx = json.load(f)
            self.assertEqual(tidx['fiscal_year'], 'R7')
            self.assertEqual([lv['z'] for lv in tidx['levels']], [1, 2])

            tile_rel_files = [
                f for lv in tidx['levels'] for t in lv['tiles'] for f in t['files']
            ]
            self.assertGreaterEqual(len(tile_rel_files), 1)
            for rel in ['overview_R7.json', *tile_rel_files]:
                fp = os.path.join(tmpdir, *rel.split('/'))
                self.assertTrue(os.path.isfile(fp), f'Missing static asset {rel}')
                with open(fp, 'r', encoding='utf-8') as f:
                    gjson = json.load(f)
                nid_idx = gjson['node_cols'].index('node_id')
                ntype_idx = gjson['node_cols'].index('node_type')
                lbl_idx = gjson['node_cols'].index('label')
                src_idx = gjson['edge_cols'].index('source_id')
                tgt_idx = gjson['edge_cols'].index('target_id')
                for row in gjson['nodes']:
                    self.assertNotIn(row[ntype_idx], ('other_income', 'other_expense'))
                    self.assertNotIn('#other_', row[nid_idx])
                    for real_name in ('高橋 一郎', '秘密 太郎', '匿名 花子', '個人 講師'):
                        self.assertNotEqual(row[lbl_idx], real_name)
                for row in gjson['edges']:
                    self.assertFalse(row[src_idx].endswith('#other_in'))
                    self.assertFalse(row[tgt_idx].endswith('#other_out'))

            # verify_public_assets_dir accepts valid anonymized snapshot
            v_res = verify_public_assets.verify_public_assets_dir(tmpdir)
            self.assertEqual(v_res['target'], 'public')

    def test_write_static_snapshots_chunks_oversized_tiles_and_overview(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            budget = 1100
            export_from_giin.write_static_snapshots(
                [self.meta],
                self.nodes,
                self.edges,
                static_dir=tmpdir,
                target='public',
                anonymize_individuals=True,
                max_chunk_bytes=budget,
            )

            expected_ov_nodes = [
                n['node_id']
                for n in self.nodes
                if n.get('node_type') not in ('other_income', 'other_expense') and int(n.get('lod_tier') or 3) == 1
            ]
            expected_ov_edges = [
                e['edge_id']
                for e in self.edges
                if not str(e.get('source_id') or '').endswith('#other_in')
                and not str(e.get('target_id') or '').endswith('#other_out')
                and int(e.get('lod_tier') or 3) == 1
            ]
            with open(os.path.join(tmpdir, 'overview_R7.json'), 'r', encoding='utf-8') as f:
                ov_manifest = json.load(f)
            self.assertIn('chunks', ov_manifest)
            self.assertGreater(len(ov_manifest['chunks']), 1)

            reconstructed_nodes = []
            reconstructed_edges = []
            for fn in ov_manifest['chunks']:
                chunk_path = os.path.join(tmpdir, fn)
                self.assertTrue(os.path.exists(chunk_path))
                self.assertLessEqual(os.path.getsize(chunk_path), budget)
                with open(chunk_path, 'r', encoding='utf-8') as f:
                    part = json.load(f)
                nid_idx = part['node_cols'].index('node_id')
                eid_idx = part['edge_cols'].index('edge_id')
                reconstructed_nodes.extend(row[nid_idx] for row in part['nodes'])
                reconstructed_edges.extend(row[eid_idx] for row in part['edges'])
            self.assertEqual(set(reconstructed_nodes), set(expected_ov_nodes))
            self.assertEqual(set(reconstructed_edges), set(expected_ov_edges))

            with open(os.path.join(tmpdir, 'tiles_R7_index.json'), 'r', encoding='utf-8') as f:
                tidx = json.load(f)
            for lv in tidx['levels']:
                for tile in lv['tiles']:
                    for rel in tile['files']:
                        fp = os.path.join(tmpdir, *rel.split('/'))
                        self.assertTrue(os.path.isfile(fp))
                        self.assertLessEqual(os.path.getsize(fp), budget)

    def test_external_donors_do_not_inherit_recipient_party(self):
        self.assertEqual(self.node_map[UID_CORP_FUNDER]['party_name'], '')
        self.assertEqual(self.node_map[UID_POLORG_FUNDER]['party_name'], '')
        self.assertEqual(self.node_map[UID_INDIV_OVER1M]['party_name'], '')
        self.assertEqual(self.node_map[UID_ORG_1]['party_name'], '自民')
        self.assertEqual(self.node_map[UID_POL_10]['party_name'], '自民')
        self.assertEqual(self.node_map[UID_PARTY_JIMIN]['party_name'], '自民')

    def test_single_edge_donors_and_recipients_placed_outer(self):
        single_donor = self.node_map[UID_CORP_FUNDER]
        multi_donor = self.node_map[UID_INDIV_OVER1M]
        self.assertLess(single_donor['x'], multi_donor['x'])
        self.assertLess(multi_donor['x'], 0.0)

        lower_rec = self.node_map[UID_CORP_OSAKA]
        higher_rec = self.node_map[UID_CORP_PRINT]
        self.assertGreater(higher_rec['x'], 0.0)
        self.assertLess(higher_rec['x'], lower_rec['x'])

    def test_merged_right_band_orders_by_income_then_edge_count(self):
        conn = _create_mock_giin_db()
        try:
            u_h1 = 'U000000000210'
            u_mm = 'U000000000211'
            u_ms = 'U000000000212'
            u_l1 = 'U000000000213'
            conn.executemany(
                'INSERT INTO entities VALUES (?, ?, ?, ?, ?)',
                [
                    (u_h1, 'unidentified_corp', '高額1本株式会社', '東京都', ''),
                    (u_mm, 'unidentified_corp', '中額複数株式会社', '東京都', ''),
                    (u_ms, 'unidentified_corp', '中額単発株式会社', '東京都', ''),
                    (u_l1, 'unidentified_corp', '少額1本株式会社', '東京都', ''),
                ],
            )
            conn.executemany(
                '''INSERT INTO expense_lines(
                    line_uid, report_uid, expense_group, category, payee_name, payee_prefecture,
                    recipient_type, recipient_org_unique_entity_id, payee_unique_entity_id,
                    is_other_aggregate, amount, source_pdf_name, org_source_pdf_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                [
                    ('101-15-10', 101, '政治活動費', '組織活動費', '高額1本株式会社', '東京都', '法人その他の団体', '', u_h1, 0, 5_000_000, 'r101.pdf', 'org101.pdf'),
                    ('101-15-11', 101, '政治活動費', '組織活動費', '中額複数株式会社', '東京都', '法人その他の団体', '', u_mm, 0, 200_000, 'r101.pdf', 'org101.pdf'),
                    ('102-15-12', 102, '政治活動費', '組織活動費', '中額複数株式会社', '東京都', '法人その他の団体', '', u_mm, 0, 200_000, 'r102.pdf', 'org102.pdf'),
                    ('103-15-13', 103, '政治活動費', '組織活動費', '中額複数株式会社', '東京都', '法人その他の団体', '', u_mm, 0, 200_000, 'r103.pdf', 'org103.pdf'),
                    ('101-15-14', 101, '政治活動費', '組織活動費', '中額単発株式会社', '東京都', '法人その他の団体', '', u_ms, 0, 600_000, 'r101.pdf', 'org101.pdf'),
                    ('101-15-15', 101, '政治活動費', '組織活動費', '少額1本株式会社', '東京都', '法人その他の団体', '', u_l1, 0, 50_000, 'r101.pdf', 'org101.pdf'),
                ],
            )
            conn.commit()
            _m, rnodes, _e = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            nmap = {n['node_id']: n for n in rnodes}
            high_1 = nmap[u_h1]
            mid_multi = nmap[u_mm]
            mid_single = nmap[u_ms]
            low_1 = nmap[u_l1]
            for nd in (high_1, mid_multi, mid_single, low_1):
                self.assertGreater(nd['x'], 0.0)
            self.assertLess(high_1['x'], mid_multi['x'])
            self.assertLess(mid_multi['x'], mid_single['x'])
            self.assertLess(mid_single['x'], low_1['x'])
        finally:
            conn.close()

    def test_no_four_plus_overlaps_on_dense_tier12_cluster(self):
        dense_conn = _create_mock_giin_db()
        try:
            for k in range(100, 125):
                uid = f'U{k:012d}'
                dense_conn.execute(
                    'INSERT INTO entities VALUES (?, ?, ?, ?, ?)',
                    (uid, 'unidentified_corp', f'密集商事{k}株式会社', '東京都', ''),
                )
                dense_conn.execute(
                    'INSERT INTO income_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (f'101-07-{k}', 101, uid, '法人その他の団体', f'密集商事{k}株式会社', '東京都', '', '', 1_200_000, 0, 'r101.pdf', 'org101.pdf'),
                )
            dense_conn.commit()
            _m, dense_nodes, _e = export_from_giin.build_graph_for_year(dense_conn, 'R7', anonymize_individuals=True)
            t12 = [n for n in dense_nodes if int(n['lod_tier']) in (1, 2)]
            for i, ni in enumerate(t12):
                ov = 0
                for j, nj in enumerate(t12):
                    if i == j:
                        continue
                    dx = ni['x'] - nj['x']
                    dy = ni['y'] - nj['y']
                    rsum = float(ni['size']) + float(nj['size'])
                    if dx * dx + dy * dy < rsum * rsum:
                        ov += 1
                self.assertEqual(ov, 0, f"Node {ni['node_id']} still overlaps {ov} Tier 1-2 neighbors")
            # Ensure radial spread without vertical X-wall clustering among the 25 equal-amount donors
            dense_xs = [round(n['x'], 1) for n in dense_nodes if n['node_id'].startswith('U0000000001')]
            self.assertEqual(len(dense_xs), 25)
            self.assertGreater(len(set(dense_xs)), 10)
        finally:
            dense_conn.close()

    def test_party_branch_orgs_stay_in_own_party_disc(self):
        conn = _create_mock_giin_db()
        try:
            u_jimin_ext = 'D000000004218'
            u_jimin_org_crosspol = 'D000000004219'
            conn.executemany(
                'INSERT INTO entities VALUES (?, ?, ?, ?, ?)',
                [
                    (u_jimin_ext, 'political_org', '自由民主党大阪府第二選挙区支', '大阪府', ''),
                    (u_jimin_org_crosspol, 'political_org', '自由民主党大阪クロス支部', '大阪府', ''),
                ],
            )
            conn.execute(
                'INSERT INTO organizations VALUES (?, ?, ?, ?, ?, ?)',
                (u_jimin_org_crosspol, '自由民主党大阪クロス支部', '政党の支部', '27', 'o5.pdf', 'o5.pdf'),
            )
            conn.execute(
                'INSERT INTO org_party_links VALUES (?, ?, ?)',
                (u_jimin_org_crosspol, UID_PARTY_JIMIN, 0),
            )
            # Link the 自民 branch to a 立憲 politician to simulate cross-party politician linkage
            conn.execute(
                'INSERT INTO org_politician_links VALUES (?, ?, ?)',
                (u_jimin_org_crosspol, UID_POL_30, 'R7'),
            )
            conn.execute(
                '''INSERT INTO reports(
                    report_uid, org_unique_entity_id, fiscal_year, fiscal_year_label,
                    income_current_year, total_expense, pdf_url, source_pdf_name, org_source_pdf_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (105, u_jimin_org_crosspol, 'R7', '令和7年', 500_000, 300_000, '', 'r105.pdf', 'r105.pdf'),
            )
            # Transact u_jimin_ext ONLY with unaffiliated UID_ORG_4 (report 104)
            conn.execute(
                'INSERT INTO income_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                ('104-07-9', 104, u_jimin_ext, '政治団体', '自由民主党大阪府第二選挙区支', '大阪府', '', '', 500_000, 0, 'r104.pdf', 'org104.pdf'),
            )
            conn.commit()
            _m, nodes, _e = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            nmap = {n['node_id']: n for n in nodes}

            jimin_y = nmap[UID_PARTY_JIMIN]['y']
            rikken_y = nmap[UID_PARTY_RIKKEN]['y']
            org4_y = nmap[UID_ORG_4]['y']

            self.assertLess(abs(nmap[u_jimin_ext]['y'] - jimin_y), abs(nmap[u_jimin_ext]['y'] - org4_y))
            self.assertLess(abs(nmap[u_jimin_org_crosspol]['y'] - jimin_y), abs(nmap[u_jimin_org_crosspol]['y'] - rikken_y))
        finally:
            conn.close()

    def test_unaffiliated_org_donating_to_party_or_branch_anchors_near_party(self):
        conn = _create_mock_giin_db()
        try:
            u_jimin_branch = 'D000000004300'
            u_dentist = 'D000000016745'
            u_pure_unaffil = 'D000000016799'
            conn.executemany(
                'INSERT INTO entities VALUES (?, ?, ?, ?, ?)',
                [
                    (u_jimin_branch, 'political_org', '自由民主党テスト選挙区支部', '東京都', ''),
                    (u_dentist, 'political_org', '日本歯科医師連盟', '東京都', ''),
                    (u_pure_unaffil, 'political_org', '完全無所属テスト団体', '東京都', ''),
                ],
            )
            conn.executemany(
                'INSERT INTO organizations VALUES (?, ?, ?, ?, ?, ?)',
                [
                    (u_jimin_branch, '自由民主党テスト選挙区支部', '政党の支部', '13', 'br.pdf', 'br.pdf'),
                    (u_dentist, '日本歯科医師連盟', 'その他の政治団体', '00', 'dent.pdf', 'dent.pdf'),
                    (u_pure_unaffil, '完全無所属テスト団体', 'その他の政治団体', '13', 'pure.pdf', 'pure.pdf'),
                ],
            )
            conn.execute(
                'INSERT INTO org_party_links VALUES (?, ?, ?)',
                (u_jimin_branch, UID_PARTY_JIMIN, 0),
            )
            conn.executemany(
                '''INSERT INTO reports(
                    report_uid, org_unique_entity_id, fiscal_year, fiscal_year_label,
                    income_current_year, total_expense, pdf_url, source_pdf_name, org_source_pdf_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                [
                    (205, u_jimin_branch, 'R7', '令和7年', 1_000_000, 500_000, '', 'br.pdf', 'br.pdf'),
                    (206, u_dentist, 'R7', '令和7年', 2_000_000, 1_000_000, '', 'dent.pdf', 'dent.pdf'),
                    (207, u_pure_unaffil, 'R7', '令和7年', 1_500_000, 500_000, '', 'pure.pdf', 'pure.pdf'),
                ],
            )
            # 日本歯科医師連盟 donates to 自民 party branch via income_lines (no org_party_links / no org_politician_links)
            conn.execute(
                'INSERT INTO income_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                ('205-07-1', 205, u_dentist, '政治団体', '日本歯科医師連盟', '東京都', '', '', 1_000_000, 0, 'br.pdf', 'br.pdf'),
            )
            conn.commit()
            _m, nodes, _e = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            nmap = {n['node_id']: n for n in nodes}

            # Neutral party_name & color are preserved
            self.assertEqual(nmap[u_dentist]['party_name'], '')
            self.assertEqual(nmap[u_dentist]['color'], '#64748B')
            # Positioned near 自民 hub instead of the unaffiliated cluster
            jimin_y = nmap[UID_PARTY_JIMIN]['y']
            pure_y = nmap[u_pure_unaffil]['y']
            self.assertLess(abs(nmap[u_dentist]['y'] - jimin_y), abs(nmap[u_dentist]['y'] - pure_y))
        finally:
            conn.close()

    def test_tier3_left_right_scale_distance_by_abs_amount_and_disperse(self):
        conn = _create_mock_giin_db()
        try:
            u_left_hi = 'P000000000801'
            u_left_lo = 'P000000000802'
            u_right_hi = 'U000000000803'
            u_right_lo = 'U000000000804'
            # Add 25 small Tier 3 individual donors to verify non-bunching dispersion
            t3_small_uids = [f'P0000000009{i:02d}' for i in range(25)]
            ent_rows = [
                (u_left_hi, 'individual', '大口個人A', '東京都', '会社役員'),
                (u_left_lo, 'individual', '少額個人B', '東京都', '会社員'),
                (u_right_hi, 'unidentified_corp', '大口支払先株式会社', '東京都', ''),
                (u_right_lo, 'unidentified_corp', '少額支払先株式会社', '東京都', ''),
            ] + [(uid, 'individual', f'分散個人{i}', '東京都', '会社員') for i, uid in enumerate(t3_small_uids)]
            conn.executemany('INSERT INTO entities VALUES (?, ?, ?, ?, ?)', ent_rows)

            inc_rows = [
                ('101-07-801', 101, u_left_hi, '個人', '大口個人A', '東京都', '会社役員', '役員', 400_000, 0, 'r101.pdf', 'org101.pdf'),
                ('101-07-802', 101, u_left_lo, '個人', '少額個人B', '東京都', '会社員', '会社員', 50_000, 0, 'r101.pdf', 'org101.pdf'),
            ] + [
                (f'101-07-9{i:02d}', 101, uid, '個人', f'分散個人{i}', '東京都', '会社員', '会社員', 60_000, 0, 'r101.pdf', 'org101.pdf')
                for i, uid in enumerate(t3_small_uids)
            ]
            conn.executemany('INSERT INTO income_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', inc_rows)

            conn.executemany(
                '''INSERT INTO expense_lines(
                    line_uid, report_uid, expense_group, category, payee_name, payee_prefecture,
                    recipient_type, recipient_org_unique_entity_id, payee_unique_entity_id,
                    is_other_aggregate, amount, source_pdf_name, org_source_pdf_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                [
                    ('101-15-803', 101, '政治活動費', '組織活動費', '大口支払先株式会社', '東京都', '法人その他の団体', '', u_right_hi, 0, 95_000, 'r101.pdf', 'org101.pdf'),
                    ('101-15-804', 101, '政治活動費', '組織活動費', '少額支払先株式会社', '東京都', '法人その他の団体', '', u_right_lo, 0, 15_000, 'r101.pdf', 'org101.pdf'),
                ],
            )
            conn.commit()
            _m, nodes, _e = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            nmap = {n['node_id']: n for n in nodes}

            # All 4 comparison nodes are Tier 3 (<1M) and scale distance from Center by absolute amount
            self.assertEqual(nmap[u_left_hi]['lod_tier'], 3)
            self.assertEqual(nmap[u_left_lo]['lod_tier'], 3)
            self.assertEqual(nmap[u_right_hi]['lod_tier'], 3)
            self.assertEqual(nmap[u_right_lo]['lod_tier'], 3)

            # Higher absolute amount stays closer to Center (0) on both Left and Right
            self.assertGreater(nmap[u_left_hi]['x'], nmap[u_left_lo]['x'])
            self.assertLess(nmap[u_left_hi]['x'], 0.0)
            self.assertLess(nmap[u_right_hi]['x'], nmap[u_right_lo]['x'])
            self.assertGreater(nmap[u_right_hi]['x'], 0.0)

            # 25 identical-amount Tier 3 individuals disperse across distinct coordinates instead of piling up
            coords = {(round(nmap[uid]['x'], 1), round(nmap[uid]['y'], 1)) for uid in t3_small_uids}
            self.assertGreaterEqual(len(coords), 20)
        finally:
            conn.close()


def _create_entity_unified_db() -> sqlite3.Connection:
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    _init_ssot_public_schema(conn)

    conn.executemany('INSERT INTO prefectures VALUES (?, ?)', [('13', '東京都'), ('27', '大阪府')])
    conn.executemany(
        'INSERT INTO parties VALUES (?, ?, ?, ?)',
        [(UID_PARTY_JIMIN, '自民', '自由民主党', '#D32F2F'), (UID_PARTY_ISHIN, '維新', '日本維新の会', '#6FBA2C')],
    )
    conn.executemany(
        'INSERT INTO entities VALUES (?, ?, ?, ?, ?)',
        [
            (UID_PARTY_JIMIN, 'party', '自民', '', ''),
            (UID_PARTY_ISHIN, 'party', '維新', '', ''),
            (UID_CORP_VALID, 'corporation', 'テスト商事株式会社', '東京都', ''),
            (UID_ORG_1, 'political_org', '甲政治団体', '東京都', ''),
            (UID_ORG_2, 'political_org', '乙政治団体', '大阪府', ''),
            (UID_ORG_3, 'political_org', '丙政治団体', '東京都', ''),
            (UID_INDIV_99, 'individual', '山田 実名', '東京都', '弁護士'),
        ],
    )
    conn.execute(
        "INSERT INTO unique_entity_redirects VALUES (?, ?, 'corp_promotion', '2026-12-12T00:00:00Z')",
        (UID_CORP_OLD, UID_CORP_VALID),
    )
    conn.executemany(
        'INSERT INTO organizations VALUES (?, ?, ?, ?, ?, ?)',
        [
            (UID_ORG_1, '甲政治団体', '国会議員関係政治団体', '13', 'o1.pdf', 'o1.pdf'),
            (UID_ORG_2, '乙政治団体', '政党の支部', '27', 'o2.pdf', 'o2.pdf'),
            (UID_ORG_3, '丙政治団体', 'その他の政治団体', '13', 'o3.pdf', 'o3.pdf'),
        ],
    )
    conn.executemany(
        'INSERT INTO org_party_links VALUES (?, ?, ?)',
        [(UID_ORG_1, UID_PARTY_JIMIN, 0), (UID_ORG_2, UID_PARTY_ISHIN, 0), (UID_ORG_3, UID_PARTY_JIMIN, 0)],
    )
    conn.executemany(
        '''INSERT INTO reports(
            report_uid, org_unique_entity_id, fiscal_year, fiscal_year_label,
            income_current_year, total_expense, pdf_url, source_pdf_name, org_source_pdf_name,
            dues_amount, donation_individual, donation_corp, donation_political_org,
            donation_anonymous, business_income_total, loan_income_total,
            grant_income_total, other_income_total, ordinary_expense_total, political_expense_total
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        [
            (101, UID_ORG_1, 'R7', '令和7年', 2_000_000, 1_000_000, '', 'r1.pdf', 'r1.pdf',
             0, 500_000, 1_000_000, 500_000, 0, 0, None, 0, 0, 400_000, 600_000),
            (102, UID_ORG_2, 'R7', '令和7年', 1_000_000, 500_000, '', 'r2.pdf', 'r2.pdf',
             None, None, None, None, None, None, None, None, None, None, None),
            (103, UID_ORG_3, 'R7', '令和7年', 500_000, 400_000, '', 'r3.pdf', 'r3.pdf',
             None, None, None, None, None, None, None, None, None, None, None),
        ],
    )
    conn.executemany(
        'INSERT INTO income_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [
            ('101-07-1', 101, UID_CORP_OLD, '法人その他の団体', 'テスト商事(株)', '東京都', '', '', 1_000_000, 0, 'r1.pdf', 'r1.pdf'),
            ('101-07-2', 101, UID_ORG_2, '政治団体', '乙政治団体', '大阪府', '', '', 500_000, 0, 'r1.pdf', 'r1.pdf'),
            ('101-07-3', 101, UID_INDIV_99, '個人', '山田 実名', '東京都', '弁護士', '専門職', 500_000, 0, 'r1.pdf', 'r1.pdf'),
        ],
    )
    conn.executemany(
        '''INSERT INTO expense_lines(
            line_uid, report_uid, expense_group, category, payee_name, payee_prefecture,
            recipient_type, recipient_org_unique_entity_id, payee_unique_entity_id,
            is_other_aggregate, amount, source_pdf_name, org_source_pdf_name
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        [
            ('102-14-1', 102, '経常経費', '事務所費', 'テスト商事株式会社', '東京都', '法人その他の団体', '', UID_CORP_VALID, 0, 400_000, 'r2.pdf', 'r2.pdf'),
            ('101-15-2', 101, '政治活動費', '調査研究費', '山田 実名', '東京都', '個人', '', UID_INDIV_99, 0, 600_000, 'r1.pdf', 'r1.pdf'),
            ('101-14-3', 101, '経常経費', '人件費', 'その他の人件費', '', 'その他集約', '', '', 1, 400_000, 'r1.pdf', 'r1.pdf'),
            ('103-15-4', 103, '政治活動費', '寄附・交付金', '乙政治団体', '大阪府', '政治団体', '', UID_ORG_2, 0, 300_000, 'r3.pdf', 'r3.pdf'),
        ],
    )
    conn.commit()
    return conn


class EntityIdUnificationTest(unittest.TestCase):
    def setUp(self):
        self.conn = _create_entity_unified_db()

    def tearDown(self):
        self.conn.close()

    def test_entity_id_unifies_dual_role_corporation_across_income_and_expense(self):
        _meta, nodes, edges = export_from_giin.build_graph_for_year(self.conn, 'R7', anonymize_individuals=True)
        nmap = {n['node_id']: n for n in nodes}
        self.assertIn(UID_CORP_VALID, nmap)
        self.assertNotIn(UID_CORP_OLD, nmap)
        corp = nmap[UID_CORP_VALID]
        self.assertEqual(corp['label'], 'テスト商事株式会社')
        self.assertEqual(corp['total_out'], 1_000_000)
        self.assertEqual(corp['total_in'], 400_000)
        self.assertEqual(corp['total_volume'], 1_400_000)
        # Dual-role corporation with total_out (1,000,000) >= total_in (400,000) goes to Left, not Center
        self.assertLess(corp['x'], 0.0)
        self.assertLess(corp['x'], min(nmap[UID_ORG_1]['x'], nmap[UID_ORG_2]['x'], nmap[UID_ORG_3]['x']))
        self.assertTrue(any(e['source_id'] == UID_CORP_VALID and e['target_id'] == UID_ORG_1 for e in edges))
        self.assertTrue(any(e['source_id'] == UID_ORG_2 and e['target_id'] == UID_CORP_VALID for e in edges))

    def test_entity_id_links_income_and_expense_to_active_org_directly(self):
        _meta, nodes, edges = export_from_giin.build_graph_for_year(self.conn, 'R7', anonymize_individuals=True)
        nmap = {n['node_id']: n for n in nodes}
        self.assertEqual(nmap[UID_ORG_2]['total_in'], 1_000_000)
        self.assertEqual(nmap[UID_ORG_2]['total_out'], 500_000)
        self.assertTrue(any(e['edge_type'] == 'income' and e['source_id'] == UID_ORG_2 and e['target_id'] == UID_ORG_1 for e in edges))
        self.assertTrue(any(e['edge_type'] == 'expense' and e['source_id'] == UID_ORG_3 and e['target_id'] == UID_ORG_2 for e in edges))

    def test_entity_id_unifies_individual_safely_in_public_and_local_modes(self):
        _m_pub, pub_nodes, _e_pub = export_from_giin.build_graph_for_year(self.conn, 'R7', anonymize_individuals=True)
        pub_map = {n['node_id']: n for n in pub_nodes}
        self.assertIn(UID_INDIV_99, pub_map)
        self.assertEqual(pub_map[UID_INDIV_99]['total_out'], 500_000)
        self.assertEqual(pub_map[UID_INDIV_99]['total_in'], 600_000)
        # Dual-role individual with total_in (600,000) > total_out (500,000) goes to Right, not Center
        self.assertGreater(pub_map[UID_INDIV_99]['x'], 0.0)
        self.assertGreater(
            pub_map[UID_INDIV_99]['x'],
            max(pub_map[UID_ORG_1]['x'], pub_map[UID_ORG_2]['x'], pub_map[UID_ORG_3]['x']),
        )
        self.assertEqual(pub_map[UID_INDIV_99]['label'], '個人（東京都・弁護士）')
        self.assertNotIn('山田 実名', [n['label'] for n in pub_nodes])

        _m_loc, loc_nodes, _e_loc = export_from_giin.build_graph_for_year(self.conn, 'R7', anonymize_individuals=False)
        loc_map = {n['node_id']: n for n in loc_nodes}
        self.assertEqual(loc_map[UID_INDIV_99]['label'], '山田 実名')

    def test_is_other_aggregate_excluded_from_itemized_exp_for_d1_other_out(self):
        meta, nodes, edges = export_from_giin.build_graph_for_year(self.conn, 'R7', anonymize_individuals=True)
        nmap = {n['node_id']: n for n in nodes}
        oex_id = fm_keys.make_node_id(UID_ORG_1, 'other_out')
        self.assertIn(oex_id, nmap)
        self.assertEqual(nmap[oex_id]['total_in'], 400_000)
        self.assertTrue(any(e['source_id'] == UID_ORG_1 and e['target_id'] == oex_id and e['amount'] == 400_000 for e in edges))

        with tempfile.TemporaryDirectory() as tmpd:
            export_from_giin.write_static_snapshots([meta], nodes, edges, static_dir=tmpd, target='public', anonymize_individuals=True)
            with open(os.path.join(tmpd, 'overview_R7.json'), 'r', encoding='utf-8') as f:
                ov = json.load(f)
            nid_idx = ov['node_cols'].index('node_id')
            self.assertNotIn(oex_id, [row[nid_idx] for row in ov['nodes']])
            verify_public_assets.verify_public_assets_dir(tmpd)
            search_pub, bundle_pub = export_from_giin.build_compact_d1_records(nodes, edges, target='public')
            self.assertFalse(any('山田 実名' in r['label'] for r in search_pub))
            self.assertTrue(any(b['node_id'] == UID_ORG_1 for b in bundle_pub))

    def test_org_uses_form2_totals_even_when_itemized_exceeds_summary(self):
        # Update ORG_3 so Form 2 income_current_year < itemized income (0 < 0 or 100k < 250k) and total_expense < itemized expense (150k < 300k)
        self.conn.execute(
            'UPDATE reports SET income_current_year = 100000, total_expense = 150000 WHERE report_uid = 103'
        )
        self.conn.execute(
            "INSERT INTO income_lines VALUES ('103-07-1', 103, ?, '法人その他の団体', 'テスト商事株式会社', '東京都', '', '', 250000, 0, 'r3.pdf', 'r3.pdf')",
            (UID_CORP_VALID,),
        )
        self.conn.commit()
        _meta, nodes, _edges = export_from_giin.build_graph_for_year(self.conn, 'R7', anonymize_individuals=True)
        nmap = {n['node_id']: n for n in nodes}
        self.assertEqual(nmap[UID_ORG_3]['total_in'], 100_000)
        self.assertEqual(nmap[UID_ORG_3]['total_out'], 150_000)
        self.assertNotIn(fm_keys.make_node_id(UID_ORG_3, 'other_in'), nmap)
        self.assertNotIn(fm_keys.make_node_id(UID_ORG_3, 'other_out'), nmap)

    def test_unified_party_and_hq_node_merges_reports_and_uses_own_volume(self):
        uid_hq_old = 'D000000000099'
        uid_hq_old2 = 'D000000000098'
        uid_donor = 'U000000000777'
        self.conn.execute(
            "INSERT INTO entities VALUES (?, 'unidentified_corp', '本部献金株式会社', '東京都', '')",
            (uid_donor,),
        )
        # Merge two HQ reports (like れいわ新選組 + いのちの党) onto UID_PARTY_JIMIN via redirect
        self.conn.executemany(
            "INSERT INTO unique_entity_redirects VALUES (?, ?, 'party_headquarters_merge', '2026-12-19T00:00:00Z')",
            [(uid_hq_old, UID_PARTY_JIMIN), (uid_hq_old2, UID_PARTY_JIMIN)],
        )
        self.conn.execute(
            "INSERT INTO organizations VALUES (?, '自由民主党', '政党', '00', 'hq1.pdf', 'hq1.pdf')",
            (UID_PARTY_JIMIN,),
        )
        self.conn.execute(
            "INSERT INTO org_party_links VALUES (?, ?, 1)",
            (UID_PARTY_JIMIN, UID_PARTY_JIMIN),
        )
        self.conn.executemany(
            '''INSERT INTO reports(
                report_uid, org_unique_entity_id, fiscal_year, fiscal_year_label,
                income_current_year, total_expense, pdf_url, source_pdf_name, org_source_pdf_name,
                dues_amount, donation_individual, donation_corp, donation_political_org,
                donation_anonymous, business_income_total, loan_income_total,
                grant_income_total, other_income_total, ordinary_expense_total, political_expense_total
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            [
                (201, UID_PARTY_JIMIN, 'R7', '令和7年', 10_000_000, 6_000_000, 'https://example.com/hq1.pdf', 'hq1.pdf', 'hq1.pdf',
                 1_000_000, 0, 9_000_000, 0, 0, 0, 0, 0, 0, 2_000_000, 4_000_000),
                (202, UID_PARTY_JIMIN, 'R7', '令和7年', 500_000, 300_000, 'https://example.com/hq2.pdf', 'hq2.pdf', 'hq2.pdf',
                 0, 0, 500_000, 0, 0, 0, 0, 0, 0, 100_000, 200_000),
            ],
        )
        self.conn.execute(
            "INSERT INTO income_lines VALUES ('201-07-1', 201, ?, '法人その他の団体', '本部献金株式会社', '東京都', '', '', 9000000, 0, 'hq1.pdf', 'hq1.pdf')",
            (uid_donor,),
        )
        self.conn.commit()

        _meta, nodes, edges = export_from_giin.build_graph_for_year(self.conn, 'R7', anonymize_individuals=True)
        nmap = {n['node_id']: n for n in nodes}

        # Single unified party node (no separate old HQ nodes)
        self.assertIn(UID_PARTY_JIMIN, nmap)
        self.assertNotIn(uid_hq_old, nmap)
        self.assertNotIn(uid_hq_old2, nmap)
        pnode = nmap[UID_PARTY_JIMIN]
        self.assertEqual(pnode['node_type'], 'party')
        self.assertEqual(pnode['label'], '自由民主党')
        self.assertEqual(pnode['org_category'], '政党')
        self.assertEqual(pnode['source_pdf_name'], 'hq1.pdf')
        self.assertEqual(pnode['source_pdf_url'], 'https://example.com/hq1.pdf')
        # Aggregates both HQ reports (NOT subordinate branches UID_ORG_1 / UID_ORG_3)
        self.assertEqual(pnode['total_in'], 10_500_000)
        self.assertEqual(pnode['total_out'], 6_300_000)
        self.assertEqual(pnode['total_volume'], 16_800_000)
        # Income breakdown sums both reports (dues=1M, corp=9.5M, ordinary=2.1M, political=4.2M)
        self.assertEqual(pnode['_breakdown'][0], 1_000_000)
        self.assertEqual(pnode['_breakdown'][2], 9_500_000)
        self.assertEqual(pnode['_breakdown'][9], 2_100_000)
        self.assertEqual(pnode['_breakdown'][10], 4_200_000)
        # Income edge goes directly to unified party node & donor anchors near party hub Y
        self.assertTrue(any(e['edge_type'] == 'income' and e['source_id'] == uid_donor and e['target_id'] == UID_PARTY_JIMIN for e in edges))
        self.assertAlmostEqual(nmap[uid_donor]['y'], pnode['y'], delta=150.0)
        # No self-loop affiliation edges on party node
        self.assertFalse(any(e['source_id'] == UID_PARTY_JIMIN and e['target_id'] == UID_PARTY_JIMIN for e in edges))
        # D1 bundle includes 11-element breakdown array for unified party node
        _search_rows, bundle_rows = export_from_giin.build_compact_d1_records(nodes, edges, target='local')
        p_bundle = next((b for b in bundle_rows if b['node_id'] == UID_PARTY_JIMIN), None)
        self.assertIsNotNone(p_bundle)
        p_payload = json.loads(p_bundle['bundle_json'])
        self.assertEqual(len(p_payload), 6)
        self.assertEqual(len(p_payload[5]), 11)
        self.assertEqual(p_payload[5][0], 1_000_000)
        self.assertEqual(p_payload[5][2], 9_500_000)


class KeyContractTest(unittest.TestCase):
    def test_keys_module_matches_giin_contract(self):
        giin_dir = export_from_giin.resolve_giin_dir()
        giin_keys_path = os.path.join(giin_dir, 'pipeline', 'keys.py')
        if not os.path.exists(giin_keys_path):
            self.skipTest(f'Giin repo not present at {giin_dir}')

        import importlib.util
        if giin_dir not in sys.path:
            sys.path.insert(0, giin_dir)
        spec = importlib.util.spec_from_file_location('giin_pipeline_keys', giin_keys_path)
        assert spec is not None and spec.loader is not None
        giin_keys = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(giin_keys)

        for label in ('令和7年', '令和元年', '2025年', 'r7'):
            self.assertEqual(fm_keys.fiscal_year_code(label), giin_keys.fiscal_year_code(label))
        for code in ('R7', 'R1'):
            self.assertEqual(fm_keys.fiscal_year_label(code), giin_keys.fiscal_year_label(code))

        samples = [
            (UID_ORG_1, None),
            (UID_ORG_1, 'other_in'),
            (UID_ORG_1, 'other_out'),
            (UID_CORP_VALID, None),
            (UID_POL_10, None),
            (UID_INDIV_99, None),
        ]
        for uid, syn in samples:
            self.assertEqual(fm_keys.make_node_id(uid, syn), giin_keys.make_node_id(uid, syn))

        self.assertEqual(
            fm_keys.make_edge_id('R7', UID_CORP_VALID, UID_ORG_1, 'income', '法人その他の団体'),
            giin_keys.make_edge_id('R7', UID_CORP_VALID, UID_ORG_1, 'income', '法人その他の団体'),
        )
        self.assertEqual(
            fm_keys.make_edge_id('R7', UID_ORG_1, f'{UID_ORG_1}#other_out', 'expense', 'その他の支出'),
            giin_keys.make_edge_id('R7', UID_ORG_1, f'{UID_ORG_1}#other_out', 'expense', 'その他の支出'),
        )


class FailFastGuardsTest(unittest.TestCase):
    def test_load_party_colors_from_db_fails_fast_when_missing_or_empty(self):
        conn = sqlite3.connect(':memory:')
        try:
            conn.execute('CREATE TABLE parties (unique_entity_id TEXT PRIMARY KEY, party_name TEXT)')
            with self.assertRaises(RuntimeError):
                export_from_giin.load_party_colors_from_db(conn)
        finally:
            conn.close()

        conn2 = sqlite3.connect(':memory:')
        try:
            _init_ssot_public_schema(conn2)
            with self.assertRaises(RuntimeError):
                export_from_giin.load_party_colors_from_db(conn2)
        finally:
            conn2.close()

    def test_validate_giin_public_db_schema_fails_fast_on_missing_tables(self):
        conn = sqlite3.connect(':memory:')
        try:
            conn.execute('CREATE TABLE reports (report_uid INTEGER PRIMARY KEY)')
            with self.assertRaises(RuntimeError) as ctx:
                export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            self.assertIn('missing required table', str(ctx.exception))
        finally:
            conn.close()

    def test_seed_d1_fails_fast_on_missing_or_empty_batches_dir(self):
        import subprocess
        seed_script = os.path.join(_SCRIPT_DIR, 'seed_d1.py')
        with tempfile.TemporaryDirectory() as tmpd:
            proc1 = subprocess.run(
                [sys.executable, seed_script, '--batches-dir', os.path.join(tmpd, 'missing')],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
            )
            self.assertNotEqual(proc1.returncode, 0)

            empty_dir = os.path.join(tmpd, 'empty_batches')
            os.makedirs(empty_dir, exist_ok=True)
            with open(os.path.join(empty_dir, 'manifest.json'), 'w', encoding='utf-8') as f:
                json.dump({'target': 'local', 'anonymize_individuals': False}, f)
            proc2 = subprocess.run(
                [sys.executable, seed_script, '--batches-dir', empty_dir],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
            )
            self.assertNotEqual(proc2.returncode, 0)


class SeedD1SplitQuotaTest(unittest.TestCase):
    def test_write_sql_batches_compact_d1_and_sanitizes_local_urls(self):
        self.assertEqual(export_from_giin._safe_http_url('https://www.soumu.go.jp/a.pdf'), 'https://www.soumu.go.jp/a.pdf')
        self.assertEqual(export_from_giin._safe_http_url(r'D:\dev\Giin\Reports\2025\a.pdf'), '')

        conn = _create_entity_unified_db()
        try:
            meta, nodes, edges = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            search_pub, bundle_pub = export_from_giin.build_compact_d1_records(nodes, edges, target='public')
            self.assertFalse(any(r['node_type'] == 'individual' for r in search_pub))
            self.assertTrue(any(r['node_type'] == 'organization' for r in search_pub))
            self.assertTrue(any(b['node_id'] == UID_ORG_1 for b in bundle_pub))

            search_loc, bundle_loc = export_from_giin.build_compact_d1_records(nodes, edges, target='local')
            self.assertGreaterEqual(len(search_loc), len(search_pub))
            self.assertTrue(any(r['node_type'] == 'individual' for r in search_loc))
            self.assertEqual(len(bundle_loc), len(bundle_pub))

            with tempfile.TemporaryDirectory() as tmpd:
                files = export_from_giin.write_sql_batches([meta], search_pub, bundle_pub, tmpd, batch_size=3)
                names = [os.path.basename(p) for p in files]
                self.assertTrue(all(fn.startswith('seed_') and len(fn) == len('seed_00001.sql') for fn in names))
                contents = []
                for p in files:
                    with open(p, 'r', encoding='utf-8') as rf:
                        contents.append(rf.read())
                combined_sql = '\n'.join(contents)
                self.assertIn('INSERT OR REPLACE INTO meta_years', combined_sql)
                self.assertIn('INSERT OR REPLACE INTO node_bundles', combined_sql)
                self.assertIn('INSERT OR REPLACE INTO entity_search', combined_sql)
                self.assertEqual(combined_sql.count('INTO node_bundles'), len(bundle_pub))
                self.assertEqual(combined_sql.count('INTO entity_search'), len(search_pub))
                for line in combined_sql.splitlines():
                    if line.strip():
                        self.assertLess(len(line.encode('utf-8')), 95_000)

                # Apply to real SQLite schema and verify bundle unpacking
                init_path = os.path.join(_BASE_DIR, 'migrations', '0001_init.sql')
                test_db = sqlite3.connect(':memory:')
                with open(init_path, 'r', encoding='utf-8') as sf:
                    test_db.executescript(sf.read())
                test_db.executescript(combined_sql)
                b_raw = test_db.execute(
                    'SELECT bundle_json FROM node_bundles WHERE fiscal_year = ? AND node_id = ?',
                    ('R7', UID_ORG_1),
                ).fetchone()[0]
                unpacked = json.loads(b_raw)
                self.assertEqual(len(unpacked), 6)
                self.assertEqual(unpacked[0][1], UID_ORG_1)
                self.assertEqual(
                    unpacked[5],
                    [0, 500_000, 1_000_000, 500_000, 0, 0, 0, 0, 0, 400_000, 600_000],
                )
                party_raw = test_db.execute(
                    'SELECT bundle_json FROM node_bundles WHERE fiscal_year = ? AND node_id = ?',
                    ('R7', UID_PARTY_JIMIN),
                ).fetchone()[0]
                self.assertEqual(len(json.loads(party_raw)), 5)
                test_db.close()
        finally:
            conn.close()

    def test_breakdown_bundle_and_expense_purpose_with_anonymization(self):
        conn = _create_mock_giin_db()
        try:
            conn.executemany(
                '''INSERT INTO expense_lines(
                    line_uid, report_uid, expense_group, category, purpose, payee_name,
                    payee_prefecture, recipient_type, recipient_org_unique_entity_id,
                    payee_unique_entity_id, is_other_aggregate, amount, source_pdf_name, org_source_pdf_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                [
                    ('102-14-p1', 102, '経常経費', '事務所費', '!!', '大阪印刷株式会社', '大阪府', '法人その他の団体', '', UID_CORP_OSAKA, 0, 200_000, 'r102.pdf', 'org102.pdf'),
                    ('102-14-p2', 102, '経常経費', '事務所費', '家賃', '大阪印刷株式会社', '大阪府', '法人その他の団体', '', UID_CORP_OSAKA, 0, 150_000, 'r102.pdf', 'org102.pdf'),
                    ('102-14-p3', 102, '経常経費', '事務所費', '〃', '大阪印刷株式会社', '大阪府', '法人その他の団体', '', UID_CORP_OSAKA, 0, 150_000, 'r102.pdf', 'org102.pdf'),
                    ('103-15-p1', 103, '政治活動費', 'その他の経費', '借入金返済 (岩田和親様 へ)', '岩田 和親', '東京都', '個人', '', UID_INDIV_UNDER1M, 0, 300_000, 'r103.pdf', 'org103.pdf'),
                    ('103-15-p2', 103, '政治活動費', '組織活動費', '岩田 和親様', '岩田 和親', '東京都', '個人', '', UID_INDIV_OVER1M, 0, 250_000, 'r103.pdf', 'org103.pdf'),
                ],
            )
            conn.commit()
            _meta, _nodes, edges = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            osaka_office = [
                e for e in edges
                if e['edge_type'] == 'expense' and e['source_id'] == UID_ORG_2 and e['target_id'] == UID_CORP_OSAKA and '事務所費' in e['category']
            ]
            self.assertEqual(len(osaka_office), 1)
            self.assertEqual(osaka_office[0]['category'], '経常経費/事務所費（家賃 ほか2件）')
            self.assertEqual(osaka_office[0]['tx_count'], 3)

            indiv_purp_sanitized = [
                e for e in edges
                if e['edge_type'] == 'expense' and e['source_id'] == UID_ORG_3 and e['target_id'] == UID_INDIV_UNDER1M
            ]
            self.assertEqual(len(indiv_purp_sanitized), 1)
            self.assertEqual(indiv_purp_sanitized[0]['category'], '政治活動費/その他の経費（借入金返済）')
            self.assertNotIn('岩田', indiv_purp_sanitized[0]['category'])

            indiv_bare_name = [
                e for e in edges
                if e['edge_type'] == 'expense' and e['source_id'] == UID_ORG_3 and e['target_id'] == UID_INDIV_OVER1M
            ]
            self.assertEqual(len(indiv_bare_name), 1)
            self.assertEqual(indiv_bare_name[0]['category'], '政治活動費/組織活動費')
        finally:
            conn.close()

    def test_seed_d1_splits_across_utc_days_and_resumes_idempotently(self):
        import seed_d1

        self.assertEqual(
            seed_d1.parse_wrangler_json_rows_written(
                'wrangler banner\n[{"results": [], "success": true, "meta": {"rows_written": 1234}}]\n'
            ),
            1234,
        )
        self.assertTrue(seed_d1.is_daily_write_limit_error('Your account has exceeded the daily write limit of 100000'))
        self.assertFalse(seed_d1.is_daily_write_limit_error('UNIQUE constraint failed'))

        with tempfile.TemporaryDirectory() as tmpd:
            with open(os.path.join(tmpd, 'manifest.json'), 'w', encoding='utf-8') as f:
                json.dump({'target': 'public', 'anonymize_individuals': True}, f)
            init_sql = os.path.join(tmpd, '0001_init.sql')
            with open(init_sql, 'w', encoding='utf-8') as f:
                f.write('CREATE TABLE IF NOT EXISTS meta_years(fiscal_year TEXT PRIMARY KEY);\n')

            for b in range(1, 5):
                bf = os.path.join(tmpd, f'seed_{b:05d}.sql')
                with open(bf, 'w', encoding='utf-8') as f:
                    for k in range(1000):
                        f.write(f"INSERT OR REPLACE INTO entity_search VALUES ('R7', -{k}, 'n:{b}:{k}');\n")

            state_path = os.path.join(tmpd, '.remote_seed_state.json')
            executed = []

            def fake_runner(db_name: str, sql_path: str, remote: bool):
                executed.append((db_name, os.path.basename(sql_path), remote))
                if os.path.basename(sql_path) == '0001_init.sql':
                    return True, 12, ''
                return True, 1000, ''

            st1 = seed_d1.seed_batches(
                db_name='fundmesh-db',
                batches_dir=tmpd,
                remote=True,
                max_writes=2500,
                state_file=state_path,
                init_sql_path=init_sql,
                sql_runner=fake_runner,
                utc_date_provider=lambda: '2026-12-11',
            )
            self.assertEqual(st1['last_completed_index'], 2)
            self.assertTrue(st1['init_applied'])
            self.assertEqual(st1['total_d1_rows_written'], 2012)
            self.assertEqual([x[1] for x in executed], ['0001_init.sql', 'seed_00001.sql', 'seed_00002.sql'])

            executed.clear()
            seed_d1.seed_batches(
                db_name='fundmesh-db',
                batches_dir=tmpd,
                remote=True,
                max_writes=2012,
                state_file=state_path,
                init_sql_path=init_sql,
                sql_runner=fake_runner,
                utc_date_provider=lambda: '2026-12-11',
            )
            self.assertEqual(executed, [])

            st2 = seed_d1.seed_batches(
                db_name='fundmesh-db',
                batches_dir=tmpd,
                remote=True,
                max_writes=2500,
                state_file=state_path,
                init_sql_path=init_sql,
                sql_runner=fake_runner,
                utc_date_provider=lambda: '2026-12-12',
            )
            self.assertEqual(st2['last_completed_index'], 4)
            self.assertEqual([x[1] for x in executed], ['seed_00003.sql', 'seed_00004.sql'])


class D1DiffLedgerTest(unittest.TestCase):
    def test_zero_diff_emits_zero_batches_and_succeeds(self):
        import seed_d1

        conn = _create_mock_giin_db()
        try:
            meta, nodes, edges = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            search_rows, bundle_rows = export_from_giin.build_compact_d1_records(nodes, edges, target='public')
            with tempfile.TemporaryDirectory() as tmpd:
                ledger_path = os.path.join(tmpd, 'd1_ledger.sqlite')
                d1_ledger.write_full_ledger_snapshot(ledger_path, [meta], search_rows, bundle_rows, target='public')

                diff_plan = d1_ledger.compute_diff(ledger_path, [meta], search_rows, bundle_rows)
                self.assertEqual(diff_plan['summary']['upsert_search'], 0)
                self.assertEqual(diff_plan['summary']['delete_search'], 0)
                self.assertEqual(diff_plan['summary']['upsert_bundles'], 0)
                self.assertEqual(diff_plan['summary']['delete_bundles'], 0)
                self.assertEqual(diff_plan['summary']['upsert_metas'], 0)

                diff_dir = os.path.join(tmpd, 'diff_batches')
                files, _deltas = export_from_giin.write_diff_sql_batches(diff_plan, diff_dir)
                self.assertEqual(files, [])
                with open(os.path.join(diff_dir, 'manifest.json'), 'w', encoding='utf-8') as f:
                    json.dump(
                        {
                            'mode': 'diff',
                            'target': 'public',
                            'anonymize_individuals': True,
                            'years': ['R7'],
                            'batch_count': 0,
                        },
                        f,
                    )

                called = []
                seed_d1.seed_batches(
                    db_name='fundmesh-db',
                    batches_dir=diff_dir,
                    remote=True,
                    state_file=os.path.join(diff_dir, '.remote_seed_state.json'),
                    diff_mode=True,
                    ledger_path=ledger_path,
                    sql_runner=lambda *a: (called.append(a), (True, 0, ''))[1],
                )
                self.assertEqual(called, [])
        finally:
            conn.close()

    def test_single_row_edit_emits_minimal_diff_and_deletes_old_neg_volume(self):
        import seed_d1

        conn = _create_mock_giin_db()
        try:
            meta1, nodes1, edges1 = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            search1, bundle1 = export_from_giin.build_compact_d1_records(nodes1, edges1, target='public')
            with tempfile.TemporaryDirectory() as tmpd:
                ledger_path = os.path.join(tmpd, 'd1_ledger.sqlite')
                d1_ledger.write_full_ledger_snapshot(ledger_path, [meta1], search1, bundle1, target='public')

                conn.execute("UPDATE income_lines SET amount = amount + 1000000 WHERE line_uid = '101-07-5'")
                conn.execute('UPDATE reports SET income_current_year = income_current_year + 1000000 WHERE report_uid = 101')
                conn.commit()
                meta2, nodes2, edges2 = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
                search2, bundle2 = export_from_giin.build_compact_d1_records(nodes2, edges2, target='public')

                diff_plan = d1_ledger.compute_diff(ledger_path, [meta2], search2, bundle2)
                summ = diff_plan['summary']
                # Changing total_volume updates neg_volume PK so delete_search drops stale neg_volume keys
                self.assertGreater(summ['delete_search'], 0)
                self.assertEqual(summ['delete_bundles'], 0)
                self.assertGreater(summ['upsert_search'], 0)
                self.assertGreater(summ['upsert_bundles'], 0)
                self.assertLess(summ['upsert_bundles'], len(bundle2))
                self.assertEqual(summ['upsert_metas'], 1)

                diff_dir = os.path.join(tmpd, 'diff_batches')
                files, _deltas = export_from_giin.write_diff_sql_batches(diff_plan, diff_dir, batch_size=500)
                self.assertEqual(len(files), 1)
                with open(os.path.join(diff_dir, 'manifest.json'), 'w', encoding='utf-8') as f:
                    json.dump(
                        {
                            'mode': 'diff',
                            'target': 'public',
                            'anonymize_individuals': True,
                            'years': ['R7'],
                            'batch_count': len(files),
                        },
                        f,
                    )

                executed = []

                def fake_runner(db_name, sql_path, remote):
                    executed.append(os.path.basename(sql_path))
                    return True, 50, ''

                seed_d1.seed_batches(
                    db_name='fundmesh-db',
                    batches_dir=diff_dir,
                    remote=True,
                    state_file=os.path.join(diff_dir, '.remote_seed_state.json'),
                    diff_mode=True,
                    ledger_path=ledger_path,
                    sql_runner=fake_runner,
                )
                self.assertEqual(executed, ['seed_00001.sql'])

                diff_after = d1_ledger.compute_diff(ledger_path, [meta2], search2, bundle2)
                self.assertEqual(diff_after['summary']['upsert_search'], 0)
                self.assertEqual(diff_after['summary']['delete_search'], 0)
                self.assertEqual(diff_after['summary']['upsert_bundles'], 0)
                self.assertEqual(diff_after['summary']['upsert_metas'], 0)
        finally:
            conn.close()

    def test_redirect_merge_deletes_old_node_across_search_and_bundles(self):
        conn = _create_mock_giin_db()
        try:
            meta1, nodes1, edges1 = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            search1, bundle1 = export_from_giin.build_compact_d1_records(nodes1, edges1, target='public')
            with tempfile.TemporaryDirectory() as tmpd:
                ledger_path = os.path.join(tmpd, 'd1_ledger.sqlite')
                d1_ledger.write_full_ledger_snapshot(ledger_path, [meta1], search1, bundle1, target='public')

                conn.execute(
                    "INSERT INTO unique_entity_redirects VALUES (?, ?, 'entity_merge', '2026-12-12T00:00:00Z')",
                    (UID_CORP_OSAKA, UID_CORP_PRINT),
                )
                conn.commit()
                redirects, _ = export_from_giin._load_entity_resolution_maps(conn)
                meta2, nodes2, edges2 = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
                search2, bundle2 = export_from_giin.build_compact_d1_records(nodes2, edges2, target='public')

                diff_plan = d1_ledger.compute_diff(ledger_path, [meta2], search2, bundle2, redirects=redirects)
                del_search_ids = [nid for _fy, _nv, nid in diff_plan['delete_search_keys']]
                self.assertIn(UID_CORP_OSAKA, del_search_ids)
                self.assertGreaterEqual(diff_plan['summary']['redirect_deleted_nodes'], 1)

                diff_dir = os.path.join(tmpd, 'diff_batches')
                files, _ = export_from_giin.write_diff_sql_batches(diff_plan, diff_dir)
                self.assertEqual(len(files), 1)
                with open(files[0], 'r', encoding='utf-8') as f:
                    sql_txt = f.read()
                self.assertIn(f"DELETE FROM entity_search WHERE fiscal_year = 'R7' AND neg_volume =", sql_txt)
                self.assertLess(sql_txt.index('DELETE FROM entity_search'), sql_txt.index('INSERT OR REPLACE INTO entity_search'))
        finally:
            conn.close()


class LocalFeedbackAndSafetyTest(unittest.TestCase):
    def test_0001_init_preserves_ocr_feedback_and_csv_follows_two_row_null_spec(self):
        import csv
        init_sql = open(os.path.join(_BASE_DIR, 'migrations', '0001_init.sql'), encoding='utf-8').read()
        fb_sql = open(os.path.join(_BASE_DIR, 'migrations', '0002_local_feedback.sql'), encoding='utf-8').read()

        conn = sqlite3.connect(':memory:')
        try:
            conn.executescript(init_sql)
            conn.executescript(fb_sql)
            conn.execute(
                'INSERT INTO ocr_feedback (fiscal_year, report_uid, node_id, label, node_type, issue_type, note) '
                'VALUES (?, ?, ?, ?, ?, ?, ?)',
                ('R7', None, UID_ORG_1, 'テスト政治団体', 'organization', 'amount_error', '桁落ち'),
            )
            conn.commit()

            # Re-applying 0001_init.sql + 0002_local_feedback.sql must NOT delete existing feedback records
            conn.executescript(init_sql)
            conn.executescript(fb_sql)
            cnt = conn.execute('SELECT COUNT(*) FROM ocr_feedback').fetchone()[0]
            self.assertEqual(cnt, 1)

            with tempfile.TemporaryDirectory() as tmpd:
                jpath = os.path.join(tmpd, 'q.json')
                cpath = os.path.join(tmpd, 'q.csv')
                res = export_ocr_feedback.export_feedback_from_conn(conn, jpath, cpath)
                self.assertEqual(res['count'], 1)
                with open(cpath, 'r', encoding='utf-8-sig', newline='') as f:
                    rows = list(csv.reader(f))
                self.assertEqual(len(rows), 3)
                self.assertEqual(rows[0][0], 'feedback_id')
                self.assertEqual(rows[1][0], 'レビュー記録ID')
                # Nullable SQL NULL columns must be exported as literal 'NULL'
                self.assertEqual(rows[2][rows[0].index('report_uid')], 'NULL')
                self.assertEqual(rows[2][rows[0].index('source_pdf_url')], 'NULL')
        finally:
            conn.close()

    def test_verify_public_assets_blocks_local_or_un_anonymized_exports(self):
        conn = _create_entity_unified_db()
        try:
            meta, nodes, edges = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=False)
            with tempfile.TemporaryDirectory() as tmpd:
                export_from_giin.write_static_snapshots(
                    [meta],
                    nodes,
                    edges,
                    static_dir=tmpd,
                    target='local',
                    anonymize_individuals=False,
                )
                with self.assertRaises(ValueError):
                    verify_public_assets.verify_public_assets_dir(tmpd)

                # Even if manifest claims public, un-anonymized individual labels must be blocked
                mpath = os.path.join(tmpd, 'manifest.json')
                with open(mpath, 'r', encoding='utf-8') as f:
                    m = json.load(f)
                m['target'] = 'public'
                m['anonymize_individuals'] = True
                with open(mpath, 'w', encoding='utf-8') as f:
                    json.dump(m, f)
                with self.assertRaises(ValueError):
                    verify_public_assets.verify_public_assets_dir(tmpd)
        finally:
            conn.close()

    def test_search_index_static_export_and_chunking(self):
        conn = _create_entity_unified_db()
        try:
            meta_pub, nodes_pub, edges_pub = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            with tempfile.TemporaryDirectory() as tmpd:
                export_from_giin.write_static_snapshots(
                    [meta_pub],
                    nodes_pub,
                    edges_pub,
                    static_dir=tmpd,
                    target='public',
                    anonymize_individuals=True,
                )
                idx_path = os.path.join(tmpd, 'search_index_R7.json')
                self.assertTrue(os.path.exists(idx_path))
                with open(idx_path, 'r', encoding='utf-8') as f:
                    idx = json.load(f)
                self.assertEqual(idx['node_cols'], export_from_giin.STATIC_SEARCH_COLS)
                type_col = idx['node_cols'].index('node_type')
                self.assertFalse(any(r[type_col] == 'individual' for r in idx['nodes']))

                with open(os.path.join(tmpd, 'manifest.json'), 'r', encoding='utf-8') as f:
                    manifest = json.load(f)
                self.assertIn('search_index_R7.json', [e['name'] for e in manifest['files']])
                ver = verify_public_assets.verify_public_assets_dir(tmpd)
                self.assertGreater(ver['checked_files'], 0)

            meta_loc, nodes_loc, edges_loc = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=False)
            with tempfile.TemporaryDirectory() as tmpd_loc:
                export_from_giin.write_static_snapshots(
                    [meta_loc],
                    nodes_loc,
                    edges_loc,
                    static_dir=tmpd_loc,
                    target='local',
                    anonymize_individuals=False,
                    max_chunk_bytes=900,
                )
                with open(os.path.join(tmpd_loc, 'search_index_R7.json'), 'r', encoding='utf-8') as f:
                    wrapper = json.load(f)
                self.assertIn('chunks', wrapper)
                self.assertGreater(len(wrapper['chunks']), 1)
                total_loc_rows = 0
                for cname in wrapper['chunks']:
                    cpath = os.path.join(tmpd_loc, cname)
                    self.assertTrue(os.path.exists(cpath))
                    with open(cpath, 'r', encoding='utf-8') as cf:
                        cpayload = json.load(cf)
                    total_loc_rows += len(cpayload['nodes'])
                self.assertGreater(total_loc_rows, 0)
        finally:
            conn.close()

    def test_unaffiliated_not_treated_as_party_and_keeps_pol_org_link(self):
        conn = _create_mock_giin_db()
        try:
            uid_pol_ind = 'M000000000099'
            conn.execute(
                'INSERT INTO entities VALUES (?, ?, ?, ?, ?)',
                (uid_pol_ind, 'politician', '無所属 議員', '北海道', ''),
            )
            conn.execute(
                'INSERT INTO politicians VALUES (?, ?, ?, ?, ?, ?)',
                (uid_pol_ind, '999', '無所属 議員', '衆議院', '無所属', '01'),
            )
            conn.execute(
                'INSERT OR IGNORE INTO org_party_links VALUES (?, ?, ?)',
                (UID_ORG_4, UID_PARTY_IND, 0),
            )
            conn.execute(
                'INSERT INTO org_politician_links VALUES (?, ?, ?)',
                (UID_ORG_4, uid_pol_ind, 'R7'),
            )
            conn.commit()

            meta, nodes, edges = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=False)
            nmap = {n['node_id']: n for n in nodes}

            # 1. 「無所属」の party ノードは生成されない
            party_nodes = [n for n in nodes if n['node_type'] == 'party']
            self.assertTrue(party_nodes)
            self.assertFalse(any(n['label'] == '無所属' or n['party_name'] in ('', '無所属', 'その他') for n in party_nodes))
            self.assertNotIn(UID_PARTY_IND, nmap)

            # 2. 無所属団体・無所属議員の party_name は ''、色は #64748B
            self.assertEqual(nmap[UID_ORG_4]['party_name'], '')
            self.assertEqual(nmap[UID_ORG_4]['color'], '#64748B')
            self.assertEqual(nmap[uid_pol_ind]['party_name'], '')
            self.assertEqual(nmap[uid_pol_ind]['color'], '#64748B')

            # 3. 政党所属/政党紐づけの affiliation 線は張られず、議員->関係政治団体の線は維持される
            org4_pol_affs = [
                e for e in edges
                if e['edge_type'] == 'affiliation'
                and (e['source_id'] in (UID_ORG_4, uid_pol_ind) or e['target_id'] in (UID_ORG_4, uid_pol_ind))
            ]
            self.assertTrue(any(e['source_id'] == uid_pol_ind and e['target_id'] == UID_ORG_4 and e['category'] == '関係政治団体' for e in org4_pol_affs))
            self.assertFalse(any(e['category'] in ('所属政党', '政党紐づけ') for e in org4_pol_affs))

            # 4. meta.json の parties にも無所属が含まれない
            with tempfile.TemporaryDirectory() as tmpd:
                export_from_giin.write_static_snapshots(
                    [meta], nodes, edges, static_dir=tmpd, target='public', anonymize_individuals=False
                )
                with open(os.path.join(tmpd, 'meta.json'), 'r', encoding='utf-8') as f:
                    meta_json = json.load(f)
                party_names = [p['party_name'] for p in meta_json['parties']]
                self.assertNotIn('無所属', party_names)
                self.assertNotIn('', party_names)
        finally:
            conn.close()

    def test_org_label_appends_politician_name_except_party_hq(self):
        conn = _create_mock_giin_db()
        try:
            uid_hq = 'D000000001099'
            conn.execute(
                'INSERT INTO entities VALUES (?, ?, ?, ?, ?)',
                (uid_hq, 'political_org', '参政党本部テスト', '東京都', ''),
            )
            conn.execute(
                'INSERT INTO organizations VALUES (?, ?, ?, ?, ?, ?)',
                (uid_hq, '参政党本部テスト', '政党', '13', 'hq.pdf', 'hq_org.pdf'),
            )
            conn.execute(
                'INSERT INTO org_politician_links VALUES (?, ?, ?)',
                (uid_hq, UID_POL_10, 'R7'),
            )
            conn.execute(
                '''INSERT INTO reports(
                    report_uid, org_unique_entity_id, fiscal_year, fiscal_year_label,
                    income_current_year, total_expense, pdf_url, source_pdf_name, org_source_pdf_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (199, uid_hq, 'R7', '令和7年', 1_000_000, 500_000, 'https://example.com/199.pdf', 'hq.pdf', 'hq_org.pdf'),
            )
            conn.commit()

            _meta, nodes, _edges = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=False)
            nmap = {n['node_id']: n for n in nodes}

            # 議員紐づけあり団体は「団体名（議員名）」になる
            self.assertEqual(nmap[UID_ORG_1]['label'], '自由民主党東京都支部（山田 太郎）')
            # 議員未紐づけ団体はそのまま
            self.assertEqual(nmap[UID_ORG_4]['label'], '無所属市民の会')
            # 政党本部 (org_category == '政党') は議員紐づけがあっても付与しない
            self.assertEqual(nmap[uid_hq]['label'], '参政党本部テスト')
        finally:
            conn.close()


if __name__ == '__main__':
    unittest.main()
