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
        CREATE TABLE entities (
            entity_id TEXT PRIMARY KEY,
            entity_type TEXT,
            canonical_name TEXT,
            prefecture TEXT,
            occupation TEXT,
            merged_into_id TEXT
        );
        CREATE TABLE entity_id_aliases (
            old_entity_id TEXT PRIMARY KEY,
            new_entity_id TEXT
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
        self.assertLess(self.node_map['corp:corp_funder']['x'], export_from_giin.BAND_CENTER[0])
        self.assertLess(self.node_map['indiv:indiv_over_1m']['x'], export_from_giin.BAND_CENTER[0])

        for nid in ('party:自民', 'party:維新', 'org:1', 'pol:10', 'extorg:polorg_funder'):
            self.assertGreaterEqual(self.node_map[nid]['x'], export_from_giin.BAND_CENTER[0])
            self.assertLessEqual(self.node_map[nid]['x'], export_from_giin.BAND_CENTER[1])

        rec_pol_orgs = [n for n in self.nodes if n['label'] == '受取政治団体X']
        self.assertEqual(len(rec_pol_orgs), 1)
        self.assertGreaterEqual(rec_pol_orgs[0]['x'], export_from_giin.BAND_CENTER[0])
        self.assertLessEqual(rec_pol_orgs[0]['x'], export_from_giin.BAND_CENTER[1])

        rec_nodes = [n for n in self.nodes if n['label'] in ('株式会社印刷センター', '大阪印刷株式会社')]
        self.assertEqual(len(rec_nodes), 2)
        for rn in rec_nodes:
            self.assertGreater(rn['x'], export_from_giin.BAND_CENTER[1])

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

    def test_write_static_snapshots_chunks_oversized_graph_and_search_payloads(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            budget = 900
            export_from_giin.write_static_snapshots(
                [self.meta],
                self.nodes,
                self.edges,
                static_dir=tmpdir,
                target='public',
                anonymize_individuals=True,
                max_chunk_bytes=budget,
            )

            expected_t2_nodes = [n['node_id'] for n in self.nodes if n.get('node_type') not in ('other_income', 'other_expense') and int(n.get('lod_tier') or 3) == 2]
            expected_t2_edges = [e['edge_id'] for e in self.edges if not str(e.get('source_id') or '').startswith('other_inc:') and not str(e.get('target_id') or '').startswith('other_exp:') and int(e.get('lod_tier') or 3) == 2]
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

            expected_search_ids = [n['node_id'] for n in self.nodes if n.get('node_type') not in ('other_income', 'other_expense')]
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
        self.assertEqual(self.node_map['corp:corp_funder']['party_name'], '')
        self.assertEqual(self.node_map['extorg:polorg_funder']['party_name'], '')
        self.assertEqual(self.node_map['indiv:indiv_over_1m']['party_name'], '')
        self.assertEqual(self.node_map['org:1']['party_name'], '自民')
        self.assertEqual(self.node_map['pol:10']['party_name'], '自民')
        self.assertEqual(self.node_map['party:自民']['party_name'], '自民')

    def test_single_edge_donors_and_recipients_placed_outer(self):
        # Single income edge donor placed in BAND_LEFT_SINGLE, multi-edge donor placed in BAND_LEFT_MULTI
        single_donor = self.node_map['corp:corp_funder']
        multi_donor = self.node_map['indiv:indiv_over_1m']
        self.assertGreaterEqual(single_donor['x'], export_from_giin.BAND_LEFT_SINGLE[0])
        self.assertLessEqual(single_donor['x'], export_from_giin.BAND_LEFT_SINGLE[1])
        self.assertGreaterEqual(multi_donor['x'], export_from_giin.BAND_LEFT_MULTI[0])
        self.assertLessEqual(multi_donor['x'], export_from_giin.BAND_LEFT_MULTI[1])
        self.assertLess(single_donor['x'], multi_donor['x'])

        # Pure recipients placed in unified New Layer 4 (BAND_RIGHT) with higher income further left
        lower_rec = next(n for n in self.nodes if n['label'] == '大阪印刷株式会社')
        higher_rec = next(n for n in self.nodes if n['label'] == '株式会社印刷センター')
        self.assertGreaterEqual(lower_rec['x'], export_from_giin.BAND_RIGHT[0])
        self.assertLessEqual(lower_rec['x'], export_from_giin.BAND_RIGHT[1])
        self.assertGreaterEqual(higher_rec['x'], export_from_giin.BAND_RIGHT[0])
        self.assertLessEqual(higher_rec['x'], export_from_giin.BAND_RIGHT[1])
        self.assertLess(higher_rec['x'], lower_rec['x'])

    def test_merged_right_band_orders_by_income_then_edge_count(self):
        conn = _create_mock_giin_db()
        try:
            conn.executemany(
                'INSERT INTO expense_details VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [
                    (10, 101, '民間企業', None, '高額1本株式会社', '東京都', '政治活動費', '組織活動費', 0, 5_000_000, 'r101.pdf', 'org101.pdf'),
                    (11, 101, '民間企業', None, '中額複数株式会社', '東京都', '政治活動費', '組織活動費', 0, 200_000, 'r101.pdf', 'org101.pdf'),
                    (12, 102, '民間企業', None, '中額複数株式会社', '東京都', '政治活動費', '組織活動費', 0, 200_000, 'r102.pdf', 'org102.pdf'),
                    (13, 103, '民間企業', None, '中額複数株式会社', '東京都', '政治活動費', '組織活動費', 0, 200_000, 'r103.pdf', 'org103.pdf'),
                    (14, 101, '民間企業', None, '中額単発株式会社', '東京都', '政治活動費', '組織活動費', 0, 600_000, 'r101.pdf', 'org101.pdf'),
                    (15, 101, '民間企業', None, '少額1本株式会社', '東京都', '政治活動費', '組織活動費', 0, 50_000, 'r101.pdf', 'org101.pdf'),
                ],
            )
            conn.commit()
            _m, rnodes, _e = export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            by_label = {n['label']: n for n in rnodes}
            high_1 = by_label['高額1本株式会社']
            mid_multi = by_label['中額複数株式会社']
            mid_single = by_label['中額単発株式会社']
            low_1 = by_label['少額1本株式会社']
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
                dense_conn.execute(
                    'INSERT INTO donors VALUES (?, ?, ?, ?)',
                    (k, f'dense_corp_{k}', '法人', ''),
                )
                dense_conn.execute(
                    'INSERT INTO income_details VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (k, 101, k, '法人', f'密集商事{k}株式会社', '東京都', '', '', 1_200_000, 'r101.pdf', 'org101.pdf'),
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
    conn.executescript(
        '''
        CREATE TABLE prefectures (pref_code TEXT PRIMARY KEY, pref_name TEXT);
        CREATE TABLE parties (party_id INTEGER PRIMARY KEY, party_name TEXT, party_full_name TEXT);
        CREATE TABLE entities (
            entity_id TEXT PRIMARY KEY,
            entity_type TEXT,
            canonical_name TEXT,
            prefecture TEXT,
            occupation TEXT,
            merged_into_id TEXT
        );
        CREATE TABLE entity_id_aliases (
            old_entity_id TEXT PRIMARY KEY,
            new_entity_id TEXT
        );
        CREATE TABLE organizations (
            org_id INTEGER PRIMARY KEY,
            org_name TEXT,
            org_category TEXT,
            pref_code TEXT,
            source_pdf_name TEXT,
            org_source_pdf_name TEXT,
            entity_id TEXT
        );
        CREATE TABLE politicians (
            politician_id INTEGER PRIMARY KEY,
            diet_member_id TEXT,
            name TEXT,
            house TEXT,
            party TEXT,
            pref_code TEXT
        );
        CREATE TABLE organization_politician_links (org_id INTEGER, politician_id INTEGER);
        CREATE TABLE organization_party_links (org_id INTEGER, party_id INTEGER);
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
            occupation_raw TEXT,
            entity_id TEXT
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
            org_source_pdf_name TEXT,
            donor_entity_id TEXT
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
            org_source_pdf_name TEXT,
            payee_entity_id TEXT
        );
        '''
    )
    conn.executemany('INSERT INTO prefectures VALUES (?, ?)', [('13', '東京都'), ('27', '大阪府')])
    conn.executemany('INSERT INTO parties VALUES (?, ?, ?)', [(1, '自民', '自由民主党'), (2, '維新', '日本維新の会')])
    conn.executemany(
        'INSERT INTO entities VALUES (?, ?, ?, ?, ?, ?)',
        [
            ('U000000000001', 'unidentified_corp', 'テスト商事(株)', '東京都', '', '1234567890123'),
            ('1234567890123', 'corporation', 'テスト商事株式会社', '東京都', '', ''),
            ('D000000000001', 'political_org', '甲政治団体', '東京都', '', ''),
            ('D000000000002', 'political_org', '乙政治団体', '大阪府', '', ''),
            ('D000000000003', 'political_org', '丙政治団体', '東京都', '', ''),
            ('P000000000099', 'individual', '山田 実名', '東京都', '弁護士', ''),
        ],
    )
    conn.execute("INSERT INTO entity_id_aliases VALUES ('U000000000001', '1234567890123')")
    conn.executemany(
        'INSERT INTO organizations VALUES (?, ?, ?, ?, ?, ?, ?)',
        [
            (1, '甲政治団体', '国会議員関係政治団体', '13', 'o1.pdf', 'o1.pdf', 'D000000000001'),
            (2, '乙政治団体', '政党の支部', '27', 'o2.pdf', 'o2.pdf', 'D000000000002'),
            (3, '丙政治団体', 'その他の政治団体', '13', 'o3.pdf', 'o3.pdf', 'D000000000003'),
        ],
    )
    conn.executemany('INSERT INTO organization_party_links VALUES (?, ?)', [(1, 1), (2, 2), (3, 1)])
    conn.executemany(
        'INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [
            (101, 1, 'R7', 2_000_000, 1_000_000, 'r1.pdf', 'r1.pdf', ''),
            (102, 2, 'R7', 1_000_000, 500_000, 'r2.pdf', 'r2.pdf', ''),
            (103, 3, 'R7', 500_000, 400_000, 'r3.pdf', 'r3.pdf', ''),
        ],
    )
    conn.executemany(
        'INSERT INTO donors VALUES (?, ?, ?, ?, ?)',
        [
            (1, 'corp_old', '法人その他の団体', '', 'U000000000001'),
            (2, 'org2_donor', '政治団体', '', 'D000000000002'),
            (3, 'indiv_99', '個人', '弁護士', 'P000000000099'),
        ],
    )
    conn.executemany(
        'INSERT INTO income_details VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [
            # Dual-role corporation (legacy U... resolved -> 1234567890123) donates to org:1
            (1, 101, 1, '法人その他の団体', 'テスト商事(株)', '東京都', '', '', 1_000_000, 'r1.pdf', 'r1.pdf', 'U000000000001'),
            # Reporting org:2 donates to org:1 -> connects org:2 -> org:1 directly
            (2, 101, 2, '政治団体', '乙政治団体', '大阪府', '', '', 500_000, 'r1.pdf', 'r1.pdf', 'D000000000002'),
            # Individual P000000000099 donates to org:1
            (3, 101, 3, '個人', '山田 実名', '東京都', '弁護士', '専門職', 500_000, 'r1.pdf', 'r1.pdf', 'P000000000099'),
        ],
    )
    conn.executemany(
        'INSERT INTO expense_details VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [
            # Expense from org:2 to テスト商事株式会社 (1234567890123)
            (1, 102, '法人その他の団体', None, 'テスト商事株式会社', '東京都', '経常経費', '事務所費', 0, 400_000, 'r2.pdf', 'r2.pdf', '1234567890123'),
            # Expense from org:1: 600,000 itemized + 400,000 is_other_aggregate complement
            (2, 101, '個人', None, '山田 実名', '東京都', '政治活動費', '調査研究費', 0, 600_000, 'r1.pdf', 'r1.pdf', 'P000000000099'),
            (3, 101, 'その他集約', None, 'その他の人件費', '', '経常経費', '人件費', 1, 400_000, 'r1.pdf', 'r1.pdf', ''),
            # Expense from org:3 to org:2 (recipient_org_id=None, matched by payee_entity_id='D000000000002')
            (4, 103, '政治団体', None, '乙政治団体', '大阪府', '政治活動費', '寄附・交付金', 0, 300_000, 'r3.pdf', 'r3.pdf', 'D000000000002'),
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
        self.assertIn('corp:1234567890123', nmap)
        self.assertNotIn('corp:U000000000001', nmap)
        corp = nmap['corp:1234567890123']
        self.assertEqual(corp['label'], 'テスト商事株式会社')
        self.assertEqual(corp['total_out'], 1_000_000)
        self.assertEqual(corp['total_in'], 400_000)
        self.assertEqual(corp['total_volume'], 1_400_000)
        # Dual-role corporation placed in Center column (BAND_CENTER)
        self.assertGreaterEqual(corp['x'], export_from_giin.BAND_CENTER[0])
        self.assertLessEqual(corp['x'], export_from_giin.BAND_CENTER[1])
        self.assertTrue(any(e['source_id'] == 'corp:1234567890123' and e['target_id'] == 'org:1' for e in edges))
        self.assertTrue(any(e['source_id'] == 'org:2' and e['target_id'] == 'corp:1234567890123' for e in edges))

    def test_entity_id_links_income_and_expense_to_active_org_directly(self):
        _meta, nodes, edges = export_from_giin.build_graph_for_year(self.conn, 'R7', anonymize_individuals=True)
        nmap = {n['node_id']: n for n in nodes}
        self.assertNotIn('extorg:D000000000002', nmap)
        self.assertEqual(nmap['org:2']['total_in'], 1_000_000)
        self.assertEqual(nmap['org:2']['total_out'], 500_000)
        self.assertTrue(any(e['edge_type'] == 'income' and e['source_id'] == 'org:2' and e['target_id'] == 'org:1' for e in edges))
        self.assertTrue(any(e['edge_type'] == 'expense' and e['source_id'] == 'org:3' and e['target_id'] == 'org:2' for e in edges))

    def test_entity_id_unifies_individual_safely_in_public_and_local_modes(self):
        _m_pub, pub_nodes, _e_pub = export_from_giin.build_graph_for_year(self.conn, 'R7', anonymize_individuals=True)
        pub_map = {n['node_id']: n for n in pub_nodes}
        self.assertIn('indiv:P000000000099', pub_map)
        self.assertEqual(pub_map['indiv:P000000000099']['total_out'], 500_000)
        self.assertEqual(pub_map['indiv:P000000000099']['total_in'], 600_000)
        self.assertEqual(pub_map['indiv:P000000000099']['label'], '個人（東京都・弁護士）')
        self.assertNotIn('山田 実名', [n['label'] for n in pub_nodes])

        _m_loc, loc_nodes, _e_loc = export_from_giin.build_graph_for_year(self.conn, 'R7', anonymize_individuals=False)
        loc_map = {n['node_id']: n for n in loc_nodes}
        self.assertEqual(loc_map['indiv:P000000000099']['label'], '山田 実名')

    def test_is_other_aggregate_excluded_from_itemized_exp_for_d1_other_exp(self):
        meta, nodes, edges = export_from_giin.build_graph_for_year(self.conn, 'R7', anonymize_individuals=True)
        nmap = {n['node_id']: n for n in nodes}
        self.assertIn('other_exp:1', nmap)
        self.assertEqual(nmap['other_exp:1']['total_in'], 400_000)
        self.assertTrue(any(e['source_id'] == 'org:1' and e['target_id'] == 'other_exp:1' and e['amount'] == 400_000 for e in edges))

        with tempfile.TemporaryDirectory() as tmpd:
            export_from_giin.write_static_snapshots([meta], nodes, edges, static_dir=tmpd, target='public', anonymize_individuals=True)
            with open(os.path.join(tmpd, 'graph_R7_t2.json'), 'r', encoding='utf-8') as f:
                g2 = json.load(f)
            nid_idx = g2['node_cols'].index('node_id')
            self.assertNotIn('other_exp:1', [row[nid_idx] for row in g2['nodes']])
            with open(os.path.join(tmpd, 'search_R7_all.json'), 'r', encoding='utf-8') as f:
                s = json.load(f)
            lbl_idx = s['cols'].index('label')
            self.assertNotIn('山田 実名', [row[lbl_idx] for row in s['rows']])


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
            conn.execute('CREATE TABLE reports (report_id INTEGER PRIMARY KEY)')
            with self.assertRaises(RuntimeError) as ctx:
                export_from_giin.build_graph_for_year(conn, 'R7', anonymize_individuals=True)
            self.assertIn('missing required table', str(ctx.exception))
        finally:
            conn.close()

    def test_seed_d1_fails_fast_on_missing_or_empty_batches_dir(self):
        import subprocess
        seed_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'seed_d1.py')
        with tempfile.TemporaryDirectory() as tmpd:
            # Missing batches dir
            proc1 = subprocess.run(
                [sys.executable, seed_script, '--batches-dir', os.path.join(tmpd, 'missing')],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
            )
            self.assertNotEqual(proc1.returncode, 0)

            # Empty batches dir (0 seed_*.sql)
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

                # Verify Wave 0 MVP-first interleaving with a tight write budget
                tmp_mvp = os.path.join(tmpd, 'mvp_tight')
                files_mvp = export_from_giin.write_sql_batches(
                    [meta], nodes, edges, tmp_mvp, batch_size=2, mvp_write_budget=30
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

            # 4 batches of 500 graph_nodes each (~1000 rows_written per batch)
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

            # Day 1: max_writes=2500 -> init (12) + batch 1 (1000) + batch 2 (1000) = 2012 writes; stops before batch 3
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

            # Same-day re-run with budget=2012 stops cleanly without running batch 3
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

            # Day 2: resumes at batch 3 without re-applying 0001_init.sql and finishes batch 3 & 4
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


if __name__ == '__main__':
    unittest.main()
