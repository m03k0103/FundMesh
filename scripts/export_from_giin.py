#!/usr/bin/env python3
"""
Giin 公開用 SQLite DB (data/political_funds_public.db) から
FundMesh (Cloudflare D1) 用のグラフノード・エッジ SQL バッチを生成する。

- 個人情報保護: 個人の詳細住所はソースDB自体に存在せず、都道府県・職業カテゴリのみ出力。
- 0円団体除外: 対象年度で収入・支出ともに0円の政治団体は完全に除外。
- 事前レイアウト: 政党セクター別の螺旋クラスタ配置 (x, y) と LOD 階層 (1/2/3) を算出。
"""

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
from collections import defaultdict
from typing import Any, Dict, List, Tuple

DEFAULT_GIIN_PUBLIC_DB = r'D:\dev\Giin\data\political_funds_public.db'
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT_DIR = os.path.join(BASE_DIR, 'migrations', 'seed_batches')

PARTY_COLORS: Dict[str, str] = {
    '自民': '#3CA324',
    '自由民主党': '#3CA324',
    '維新': '#6FBA2C',
    '日本維新の会': '#6FBA2C',
    '国民': '#F8BC00',
    '国民民主党': '#F8BC00',
    '公明': '#F55881',
    '公明党': '#F55881',
    '立憲': '#004098',
    '立憲民主党': '#004098',
    '参政': '#D85D0F',
    '参政党': '#D85D0F',
    '民主改革の会': '#1FACE0',
    'みらい': '#66FFCC',
    'チームみらい': '#66FFCC',
    '共産': '#DB001C',
    '日本共産党': '#DB001C',
    'いのち': '#E4027E',
    'いのちの党': '#E4027E',
    'れいわ': '#E4027E',
    '社民': '#01A8EC',
    '社会民主党': '#01A8EC',
    '保守': '#0A82DC',
    '日本保守党': '#0A82DC',
    '中道': '#0073BD',
    '中道改革連合': '#0073BD',
    '沖縄': '#0284C7',
    '無所属': '#64748B',
}

FY_LABELS = {'R7': '令和7年', 'R6': '令和6年'}

PARTY_FORMAL_NAMES: Dict[str, str] = {
    '自民': '自由民主党',
    '立憲': '立憲民主党',
    '維新': '日本維新の会',
    '国民': '国民民主党',
    '公明': '公明党',
    '参政': '参政党',
    'みらい': 'チームみらい',
    '共産': '日本共産党',
    'いのち': 'いのちの党（旧・れいわ新選組）',
    '社民': '社会民主党',
    '保守': '日本保守党',
    '中道': '中道改革連合',
    '民主改革の会': '民主改革の会',
    '沖縄': '沖縄の風',
    '無所属': '無所属',
}

SPLIT_PDF_RE = re.compile(r'(?:[（(]\s*[0-9０-９]+\s*[／/]\s*[0-9０-９]+\s*[）)]|〔[^〕]*〕)')


def normalize_org_name(name: str) -> str:
    """分割PDFサフィックス（例: '（１０／１１）〔支出(6)〕'）を除去して団体名を正規化する。"""
    cleaned = SPLIT_PDF_RE.sub('', name or '')
    return re.sub(r'\s+', ' ', cleaned).strip()


def party_color(party: str) -> str:
    return PARTY_COLORS.get((party or '').strip(), '#64748B')


def _stable_angle(key: str) -> float:
    h = int(hashlib.sha256(key.encode('utf-8')).hexdigest()[:8], 16)
    return (h % 36000) / 36000.0 * 2.0 * math.pi


def _log_size(volume: int, lo: float, hi: float, scale: float = 1e9) -> float:
    if volume <= 0:
        return lo
    ratio = min(1.0, math.log10(max(1, volume)) / math.log10(scale))
    return round(lo + (hi - lo) * max(0.0, ratio), 2)


def _sql_str(val: Any) -> str:
    if val is None:
        return "''"
    s = str(val).replace("'", "''")
    return f"'{s}'"


def build_graph_for_year(conn: sqlite3.Connection, fy: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
    conn.row_factory = sqlite3.Row

    # Load formal party names from parties table (fallback to PARTY_FORMAL_NAMES)
    formal_party_map = dict(PARTY_FORMAL_NAMES)
    try:
        for pr in conn.execute('SELECT party_name, party_full_name FROM parties').fetchall():
            short = (pr['party_name'] or '').strip()
            full = (pr['party_full_name'] or '').strip()
            if short and full:
                formal_party_map[short] = full
    except sqlite3.OperationalError:
        pass

    def get_party_formal(short_name: str) -> str:
        s = (short_name or '').strip()
        return formal_party_map.get(s, s or '無所属')

    # Build canonical_org_id map to merge split-PDF organizations (e.g. '自由民主党本部（１／１１）...')
    split_groups: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    for orow in conn.execute(
        '''SELECT o.org_id, o.org_name, COALESCE(pf.pref_name, '') AS pref_name
           FROM organizations o
           LEFT JOIN prefectures pf ON pf.pref_code = o.pref_code'''
    ).fetchall():
        raw_name = orow['org_name'] or ''
        if SPLIT_PDF_RE.search(raw_name):
            norm = normalize_org_name(raw_name)
            if norm:
                split_groups[(norm, orow['pref_name'] or '')].append(int(orow['org_id']))

    canonical_org_id: Dict[int, int] = {}
    for _key, oids in split_groups.items():
        canon = min(oids)
        for oid_val in oids:
            canonical_org_id[oid_val] = canon

    def canon_oid(raw_oid: int) -> int:
        return canonical_org_id.get(raw_oid, raw_oid)

    # 1. Reports & orgs for this fiscal year
    reports = conn.execute(
        '''SELECT r.report_id, r.org_id, r.fiscal_year,
                  COALESCE(r.income_current_year, 0) AS inc_curr,
                  COALESCE(r.total_expense, 0) AS exp_tot,
                  COALESCE(NULLIF(r.org_source_pdf_name, ''), NULLIF(o.org_source_pdf_name, ''), r.source_pdf_name, o.source_pdf_name, '') AS src_pdf,
                  COALESCE(r.pdf_url, '') AS src_pdf_url,
                  o.org_name, COALESCE(o.org_category, '') AS org_category,
                  COALESCE(pf.pref_name, '') AS pref_name
           FROM reports r
           JOIN organizations o ON o.org_id = r.org_id
           LEFT JOIN prefectures pf ON pf.pref_code = o.pref_code
           WHERE r.fiscal_year = ?''',
        (fy,),
    ).fetchall()

    # Sum itemized income & expense per org_id
    inc_rows = conn.execute(
        '''SELECT r.org_id, i.donor_id, i.donor_type, i.payer_name,
                  COALESCE(d.donor_key, '') AS donor_key,
                  COALESCE(i.payer_prefecture, '不明') AS pref,
                  COALESCE(i.occupation_category, 'その他・不明') AS occ,
                  COALESCE(NULLIF(i.org_source_pdf_name, ''), NULLIF(r.org_source_pdf_name, ''), i.source_pdf_name, r.source_pdf_name, '') AS src_pdf,
                  COALESCE(r.pdf_url, '') AS src_pdf_url,
                  SUM(i.amount) AS amt, COUNT(*) AS cnt
           FROM income_details i
           JOIN reports r ON r.report_id = i.report_id
           LEFT JOIN donors d ON d.donor_id = i.donor_id
           WHERE r.fiscal_year = ? AND i.amount > 0
           GROUP BY r.org_id, COALESCE(d.donor_key, i.payer_name), i.donor_type''',
        (fy,),
    ).fetchall()

    exp_rows = conn.execute(
        '''SELECT r.org_id, e.recipient_type, e.recipient_org_id, e.payee_name,
                  COALESCE(e.payee_prefecture, '不明') AS pref,
                  COALESCE(e.category, '') AS cat,
                  e.is_other_aggregate,
                  COALESCE(NULLIF(e.org_source_pdf_name, ''), NULLIF(r.org_source_pdf_name, ''), e.source_pdf_name, r.source_pdf_name, '') AS src_pdf,
                  COALESCE(r.pdf_url, '') AS src_pdf_url,
                  SUM(e.amount) AS amt, COUNT(*) AS cnt
           FROM expense_details e
           JOIN reports r ON r.report_id = e.report_id
           WHERE r.fiscal_year = ? AND e.amount > 0
           GROUP BY r.org_id, e.recipient_type, COALESCE(e.recipient_org_id, -1), e.payee_name, e.is_other_aggregate''',
        (fy,),
    ).fetchall()

    inc_by_org: Dict[int, List[sqlite3.Row]] = defaultdict(list)
    inc_sum_by_org: Dict[int, int] = defaultdict(int)
    for r in inc_rows:
        oid = canon_oid(int(r['org_id']))
        inc_by_org[oid].append(r)
        inc_sum_by_org[oid] += int(r['amt'])

    exp_by_org: Dict[int, List[sqlite3.Row]] = defaultdict(list)
    exp_sum_by_org: Dict[int, int] = defaultdict(int)
    for r in exp_rows:
        oid = canon_oid(int(r['org_id']))
        exp_by_org[oid].append(r)
        exp_sum_by_org[oid] += int(r['amt'])

    # Aggregate report totals per canonical org_id (merging split-PDF reports)
    org_meta: Dict[int, Dict[str, Any]] = {}
    for r in reports:
        oid = canon_oid(int(r['org_id']))
        clean_name = normalize_org_name(r['org_name']) or r['org_name']
        cat = r['org_category'] or ''
        if oid not in org_meta:
            org_meta[oid] = {
                'org_id': oid,
                'org_name': clean_name,
                'org_category': cat,
                'pref_name': r['pref_name'],
                'inc_curr': 0,
                'exp_tot': 0,
                'src_pdf': r['src_pdf'],
                'src_pdf_url': r['src_pdf_url'],
            }
        elif org_meta[oid]['org_category'] in ('', 'その他の政治団体') and cat and cat != 'その他の政治団体':
            org_meta[oid]['org_category'] = cat
        org_meta[oid]['inc_curr'] += int(r['inc_curr'])
        org_meta[oid]['exp_tot'] += int(r['exp_tot'])
        if not org_meta[oid]['src_pdf'] and r['src_pdf']:
            org_meta[oid]['src_pdf'] = r['src_pdf']
        if not org_meta[oid]['src_pdf_url'] and r['src_pdf_url']:
            org_meta[oid]['src_pdf_url'] = r['src_pdf_url']

    # Filter out organizations where BOTH income AND expense are 0
    active_orgs: Dict[int, Dict[str, Any]] = {}
    for oid, om in org_meta.items():
        eff_inc = max(om['inc_curr'], inc_sum_by_org.get(oid, 0))
        eff_exp = max(om['exp_tot'], exp_sum_by_org.get(oid, 0))
        if eff_inc <= 0 and eff_exp <= 0:
            continue
        om['eff_inc'] = eff_inc
        om['eff_exp'] = eff_exp
        om['volume'] = eff_inc + eff_exp
        active_orgs[oid] = om

    # Load org -> party and org -> politician links
    org_party_map: Dict[int, List[str]] = defaultdict(list)
    for r in conn.execute(
        '''SELECT opl.org_id, pt.party_name
           FROM organization_party_links opl
           JOIN parties pt ON pt.party_id = opl.party_id'''
    ).fetchall():
        oid = canon_oid(int(r['org_id']))
        if oid in active_orgs and r['party_name'] not in org_party_map[oid]:
            org_party_map[oid].append(r['party_name'])

    org_pol_map: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    org_pol_seen: Dict[int, set[int]] = defaultdict(set)
    pol_info: Dict[int, Dict[str, Any]] = {}
    for r in conn.execute(
        '''SELECT opol.org_id, p.politician_id, p.diet_member_id, p.name, p.house, p.party,
                  COALESCE(pf.pref_name, '') AS pref_name
           FROM organization_politician_links opol
           JOIN politicians p ON p.politician_id = opol.politician_id
           LEFT JOIN prefectures pf ON pf.pref_code = p.pref_code
           GROUP BY opol.org_id, p.politician_id'''
    ).fetchall():
        oid = canon_oid(int(r['org_id']))
        if oid not in active_orgs:
            continue
        pid = int(r['politician_id'])
        if pid in org_pol_seen[oid]:
            continue
        org_pol_seen[oid].add(pid)
        p_obj = {
            'politician_id': pid,
            'diet_member_id': r['diet_member_id'] or '',
            'name': r['name'],
            'house': r['house'] or '',
            'party': r['party'] or '無所属',
            'pref_name': r['pref_name'] or '',
        }
        pol_info[pid] = p_obj
        org_pol_map[oid].append(p_obj)
        if p_obj['party'] and p_obj['party'] not in org_party_map[oid]:
            org_party_map[oid].append(p_obj['party'])

    nodes: Dict[str, Dict[str, Any]] = {}
    edges: Dict[str, Dict[str, Any]] = {}

    def ensure_node(nid: str, **kwargs):
        if nid not in nodes:
            nodes[nid] = {
                'fiscal_year': fy,
                'node_id': nid,
                'node_type': kwargs.get('node_type', 'organization'),
                'label': kwargs.get('label', nid),
                'party_name': kwargs.get('party_name', ''),
                'color': kwargs.get('color', '#64748B'),
                'x': 0.0,
                'y': 0.0,
                'size': 4.0,
                'total_in': 0,
                'total_out': 0,
                'total_volume': 0,
                'lod_tier': kwargs.get('lod_tier', 3),
                'org_category': kwargs.get('org_category', ''),
                'prefecture': kwargs.get('prefecture', ''),
                'occupation': kwargs.get('occupation', ''),
                'diet_member_id': kwargs.get('diet_member_id', ''),
                'house': kwargs.get('house', ''),
                'source_pdf_name': kwargs.get('source_pdf_name', ''),
                'source_pdf_url': kwargs.get('source_pdf_url', ''),
            }
        else:
            n = nodes[nid]
            n['lod_tier'] = min(n['lod_tier'], kwargs.get('lod_tier', 3))
            if not n['party_name'] and kwargs.get('party_name'):
                n['party_name'] = kwargs['party_name']
            if not n['prefecture'] and kwargs.get('prefecture'):
                n['prefecture'] = kwargs['prefecture']
            if not n['occupation'] and kwargs.get('occupation'):
                n['occupation'] = kwargs['occupation']

    def add_edge(src: str, tgt: str, etype: str, amount: int, tx_count: int, lod_tier: int, category: str = '', src_pdf: str = '', src_pdf_url: str = ''):
        if src == tgt:
            return
        eid = f'{etype}:{src}->{tgt}'
        if eid in edges:
            edges[eid]['amount'] += amount
            edges[eid]['tx_count'] += tx_count
            edges[eid]['lod_tier'] = min(edges[eid]['lod_tier'], lod_tier)
        else:
            edges[eid] = {
                'fiscal_year': fy,
                'edge_id': eid,
                'source_id': src,
                'target_id': tgt,
                'edge_type': etype,
                'amount': amount,
                'tx_count': tx_count,
                'lod_tier': lod_tier,
                'category': category,
                'source_pdf_name': src_pdf,
                'source_pdf_url': src_pdf_url,
            }

    # Rank active orgs by volume to assign lod_tier=1 to top 120 or >= 5M yen or having expense details
    sorted_oids = sorted(active_orgs.keys(), key=lambda oid: -active_orgs[oid]['volume'])
    top_tier1_orgs = set(sorted_oids[:120])

    party_vol: Dict[str, int] = defaultdict(int)
    pol_vol: Dict[int, Tuple[int, int]] = defaultdict(lambda: (0, 0))

    # 2. Add party, politician, and organization nodes + affiliation edges
    for oid, om in active_orgs.items():
        parties = org_party_map.get(oid, [])
        primary_party = parties[0] if parties else '無所属'
        org_nid = f'org:{oid}'
        org_lod = 1 if (oid in top_tier1_orgs or om['volume'] >= 5_000_000 or oid in exp_by_org) else 2
        ensure_node(
            org_nid,
            node_type='organization',
            label=om['org_name'],
            party_name=primary_party,
            color=party_color(primary_party),
            lod_tier=org_lod,
            org_category=om['org_category'],
            prefecture=om['pref_name'],
            source_pdf_name=om['src_pdf'],
            source_pdf_url=om['src_pdf_url'],
        )
        nodes[org_nid]['total_in'] = om['eff_inc']
        nodes[org_nid]['total_out'] = om['eff_exp']
        nodes[org_nid]['total_volume'] = om['volume']

        party_vol[primary_party] += om['volume']
        p_nid = f'party:{primary_party}'
        ensure_node(
            p_nid,
            node_type='party',
            label=get_party_formal(primary_party),
            party_name=primary_party,
            color=party_color(primary_party),
            lod_tier=1,
        )

        pols = org_pol_map.get(oid, [])
        if pols:
            for pol in pols:
                pid = pol['politician_id']
                pol_nid = f'pol:{pid}'
                pol_party = pol['party'] or primary_party
                ensure_node(
                    pol_nid,
                    node_type='politician',
                    label=pol['name'],
                    party_name=pol_party,
                    color=party_color(pol_party),
                    lod_tier=1 if org_lod == 1 else 2,
                    prefecture=pol['pref_name'],
                    diet_member_id=pol['diet_member_id'],
                    house=pol['house'],
                )
                prev_in, prev_out = pol_vol[pid]
                pol_vol[pid] = (prev_in + om['eff_inc'], prev_out + om['eff_exp'])
                # Party -> Politician affiliation
                pol_p_nid = f'party:{pol_party}'
                ensure_node(
                    pol_p_nid,
                    node_type='party',
                    label=get_party_formal(pol_party),
                    party_name=pol_party,
                    color=party_color(pol_party),
                    lod_tier=1,
                )
                add_edge(pol_p_nid, pol_nid, 'affiliation', 0, 1, 1 if org_lod == 1 else 2, '所属政党')
                add_edge(pol_nid, org_nid, 'affiliation', om['volume'], 1, org_lod, '関係政治団体', om['src_pdf'])
        else:
            add_edge(p_nid, org_nid, 'affiliation', om['volume'], 1, org_lod, '政党紐づけ', om['src_pdf'])

    # Update party & politician aggregated volumes
    for pname, vol in party_vol.items():
        pnid = f'party:{pname}'
        if pnid in nodes:
            nodes[pnid]['total_volume'] = vol
    for pid, (pin, pout) in pol_vol.items():
        pol_nid = f'pol:{pid}'
        if pol_nid in nodes:
            nodes[pol_nid]['total_in'] = pin
            nodes[pol_nid]['total_out'] = pout
            nodes[pol_nid]['total_volume'] = pin + pout

    # 3. Add income edges (donor -> org) & other_income aggregate
    for oid, om in active_orgs.items():
        org_nid = f'org:{oid}'
        primary_party = nodes[org_nid]['party_name']
        itemized_inc = 0
        for ir in inc_by_org.get(oid, []):
            amt = int(ir['amt'])
            cnt = int(ir['cnt'])
            itemized_inc += amt
            dtype = ir['donor_type'] or '個人'
            dname = (ir['payer_name'] or '不明').strip()
            dkey = ir['donor_key'] or hashlib.sha256(f'{dtype}|{dname}'.encode('utf-8')).hexdigest()[:16]
            if dtype == '個人':
                dnid = f'indiv:{dkey}'
                ntype = 'individual'
                dcolor = '#94A3B8'
                elod = 2 if amt >= 500_000 else 3
            elif dtype == '政治団体':
                dnid = f'extorg:{dkey}'
                ntype = 'corp'
                dcolor = '#8B5CF6'
                elod = 1 if amt >= 1_000_000 else (2 if amt >= 100_000 else 3)
            else:
                dnid = f'corp:{dkey}'
                ntype = 'corp'
                dcolor = '#F59E0B'
                elod = 1 if amt >= 1_000_000 else (2 if amt >= 100_000 else 3)

            ensure_node(
                dnid,
                node_type=ntype,
                label=dname,
                party_name=primary_party if ntype != 'individual' else '',
                color=dcolor,
                lod_tier=elod,
                org_category=dtype,
                prefecture=ir['pref'],
                occupation=ir['occ'],
                source_pdf_name=ir['src_pdf'],
                source_pdf_url=ir['src_pdf_url'],
            )
            nodes[dnid]['total_out'] += amt
            nodes[dnid]['total_volume'] += amt
            add_edge(dnid, org_nid, 'income', amt, cnt, elod, dtype, ir['src_pdf'], ir['src_pdf_url'])

        rem_inc = max(0, om['eff_inc'] - itemized_inc)
        if rem_inc > 0:
            oin_nid = f'other_inc:{oid}'
            ensure_node(
                oin_nid,
                node_type='other_income',
                label=f'その他の収入 ({om["org_name"][:12]})',
                party_name=primary_party,
                color='#38BDF8',
                lod_tier=2,
                org_category='その他収入（総括表差額）',
                prefecture=om['pref_name'],
                source_pdf_name=om['src_pdf'],
                source_pdf_url=om['src_pdf_url'],
            )
            nodes[oin_nid]['total_out'] = rem_inc
            nodes[oin_nid]['total_volume'] = rem_inc
            add_edge(oin_nid, org_nid, 'income', rem_inc, 1, 2, 'その他の収入', om['src_pdf'], om['src_pdf_url'])

        # 4. Add expense edges (org -> recipient) & other_expense aggregate
        itemized_exp = 0
        for er in exp_by_org.get(oid, []):
            amt = int(er['amt'])
            cnt = int(er['cnt'])
            itemized_exp += amt
            rtype = er['recipient_type'] or '不明'
            rname = (er['payee_name'] or '不明').strip()
            rec_oid_raw = er['recipient_org_id']
            rec_oid = canon_oid(int(rec_oid_raw)) if rec_oid_raw is not None else None

            if er['is_other_aggregate']:
                continue  # Folded into other_expense below

            if rec_oid is not None and rec_oid in active_orgs:
                rnid = f'org:{rec_oid}'
                elod = 1 if amt >= 1_000_000 else 2
            else:
                rkey = hashlib.sha256(f'{rtype}|{rname}|{er["pref"]}'.encode('utf-8')).hexdigest()[:16]
                if rtype == '個人':
                    rnid = f'indiv_exp:{rkey}'
                    ntype = 'individual'
                    rcolor = '#94A3B8'
                    elod = 2 if amt >= 500_000 else 3
                else:
                    rnid = f'corp_exp:{rkey}'
                    ntype = 'corp'
                    rcolor = '#8B5CF6' if rtype == '政治団体' else '#F59E0B'
                    elod = 1 if amt >= 1_000_000 else (2 if amt >= 100_000 else 3)
                ensure_node(
                    rnid,
                    node_type=ntype,
                    label=rname,
                    party_name='',
                    color=rcolor,
                    lod_tier=elod,
                    org_category=rtype,
                    prefecture=er['pref'],
                    source_pdf_name=er['src_pdf'],
                    source_pdf_url=er['src_pdf_url'],
                )
                nodes[rnid]['total_in'] += amt
                nodes[rnid]['total_volume'] += amt

            add_edge(org_nid, rnid, 'expense', amt, cnt, elod, er['cat'] or '支出', er['src_pdf'], er['src_pdf_url'])

        rem_exp = max(0, om['eff_exp'] - itemized_exp)
        if rem_exp > 0:
            oex_nid = f'other_exp:{oid}'
            ensure_node(
                oex_nid,
                node_type='other_expense',
                label=f'その他の支出 ({om["org_name"][:12]})',
                party_name=primary_party,
                color='#FB7185',
                lod_tier=2,
                org_category='その他支出（総括表差額）',
                prefecture=om['pref_name'],
                source_pdf_name=om['src_pdf'],
                source_pdf_url=om['src_pdf_url'],
            )
            nodes[oex_nid]['total_in'] = rem_exp
            nodes[oex_nid]['total_volume'] = rem_exp
            add_edge(org_nid, oex_nid, 'expense', rem_exp, 1, 2, 'その他の支出', om['src_pdf'], om['src_pdf_url'])

    # 5. Precompute clean radial-cluster coordinates (x, y) & node sizes
    party_nodes = [n for n in nodes.values() if n['node_type'] == 'party']
    party_nodes.sort(key=lambda n: -n['total_volume'])
    total_p_vol = sum(max(1, n['total_volume']) for n in party_nodes) or 1

    # Assign angular sectors proportional to sqrt(volume) so smaller parties remain readable
    weights = [math.sqrt(max(1e6, n['total_volume'])) for n in party_nodes]
    w_sum = sum(weights) or 1.0
    cur_angle = -math.pi / 2.0
    party_centers: Dict[str, Tuple[float, float, float]] = {}
    for pn, w in zip(party_nodes, weights):
        span = (w / w_sum) * 2.0 * math.pi
        mid_a = cur_angle + span / 2.0
        cur_angle += span
        r_ring = 480.0 if len(party_nodes) > 1 else 0.0
        px = round(math.cos(mid_a) * r_ring, 2)
        py = round(math.sin(mid_a) * r_ring, 2)
        pn['x'] = px
        pn['y'] = py
        pn['size'] = _log_size(pn['total_volume'], 14.0, 26.0, 3e9)
        party_centers[pn['party_name']] = (px, py, mid_a)

    # Place politicians around their party center
    pols_by_party: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for n in nodes.values():
        if n['node_type'] == 'politician':
            pols_by_party[n['party_name'] or '無所属'].append(n)
    for pname, plist in pols_by_party.items():
        plist.sort(key=lambda n: -n['total_volume'])
        cx, cy, base_a = party_centers.get(pname, (0.0, 0.0, 0.0))
        for idx, pn in enumerate(plist):
            r = 75.0 + 18.0 * math.sqrt(idx + 1)
            ang = base_a + idx * 2.399963229728653  # golden angle
            pn['x'] = round(cx + math.cos(ang) * r, 2)
            pn['y'] = round(cy + math.sin(ang) * r, 2)
            pn['size'] = _log_size(pn['total_volume'], 6.5, 13.5, 5e8)

    # Place organizations around their linked politician or party center
    orgs_by_anchor: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for oid in active_orgs:
        org_nid = f'org:{oid}'
        pols = org_pol_map.get(oid, [])
        anchor_id = f'pol:{pols[0]["politician_id"]}' if pols else f'party:{nodes[org_nid]["party_name"]}'
        orgs_by_anchor[anchor_id].append(nodes[org_nid])
    for anchor_id, olist in orgs_by_anchor.items():
        ax = nodes[anchor_id]['x'] if anchor_id in nodes else 0.0
        ay = nodes[anchor_id]['y'] if anchor_id in nodes else 0.0
        olist.sort(key=lambda n: -n['total_volume'])
        for idx, on in enumerate(olist):
            r = 42.0 + 16.0 * math.sqrt(idx + 1)
            ang = _stable_angle(on['node_id']) + idx * 2.399963229728653
            on['x'] = round(ax + math.cos(ang) * r, 2)
            on['y'] = round(ay + math.sin(ang) * r, 2)
            on['size'] = _log_size(on['total_volume'], 5.0, 16.0, 5e8)

    # Place donors, recipients, and other_inc/other_exp around their connected orgs
    neighbor_orgs: Dict[str, List[Tuple[float, float, int]]] = defaultdict(list)
    for e in edges.values():
        if e['edge_type'] == 'income' and e['target_id'].startswith('org:'):
            tgt = nodes[e['target_id']]
            neighbor_orgs[e['source_id']].append((tgt['x'], tgt['y'], e['amount']))
        elif e['edge_type'] == 'expense' and e['source_id'].startswith('org:'):
            src = nodes[e['source_id']]
            neighbor_orgs[e['target_id']].append((src['x'], src['y'], e['amount']))

    for nid, n in nodes.items():
        if n['node_type'] in ('party', 'politician', 'organization'):
            continue
        anchors = neighbor_orgs.get(nid, [])
        if anchors:
            w_tot = sum(max(1, a[2]) for a in anchors)
            cx = sum(a[0] * max(1, a[2]) for a in anchors) / w_tot
            cy = sum(a[1] * max(1, a[2]) for a in anchors) / w_tot
        else:
            cx, cy = 0.0, 0.0

        ang = _stable_angle(nid)
        if n['node_type'] == 'other_income':
            n['x'] = round(cx - 24.0 + math.cos(ang) * 6.0, 2)
            n['y'] = round(cy + math.sin(ang) * 14.0, 2)
            n['size'] = _log_size(n['total_volume'], 2.8, 7.0, 3e8)
        elif n['node_type'] == 'other_expense':
            n['x'] = round(cx + 24.0 + math.cos(ang) * 6.0, 2)
            n['y'] = round(cy + math.sin(ang) * 14.0, 2)
            n['size'] = _log_size(n['total_volume'], 2.8, 7.0, 3e8)
        elif n['node_type'] == 'corp':
            dist = 46.0 + (hash(nid) % 55)
            n['x'] = round(cx + math.cos(ang) * dist, 2)
            n['y'] = round(cy + math.sin(ang) * dist, 2)
            n['size'] = _log_size(n['total_volume'], 3.2, 9.5, 2e8)
        else:  # individual
            dist = 38.0 + (hash(nid) % 75)
            n['x'] = round(cx + math.cos(ang) * dist, 2)
            n['y'] = round(cy + math.sin(ang) * dist, 2)
            n['size'] = _log_size(n['total_volume'], 2.0, 5.5, 1e7)

    meta = {
        'fiscal_year': fy,
        'label': FY_LABELS.get(fy, fy),
        'org_count': len(active_orgs),
        'node_count': len(nodes),
        'edge_count': len(edges),
        'total_income': sum(om['eff_inc'] for om in active_orgs.values()),
        'total_expense': sum(om['eff_exp'] for om in active_orgs.values()),
    }
    return meta, list(nodes.values()), list(edges.values())


def write_sql_batches(
    metas: List[Dict[str, Any]],
    all_nodes: List[Dict[str, Any]],
    all_edges: List[Dict[str, Any]],
    out_dir: str,
    batch_size: int = 1500,
) -> List[str]:
    os.makedirs(out_dir, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith('.sql'):
            os.remove(os.path.join(out_dir, fn))

    files: List[str] = []
    idx = 0

    def emit(stmts: List[str]):
        nonlocal idx
        idx += 1
        path = os.path.join(out_dir, f'seed_{idx:03d}.sql')
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write('\n'.join(stmts) + '\n')
        files.append(path)

    # Batch 1: clear + meta_years
    init_stmts = [
        'DELETE FROM graph_edges;',
        'DELETE FROM graph_nodes;',
        'DELETE FROM meta_years;',
    ]
    for m in metas:
        init_stmts.append(
            f"INSERT INTO meta_years (fiscal_year, label, org_count, node_count, edge_count, total_income, total_expense) VALUES ("
            f"{_sql_str(m['fiscal_year'])}, {_sql_str(m['label'])}, {m['org_count']}, {m['node_count']}, {m['edge_count']}, {m['total_income']}, {m['total_expense']});"
        )
    emit(init_stmts)

    # Node batches
    for i in range(0, len(all_nodes), batch_size):
        chunk = all_nodes[i:i + batch_size]
        stmts = []
        for n in chunk:
            stmts.append(
                "INSERT INTO graph_nodes (fiscal_year, node_id, node_type, label, party_name, color, x, y, size, "
                "total_in, total_out, total_volume, lod_tier, org_category, prefecture, occupation, diet_member_id, house, source_pdf_name, source_pdf_url) VALUES ("
                f"{_sql_str(n['fiscal_year'])}, {_sql_str(n['node_id'])}, {_sql_str(n['node_type'])}, {_sql_str(n['label'])}, "
                f"{_sql_str(n['party_name'])}, {_sql_str(n['color'])}, {n['x']}, {n['y']}, {n['size']}, "
                f"{n['total_in']}, {n['total_out']}, {n['total_volume']}, {n['lod_tier']}, "
                f"{_sql_str(n['org_category'])}, {_sql_str(n['prefecture'])}, {_sql_str(n['occupation'])}, "
                f"{_sql_str(n['diet_member_id'])}, {_sql_str(n['house'])}, {_sql_str(n['source_pdf_name'])}, {_sql_str(n['source_pdf_url'])});"
            )
        emit(stmts)

    # Edge batches
    for i in range(0, len(all_edges), batch_size):
        chunk = all_edges[i:i + batch_size]
        stmts = []
        for e in chunk:
            stmts.append(
                "INSERT INTO graph_edges (fiscal_year, edge_id, source_id, target_id, edge_type, amount, tx_count, lod_tier, category, source_pdf_name, source_pdf_url) VALUES ("
                f"{_sql_str(e['fiscal_year'])}, {_sql_str(e['edge_id'])}, {_sql_str(e['source_id'])}, {_sql_str(e['target_id'])}, "
                f"{_sql_str(e['edge_type'])}, {e['amount']}, {e['tx_count']}, {e['lod_tier']}, "
                f"{_sql_str(e['category'])}, {_sql_str(e['source_pdf_name'])}, {_sql_str(e['source_pdf_url'])});"
            )
        emit(stmts)

    return files


def main():
    parser = argparse.ArgumentParser(description='Giin公開DBからFundMesh D1用SQLバッチを生成')
    parser.add_argument('--db', default=DEFAULT_GIIN_PUBLIC_DB, help='Giin公開SQLite DBパス')
    parser.add_argument('--out-dir', default=DEFAULT_OUT_DIR, help='SQLバッチ出力先ディレクトリ')
    parser.add_argument('--years', default='R7,R6', help='対象年度カンマ区切り')
    args = parser.parse_args()

    conn = sqlite3.connect(args.db)
    metas, all_nodes, all_edges = [], [], []
    try:
        for fy in [y.strip() for y in args.years.split(',') if y.strip()]:
            meta, nodes, edges = build_graph_for_year(conn, fy)
            metas.append(meta)
            all_nodes.extend(nodes)
            all_edges.extend(edges)
            print(f'[{fy}] orgs={meta["org_count"]}, nodes={meta["node_count"]}, edges={meta["edge_count"]}, inc={meta["total_income"]:,}, exp={meta["total_expense"]:,}')
    finally:
        conn.close()

    files = write_sql_batches(metas, all_nodes, all_edges, args.out_dir)
    summary_path = os.path.join(BASE_DIR, 'src', 'data', 'meta_summary.json')
    os.makedirs(os.path.dirname(summary_path), exist_ok=True)
    with open(summary_path, 'w', encoding='utf-8') as f:
        json.dump({'years': metas}, f, ensure_ascii=False, indent=2)
    print(f'[完了] SQLバッチ={len(files)}ファイル ({args.out_dir}), total_nodes={len(all_nodes)}, total_edges={len(all_edges)}')


if __name__ == '__main__':
    main()
