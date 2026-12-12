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
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import d1_ledger
import export_from_giin
import keys as fm_keys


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
            org_source_pdf_name TEXT NOT NULL DEFAULT ''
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
            (UID_PARTY_JIMIN, '自民', '自由民主党', ''),
            (UID_PARTY_ISHIN, '維新', '日本維新の会', ''),
            (UID_PARTY_RIKKEN, '立憲', '立憲民主党', ''),
            (UID_PARTY_IND, '無所属', '無所属', ''),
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
        'INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [
            (101, UID_ORG_1, 'R7', '令和7年', 5_000_000, 4_000_000, 'https://example.com/101.pdf', 'r101.pdf', 'org101.pdf'),
            (102, UID_ORG_2, 'R7', '令和7年', 3_000_000, 2_000_000, 'https://example.com/102.pdf', 'r102.pdf', 'org102.pdf'),
            (103, UID_ORG_3, 'R7', '令和7年', 2_000_000, 1_500_000, 'https://example.com/103.pdf', 'r103.pdf', 'org103.pdf'),
            (104, UID_ORG_4, 'R7', '令和7年', 1_000_000, 800_000, 'https://example.com/104.pdf', 'r104.pdf', 'org104.pdf'),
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
        'INSERT INTO expense_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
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
        self.assertLess(self.node_map[UID_CORP_FUNDER]['x'], export_from_giin.BAND_CENTER[0])
        self.assertLess(self.node_map[UID_INDIV_OVER1M]['x'], export_from_giin.BAND_CENTER[0])

        for nid in (UID_PARTY_JIMIN, UID_PARTY_ISHIN, UID_ORG_1, UID_POL_10, UID_POLORG_FUNDER, UID_EXTORG_X):
            self.assertGreaterEqual(self.node_map[nid]['x'], export_from_giin.BAND_CENTER[0])
            self.assertLessEqual(self.node_map[nid]['x'], export_from_giin.BAND_CENTER[1])

        for nid in (UID_CORP_PRINT, UID_CORP_OSAKA):
            self.assertGreater(self.node_map[nid]['x'], export_from_giin.BAND_CENTER[1])

    def test_cr_fm_03_party_vertical_lane_order(self):
        self.assertGreater(self.node_map[UID_PARTY_JIMIN]['y'], self.node_map[UID_PARTY_ISHIN]['y'])
        self.assertGreater(self.node_map[UID_PARTY_ISHIN]['y'], self.node_map[UID_PARTY_RIKKEN]['y'])
        self.assertGreater(self.node_map[UID_PARTY_RIKKEN]['y'], self.node_map[UID_PARTY_IND]['y'])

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

    def test_resolve_giin_paths_and_load_palette_from_giin_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            palette_file = os.path.join(tmpdir, 'party_colors.js')
            with open(palette_file, 'w', encoding='utf-8') as f:
                f.write('window.PARTY_COLOR_MAP = {"自民": "#112233", "立憲": "#445566"};\n')

            with mock.patch.dict(os.environ, {'GIIN_DIR': tmpdir}, clear=False):
                db_path, pal_path = export_from_giin.resolve_giin_paths()
                self.assertEqual(db_path, os.path.join(os.path.abspath(tmpdir), 'data', 'political_funds_public.db'))
                self.assertEqual(pal_path, os.path.abspath(palette_file))
                colors = export_from_giin.load_giin_party_colors()
                self.assertEqual(colors.get('自民'), '#112233')
                self.assertEqual(colors.get('立憲'), '#445566')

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
                'graph_R7_t1.json',
                'graph_R7_t2.json',
                'search_R7_all.json',
                'manifest.json',
            }
            self.assertEqual(set(os.listdir(tmpdir)), expected_files)

            with open(os.path.join(tmpdir, 'manifest.json'), 'r', encoding='utf-8') as f:
                manifest = json.load(f)
            self.assertEqual(manifest['target'], 'public')
            self.assertTrue(manifest['anonymize_individuals'])

            with open(os.path.join(tmpdir, 'meta.json'), 'r', encoding='utf-8') as f:
                meta_json = json.load(f)
            self.assertEqual(len(meta_json['years']), 1)
            self.assertGreaterEqual(len(meta_json['parties']), 1)

            for fn in ('graph_R7_t1.json', 'graph_R7_t2.json'):
                with open(os.path.join(tmpdir, fn), 'r', encoding='utf-8') as f:
                    gjson = json.load(f)
                self.assertIn('report_uid', gjson['node_cols'])
                self.assertIn('report_uid', gjson['edge_cols'])
                nid_idx = gjson['node_cols'].index('node_id')
                ntype_idx = gjson['node_cols'].index('node_type')
                src_idx = gjson['edge_cols'].index('source_id')
                tgt_idx = gjson['edge_cols'].index('target_id')
                for row in gjson['nodes']:
                    self.assertNotIn(row[ntype_idx], ('other_income', 'other_expense'))
                    self.assertNotIn('#other_', row[nid_idx])
                for row in gjson['edges']:
                    self.assertFalse(row[src_idx].endswith('#other_in'))
                    self.assertFalse(row[tgt_idx].endswith('#other_out'))

            with open(os.path.join(tmpdir, 'search_R7_all.json'), 'r', encoding='utf-8') as f:
                sjson = json.load(f)
            label_idx = sjson['cols'].index('label')
            s_ntype_idx = sjson['cols'].index('node_type')
            all_labels = [row[label_idx] for row in sjson['rows']]
            for row in sjson['rows']:
                self.assertNotIn(row[s_ntype_idx], ('other_income', 'other_expense'))
            for real_name in ('高橋 一郎', '秘密 太郎', '匿名 花子', '個人 講師'):
                self.assertNotIn(real_name, all_labels)

    def test_write_static_snapshots_chunks_oversized_graph_and_search_payloads(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            budget = 950
            export_from_giin.write_static_snapshots(
                [self.meta],
                self.nodes,
                self.edges,
                static_dir=tmpdir,
                target='public',
                anonymize_individuals=True,
                max_chunk_bytes=budget,
            )

            expected_t2_nodes = [
                n['node_id']
                for n in self.nodes
                if n.get('node_type') not in ('other_income', 'other_expense') and int(n.get('lod_tier') or 3) == 2
            ]
            expected_t2_edges = [
                e['edge_id']
                for e in self.edges
                if not str(e.get('source_id') or '').endswith('#other_in')
                and not str(e.get('target_id') or '').endswith('#other_out')
                and int(e.get('lod_tier') or 3) == 2
            ]
            self.assertGreater(len(expected_t2_nodes), 0)

            with open(os.path.join(tmpdir, 'graph_R7_t2.json'), 'r', encoding='utf-8') as f:
                t2_manifest = json.load(f)
            self.assertIn('chunks', t2_manifest)
            self.assertGreater(len(t2_manifest['chunks']), 1)

            reconstructed_nodes = []
            reconstructed_edges = []
            for fn in t2_manifest['chunks']:
                chunk_path = os.path.join(tmpdir, fn)
                self.assertTrue(os.path.exists(chunk_path))
                self.assertLessEqual(os.path.getsize(chunk_path), budget)
                with open(chunk_path, 'r', encoding='utf-8') as f:
                    part = json.load(f)
                nid_idx = part['node_cols'].index('node_id')
                eid_idx = part['edge_cols'].index('edge_id')
                reconstructed_nodes.extend(row[nid_idx] for row in part['nodes'])
                reconstructed_edges.extend(row[eid_idx] for row in part['edges'])
            self.assertEqual(set(reconstructed_nodes), set(expected_t2_nodes))
            self.assertEqual(set(reconstructed_edges), set(expected_t2_edges))

            expected_search_ids = [
                n['node_id'] for n in self.nodes if n.get('node_type') not in ('other_income', 'other_expense')
            ]
            with open(os.path.join(tmpdir, 'search_R7_all.json'), 'r', encoding='utf-8') as f:
                s_manifest = json.load(f)
            self.assertIn('chunks', s_manifest)
            self.assertGreater(len(s_manifest['chunks']), 1)
            reconstructed_search_ids = []
            for fn in s_manifest['chunks']:
                chunk_path = os.path.join(tmpdir, fn)
                self.assertTrue(os.path.exists(chunk_path))
                self.assertLessEqual(os.path.getsize(chunk_path), budget)
                with open(chunk_path, 'r', encoding='utf-8') as f:
                    spart = json.load(f)
                sid_idx = spart['cols'].index('node_id')
                reconstructed_search_ids.extend(row[sid_idx] for row in spart['rows'])
            self.assertEqual(set(reconstructed_search_ids), set(expected_search_ids))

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
        self.assertGreaterEqual(single_donor['x'], export_from_giin.BAND_LEFT_SINGLE[0])
        self.assertLessEqual(single_donor['x'], export_from_giin.BAND_LEFT_SINGLE[1])
        self.assertGreaterEqual(multi_donor['x'], export_from_giin.BAND_LEFT_MULTI[0])
        self.assertLessEqual(multi_donor['x'], export_from_giin.BAND_LEFT_MULTI[1])
        self.assertLess(single_donor['x'], multi_donor['x'])

        lower_rec = self.node_map[UID_CORP_OSAKA]
        higher_rec = self.node_map[UID_CORP_PRINT]
        self.assertGreaterEqual(lower_rec['x'], export_from_giin.BAND_RIGHT[0])
        self.assertLessEqual(lower_rec['x'], export_from_giin.BAND_RIGHT[1])
        self.assertGreaterEqual(higher_rec['x'], export_from_giin.BAND_RIGHT[0])
        self.assertLessEqual(higher_rec['x'], export_from_giin.BAND_RIGHT[1])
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
                'INSERT INTO expense_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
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
                self.assertGreaterEqual(nd['x'], export_from_giin.BAND_RIGHT[0])
                self.assertLessEqual(nd['x'], export_from_giin.BAND_RIGHT[1])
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
        finally:
            dense_conn.close()


def _create_entity_unified_db() -> sqlite3.Connection:
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    _init_ssot_public_schema(conn)

    conn.executemany('INSERT INTO prefectures VALUES (?, ?)', [('13', '東京都'), ('27', '大阪府')])
    conn.executemany(
        'INSERT INTO parties VALUES (?, ?, ?, ?)',
        [(UID_PARTY_JIMIN, '自民', '自由民主党', ''), (UID_PARTY_ISHIN, '維新', '日本維新の会', '')],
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
        'INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [
            (101, UID_ORG_1, 'R7', '令和7年', 2_000_000, 1_000_000, '', 'r1.pdf', 'r1.pdf'),
            (102, UID_ORG_2, 'R7', '令和7年', 1_000_000, 500_000, '', 'r2.pdf', 'r2.pdf'),
            (103, UID_ORG_3, 'R7', '令和7年', 500_000, 400_000, '', 'r3.pdf', 'r3.pdf'),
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
        'INSERT INTO expense_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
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
        self.assertGreaterEqual(corp['x'], export_from_giin.BAND_CENTER[0])
        self.assertLessEqual(corp['x'], export_from_giin.BAND_CENTER[1])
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
            with open(os.path.join(tmpd, 'graph_R7_t2.json'), 'r', encoding='utf-8') as f:
                g2 = json.load(f)
            nid_idx = g2['node_cols'].index('node_id')
            self.assertNotIn(oex_id, [row[nid_idx] for row in g2['nodes']])
            with open(os.path.join(tmpd, 'search_R7_all.json'), 'r', encoding='utf-8') as f:
                s = json.load(f)
            lbl_idx = s['cols'].index('label')
            self.assertNotIn('山田 実名', [row[lbl_idx] for row in s['rows']])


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
    def test_load_giin_party_colors_fails_fast_when_missing_or_invalid(self):
        with self.assertRaises(FileNotFoundError):
            export_from_giin.load_giin_party_colors('/nonexistent/party_colors.js')

        with tempfile.TemporaryDirectory() as tmpd:
            bad_js = os.path.join(tmpd, 'party_colors.js')
            with open(bad_js, 'w', encoding='utf-8') as f:
                f.write('// invalid content without map\n')
            with self.assertRaises(RuntimeError):
                export_from_giin.load_giin_party_colors(bad_js)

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
    def test_write_sql_batches_orders_priority_waves_and_sanitizes_local_urls(self):
        import re
        self.assertEqual(export_from_giin._safe_http_url('https://www.soumu.go.jp/a.pdf'), 'https://www.soumu.go.jp/a.pdf')
        self.assertEqual(export_from_giin._safe_http_url(r'D:\dev\Giin\Reports\2025\a.pdf'), '')

        conn = _create_entity_unified_db()
        try:
            meta, nodes, edges = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            with tempfile.TemporaryDirectory() as tmpd:
                files = export_from_giin.write_sql_batches([meta], nodes, edges, tmpd, batch_size=3)
                names = [os.path.basename(p) for p in files]
                self.assertTrue(all(fn.startswith('seed_') and len(fn) == len('seed_00001.sql') for fn in names))
                contents = []
                for p in files:
                    with open(p, 'r', encoding='utf-8') as rf:
                        contents.append(rf.read())
                combined_sql = '\n'.join(contents)
                self.assertNotIn('DELETE FROM graph_edges;', combined_sql)
                self.assertIn('INSERT OR REPLACE INTO meta_years', combined_sql)
                self.assertIn('INSERT OR REPLACE INTO graph_nodes', combined_sql)
                self.assertIn('INSERT OR REPLACE INTO graph_edges', combined_sql)
                self.assertEqual(combined_sql.count('INTO graph_nodes'), len(nodes))
                self.assertEqual(combined_sql.count('INTO graph_edges'), len(edges))

                tmp_mvp = os.path.join(tmpd, 'mvp_tight')
                files_mvp = export_from_giin.write_sql_batches(
                    [meta], nodes, edges, tmp_mvp, batch_size=2, mvp_write_budget=40
                )
                seen_nodes = set()
                seen_edges_order = []
                for p in files_mvp:
                    with open(p, 'r', encoding='utf-8') as rf:
                        for ln in rf:
                            m_n = re.search(r"INTO graph_nodes .*? VALUES \('([^']*)', '([^']*)'", ln)
                            if m_n:
                                seen_nodes.add((m_n.group(1), m_n.group(2)))
                            m_e = re.search(
                                r"INTO graph_edges .*? VALUES \('([^']*)', '([^']*)', '([^']*)', '([^']*)', '([^']*)'",
                                ln,
                            )
                            if m_e:
                                fy, _eid, src, tgt, _et = m_e.groups()
                                self.assertIn((fy, src), seen_nodes)
                                self.assertIn((fy, tgt), seen_nodes)
                                seen_edges_order.append(ln)
                self.assertEqual(len(seen_nodes), len(nodes))
                self.assertEqual(len(seen_edges_order), len(edges))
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
                    for k in range(500):
                        f.write(f"INSERT OR REPLACE INTO graph_nodes VALUES ('R7', 'n:{b}:{k}');\n")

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
            with tempfile.TemporaryDirectory() as tmpd:
                ledger_path = os.path.join(tmpd, 'd1_ledger.sqlite')
                d1_ledger.write_full_ledger_snapshot(ledger_path, [meta], nodes, edges, target='public')

                diff_plan = d1_ledger.compute_diff(ledger_path, [meta], nodes, edges)
                self.assertEqual(diff_plan['summary']['upsert_nodes'], 0)
                self.assertEqual(diff_plan['summary']['delete_nodes'], 0)
                self.assertEqual(diff_plan['summary']['upsert_edges'], 0)
                self.assertEqual(diff_plan['summary']['delete_edges'], 0)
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

    def test_single_row_edit_emits_minimal_diff_and_updates_ledger(self):
        import seed_d1

        conn = _create_mock_giin_db()
        try:
            meta1, nodes1, edges1 = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            with tempfile.TemporaryDirectory() as tmpd:
                ledger_path = os.path.join(tmpd, 'd1_ledger.sqlite')
                d1_ledger.write_full_ledger_snapshot(ledger_path, [meta1], nodes1, edges1, target='public')

                # Modify 1 donor line amount by +1,000,000 yen (still same topology)
                conn.execute("UPDATE income_lines SET amount = amount + 1000000 WHERE line_uid = '101-07-5'")
                conn.execute('UPDATE reports SET income_current_year = income_current_year + 1000000 WHERE report_uid = 101')
                conn.commit()
                meta2, nodes2, edges2 = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)

                diff_plan = d1_ledger.compute_diff(ledger_path, [meta2], nodes2, edges2)
                summ = diff_plan['summary']
                self.assertEqual(summ['delete_nodes'], 0)
                self.assertEqual(summ['delete_edges'], 0)
                self.assertGreater(summ['upsert_nodes'], 0)
                self.assertLess(summ['upsert_nodes'], len(nodes2))
                self.assertGreater(summ['upsert_edges'], 0)
                self.assertLess(summ['upsert_edges'], len(edges2))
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

                # Re-running compute_diff after ledger update must now produce 0 ops
                diff_after = d1_ledger.compute_diff(ledger_path, [meta2], nodes2, edges2)
                self.assertEqual(diff_after['summary']['upsert_nodes'], 0)
                self.assertEqual(diff_after['summary']['upsert_edges'], 0)
                self.assertEqual(diff_after['summary']['upsert_metas'], 0)
        finally:
            conn.close()

    def test_redirect_merge_deletes_old_node_and_reattaches_edges(self):
        conn = _create_mock_giin_db()
        try:
            meta1, nodes1, edges1 = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            with tempfile.TemporaryDirectory() as tmpd:
                ledger_path = os.path.join(tmpd, 'd1_ledger.sqlite')
                d1_ledger.write_full_ledger_snapshot(ledger_path, [meta1], nodes1, edges1, target='public')

                # Simulate merge: UID_CORP_OSAKA redirects -> UID_CORP_PRINT
                conn.execute(
                    "INSERT INTO unique_entity_redirects VALUES (?, ?, 'entity_merge', '2026-12-12T00:00:00Z')",
                    (UID_CORP_OSAKA, UID_CORP_PRINT),
                )
                conn.commit()
                redirects, _ = export_from_giin._load_entity_resolution_maps(conn)
                meta2, nodes2, edges2 = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)

                diff_plan = d1_ledger.compute_diff(ledger_path, [meta2], nodes2, edges2, redirects=redirects)
                del_node_ids = [nid for _fy, nid in diff_plan['delete_node_keys']]
                self.assertIn(UID_CORP_OSAKA, del_node_ids)
                self.assertGreaterEqual(diff_plan['summary']['redirect_deleted_nodes'], 1)
                self.assertGreaterEqual(diff_plan['summary']['delete_edges'], 1)

                diff_dir = os.path.join(tmpd, 'diff_batches')
                files, _ = export_from_giin.write_diff_sql_batches(diff_plan, diff_dir)
                self.assertEqual(len(files), 1)
                with open(files[0], 'r', encoding='utf-8') as f:
                    sql_txt = f.read()
                self.assertIn(f"DELETE FROM graph_edges", sql_txt)
                self.assertIn(f"DELETE FROM graph_nodes WHERE fiscal_year = 'R7' AND node_id = '{UID_CORP_OSAKA}';", sql_txt)
                # Ensure deletes appear before node/edge upserts
                self.assertLess(sql_txt.index('DELETE FROM graph_edges'), sql_txt.index('INSERT OR REPLACE INTO graph_nodes'))
                self.assertLess(sql_txt.index('DELETE FROM graph_nodes'), sql_txt.index('INSERT OR REPLACE INTO graph_nodes'))
        finally:
            conn.close()


if __name__ == '__main__':
    unittest.main()
