#!/usr/bin/env python3
"""Unit tests for scripts/export_from_giin.py (CR-FM-01..04)."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import export_from_giin


def _create_mock_giin_db() -> sqlite3.Connection:
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript(
        '''
        CREATE TABLE prefectures (
            pref_code TEXT PRIMARY KEY,
            pref_name TEXT
        );
        CREATE TABLE parties (
            party_id INTEGER PRIMARY KEY,
            party_name TEXT,
            party_full_name TEXT
        );
        CREATE TABLE organizations (
            org_id INTEGER PRIMARY KEY,
            org_name TEXT,
            org_category TEXT,
            pref_code TEXT,
            source_pdf_name TEXT,
            org_source_pdf_name TEXT
        );
        CREATE TABLE politicians (
            politician_id INTEGER PRIMARY KEY,
            diet_member_id TEXT,
            name TEXT,
            house TEXT,
            party TEXT,
            pref_code TEXT
        );
        CREATE TABLE organization_politician_links (
            org_id INTEGER,
            politician_id INTEGER
        );
        CREATE TABLE organization_party_links (
            org_id INTEGER,
            party_id INTEGER
        );
        CREATE TABLE reports (
            report_id INTEGER PRIMARY KEY,
            org_id INTEGER,
            fiscal_year TEXT,
            income_current_year INTEGER,
            total_expense INTEGER,
            source_pdf_name TEXT,
            org_source_pdf_name TEXT,
            pdf_url TEXT
        );
        CREATE TABLE donors (
            donor_id INTEGER PRIMARY KEY,
            donor_key TEXT,
            donor_type TEXT,
            occupation_raw TEXT
        );
        CREATE TABLE income_details (
            income_id INTEGER PRIMARY KEY,
            report_id INTEGER,
            donor_id INTEGER,
            donor_type TEXT,
            payer_name TEXT,
            payer_prefecture TEXT,
            payer_occupation TEXT,
            occupation_category TEXT,
            amount INTEGER,
            source_pdf_name TEXT,
            org_source_pdf_name TEXT
        );
        CREATE TABLE expense_details (
            expense_id INTEGER PRIMARY KEY,
            report_id INTEGER,
            recipient_type TEXT,
            recipient_org_id INTEGER,
            payee_name TEXT,
            payee_prefecture TEXT,
            expense_group TEXT,
            category TEXT,
            is_other_aggregate INTEGER DEFAULT 0,
            amount INTEGER,
            source_pdf_name TEXT,
            org_source_pdf_name TEXT
        );
        '''
    )

    conn.executemany(
        'INSERT INTO prefectures VALUES (?, ?)',
        [('13', '東京都'), ('27', '大阪府'), ('40', '福岡県'), ('01', '北海道')],
    )
    conn.executemany(
        'INSERT INTO parties VALUES (?, ?, ?)',
        [
            (1, '自民', '自由民主党'),
            (2, '維新', '日本維新の会'),
            (3, '立憲', '立憲民主党'),
            (4, '無所属', '無所属'),
        ],
    )
    conn.executemany(
        'INSERT INTO organizations VALUES (?, ?, ?, ?, ?, ?)',
        [
            (1, '自由民主党東京都支部', '政党支部', '13', 'o1.pdf', 'org1.pdf'),
            (2, '日本維新の会大阪府支部', '政党支部', '27', 'o2.pdf', 'org2.pdf'),
            (3, '立憲民主党福岡県支部', '政党支部', '40', 'o3.pdf', 'org3.pdf'),
            (4, '無所属市民の会', 'その他政治団体', '01', 'o4.pdf', 'org4.pdf'),
        ],
    )
    conn.executemany(
        'INSERT INTO politicians VALUES (?, ?, ?, ?, ?, ?)',
        [
            (10, 'd10', '山田 太郎', '衆議院', '自民', '13'),
            (20, 'd20', '鈴木 花子', '参議院', '維新', '27'),
            (30, 'd30', '佐藤 次郎', '衆議院', '立憲', '40'),
        ],
    )
    conn.executemany(
        'INSERT INTO organization_politician_links VALUES (?, ?)',
        [(1, 10), (2, 20), (3, 30)],
    )
    conn.executemany(
        'INSERT INTO organization_party_links VALUES (?, ?)',
        [(1, 1), (2, 2), (3, 3), (4, 4)],
    )
    conn.executemany(
        'INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [
            (101, 1, 'R7', 5_000_000, 4_000_000, 'r101.pdf', 'org101.pdf', 'https://example.com/101.pdf'),
            (102, 2, 'R7', 3_000_000, 2_000_000, 'r102.pdf', 'org102.pdf', 'https://example.com/102.pdf'),
            (103, 3, 'R7', 2_000_000, 1_500_000, 'r103.pdf', 'org103.pdf', 'https://example.com/103.pdf'),
            (104, 4, 'R7', 1_000_000, 800_000, 'r104.pdf', 'org104.pdf', 'https://example.com/104.pdf'),
        ],
    )
    conn.executemany(
        'INSERT INTO donors VALUES (?, ?, ?, ?)',
        [
            (1, 'indiv_over_1m', '個人', '会社役員'),
            (2, 'indiv_under_1m', '個人', '会社員'),
            (3, 'indiv_empty_meta', '個人', ''),
            (4, 'corp_funder', '法人', ''),
            (5, 'polorg_funder', '政治団体', ''),
        ],
    )
    conn.executemany(
        'INSERT INTO income_details VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [
            # Split across 2 orgs totaling 1,100,000 >= 1,000,000 -> real name kept
            (1, 101, 1, '個人', '高橋 一郎', '東京都', '会社役員', '役員', 600_000, 'r101.pdf', 'org101.pdf'),
            (2, 102, 1, '個人', '高橋 一郎', '東京都', '会社役員', '役員', 500_000, 'r102.pdf', 'org102.pdf'),
            # Total 400,000 < 1,000,000 -> anonymized
            (3, 101, 2, '個人', '秘密 太郎', '東京都', '会社員', '会社員', 400_000, 'r101.pdf', 'org101.pdf'),
            # Total 200,000 < 1,000,000 with empty metadata -> fallback
            (4, 103, 3, '個人', '匿名 花子', '', '', '', 200_000, 'r103.pdf', 'org103.pdf'),
            # Pure corporate funder
            (5, 101, 4, '法人', '株式会社テスト商事', '東京都', '', '', 2_000_000, 'r101.pdf', 'org101.pdf'),
            # External political org (income-only / funder-only) -> must be in Center column
            (6, 101, 5, '政治団体', 'テスト後援会', '東京都', '', '', 1_500_000, 'r101.pdf', 'org101.pdf'),
        ],
    )
    conn.executemany(
        'INSERT INTO expense_details VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [
            # Same payee with two different categories
            (1, 101, '民間企業', None, '株式会社印刷センター', '東京都', '政治活動費', '寄附・交付金', 0, 500_000, 'r101.pdf', 'org101.pdf'),
            (2, 101, '民間企業', None, '株式会社印刷センター', '東京都', '経常経費', '事務所費', 0, 300_000, 'r101.pdf', 'org101.pdf'),
            (3, 102, '民間企業', None, '大阪印刷株式会社', '大阪府', '政治活動費', '組織活動費', 0, 450_000, 'r102.pdf', 'org102.pdf'),
            # External political org (expense-only / recipient-only) -> must be in Center column
            (4, 101, '政治団体', None, '受取政治団体X', '東京都', '政治活動費', '寄附・交付金', 0, 800_000, 'r101.pdf', 'org101.pdf'),
            # Individual expense payee
            (5, 101, '個人', None, '個人 講師', '東京都', '政治活動費', '組織活動費', 0, 120_000, 'r101.pdf', 'org101.pdf'),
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

    def test_public_mode_anonymizes_all_individuals(self):
        # Even >= 1M JPY donors and individual expense payees are anonymized in public mode
        self.assertEqual(self.node_map['indiv:indiv_over_1m']['label'], '個人（東京都・会社役員）')
        self.assertEqual(self.node_map['indiv:indiv_under_1m']['label'], '個人（東京都・会社員）')
        self.assertEqual(self.node_map['indiv:indiv_empty_meta']['label'], '個人（不明・職業未記載）')

        exp_indiv = [n for n in self.nodes if n['node_id'].startswith('indiv_exp:')]
        self.assertEqual(len(exp_indiv), 1)
        self.assertEqual(exp_indiv[0]['label'], '個人（東京都）')

        all_labels = [n['label'] for n in self.nodes]
        for real_name in ('高橋 一郎', '秘密 太郎', '匿名 花子', '個人 講師'):
            self.assertNotIn(real_name, all_labels)

    def test_local_mode_keeps_all_individual_names(self):
        _, local_nodes, _ = export_from_giin.build_graph_for_year(
            self.conn, 'R7', anonymize_individuals=False
        )
        local_map = {n['node_id']: n for n in local_nodes}
        self.assertEqual(local_map['indiv:indiv_over_1m']['label'], '高橋 一郎')
        self.assertEqual(local_map['indiv:indiv_under_1m']['label'], '秘密 太郎')
        self.assertEqual(local_map['indiv:indiv_empty_meta']['label'], '匿名 花子')

        exp_indiv = [n for n in local_nodes if n['node_id'].startswith('indiv_exp:')]
        self.assertEqual(len(exp_indiv), 1)
        self.assertEqual(exp_indiv[0]['label'], '個人 講師')

    def test_cr_fm_02_three_column_layout(self):
        self.assertLess(self.node_map['corp:corp_funder']['x'], -500.0)
        self.assertLess(self.node_map['indiv:indiv_over_1m']['x'], -500.0)

        for nid in ('party:自民', 'party:維新', 'org:1', 'pol:10', 'extorg:polorg_funder'):
            self.assertGreaterEqual(self.node_map[nid]['x'], -460.0)
            self.assertLessEqual(self.node_map[nid]['x'], 460.0)

        rec_pol_orgs = [n for n in self.nodes if n['label'] == '受取政治団体X']
        self.assertEqual(len(rec_pol_orgs), 1)
        self.assertGreaterEqual(rec_pol_orgs[0]['x'], -460.0)
        self.assertLessEqual(rec_pol_orgs[0]['x'], 460.0)

        rec_nodes = [n for n in self.nodes if n['label'] in ('株式会社印刷センター', '大阪印刷株式会社')]
        self.assertEqual(len(rec_nodes), 2)
        for rn in rec_nodes:
            self.assertGreater(rn['x'], 500.0)

    def test_cr_fm_03_party_vertical_lane_order(self):
        self.assertGreater(self.node_map['party:自民']['y'], self.node_map['party:維新']['y'])
        self.assertGreater(self.node_map['party:維新']['y'], self.node_map['party:立憲']['y'])
        self.assertGreater(self.node_map['party:立憲']['y'], self.node_map['party:無所属']['y'])

    def test_cr_fm_04_no_exact_node_overlaps(self):
        coords = [(n['x'], n['y']) for n in self.nodes]
        self.assertEqual(len(coords), len(set(coords)))

    def test_cr_fm_05_expense_categories_preserved(self):
        print_edges = [
            e for e in self.edges
            if e['edge_type'] == 'expense' and self.node_map[e['target_id']]['label'] == '株式会社印刷センター'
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
            # Add synthetic other_income / other_expense items to verify CR-FM-08 filtering
            nodes_with_other = list(self.nodes) + [
                {
                    **self.nodes[0],
                    'node_id': 'other_inc:999',
                    'node_type': 'other_income',
                    'label': 'その他の収入 (test)',
                    'lod_tier': 2,
                },
                {
                    **self.nodes[0],
                    'node_id': 'other_exp:999',
                    'node_type': 'other_expense',
                    'label': 'その他の支出 (test)',
                    'lod_tier': 2,
                },
            ]
            edges_with_other = list(self.edges) + [
                {
                    **self.edges[0],
                    'edge_id': 'e_other_inc',
                    'source_id': 'other_inc:999',
                    'target_id': 'org:1',
                    'lod_tier': 2,
                },
                {
                    **self.edges[0],
                    'edge_id': 'e_other_exp',
                    'source_id': 'org:1',
                    'target_id': 'other_exp:999',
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
                nid_idx = gjson['node_cols'].index('node_id')
                ntype_idx = gjson['node_cols'].index('node_type')
                src_idx = gjson['edge_cols'].index('source_id')
                tgt_idx = gjson['edge_cols'].index('target_id')
                for row in gjson['nodes']:
                    self.assertNotIn(row[ntype_idx], ('other_income', 'other_expense'))
                    self.assertFalse(row[nid_idx].startswith('other_'))
                for row in gjson['edges']:
                    self.assertFalse(row[src_idx].startswith('other_inc:'))
                    self.assertFalse(row[tgt_idx].startswith('other_exp:'))

            with open(os.path.join(tmpdir, 'search_R7_all.json'), 'r', encoding='utf-8') as f:
                sjson = json.load(f)
            label_idx = sjson['cols'].index('label')
            s_ntype_idx = sjson['cols'].index('node_type')
            all_labels = [row[label_idx] for row in sjson['rows']]
            for row in sjson['rows']:
                self.assertNotIn(row[s_ntype_idx], ('other_income', 'other_expense'))
            for real_name in ('高橋 一郎', '秘密 太郎', '匿名 花子', '個人 講師'):
                self.assertNotIn(real_name, all_labels)

    def test_external_donors_do_not_inherit_recipient_party(self):
        self.assertEqual(self.node_map['corp:corp_funder']['party_name'], '')
        self.assertEqual(self.node_map['extorg:polorg_funder']['party_name'], '')
        self.assertEqual(self.node_map['indiv:indiv_over_1m']['party_name'], '')
        self.assertEqual(self.node_map['org:1']['party_name'], '自民')
        self.assertEqual(self.node_map['pol:10']['party_name'], '自民')
        self.assertEqual(self.node_map['party:自民']['party_name'], '自民')

    def test_single_edge_donors_and_recipients_placed_outer(self):
        # Single income edge donor placed outer left (<= -1320), multi-edge donor placed inner left
        single_donor = self.node_map['corp:corp_funder']
        multi_donor = self.node_map['indiv:indiv_over_1m']
        self.assertLessEqual(single_donor['x'], -1320.0)
        self.assertGreaterEqual(multi_donor['x'], -1240.0)
        self.assertLessEqual(multi_donor['x'], -530.0)
        self.assertLess(single_donor['x'], multi_donor['x'])

        # Single expense edge recipient placed outer right (>= 1320), multi-edge recipient placed inner right
        single_rec = next(n for n in self.nodes if n['label'] == '大阪印刷株式会社')
        multi_rec = next(n for n in self.nodes if n['label'] == '株式会社印刷センター')
        self.assertGreaterEqual(single_rec['x'], 1320.0)
        self.assertGreaterEqual(multi_rec['x'], 530.0)
        self.assertLessEqual(multi_rec['x'], 1240.0)
        self.assertGreater(single_rec['x'], multi_rec['x'])


if __name__ == '__main__':
    unittest.main()
