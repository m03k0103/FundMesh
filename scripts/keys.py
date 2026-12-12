# -*- coding: utf-8 -*-
"""Self-contained FundMesh unified key validator and generator.

Contract-tested against Giin/pipeline/keys.py and Giin/pipeline/entity_id/validator.py.
"""

import hashlib
import re
from typing import Optional
import unicodedata

_ENTITY_TYPE_BY_PREFIX = {
    'D': 'political_org',
    'U': 'unidentified_corp',
    'M': 'politician',
    'P': 'individual',
}

_PREFIXED_ID_RE = re.compile(r'^[DUMP]\d{12}$')
_CORP_NUM_RE = re.compile(r'^[1-9]\d{12}$')

FISCAL_YEAR_RE = re.compile(r'^R\d+$')
SYNTHETIC_SUFFIXES = ('other_in', 'other_out')
EDGE_TYPES = ('income', 'expense', 'affiliation')
NODE_ID_RE = re.compile(r'^(?:[DUMP]\d{12}|[1-9]\d{12})(?:#(?:other_in|other_out))?$')


def compute_corporate_check_digit(base12: str) -> str:
    """Compute the NTA check digit for the 12-digit base of a Japanese corporate number."""
    if not re.fullmatch(r'\d{12}', base12 or ''):
        raise ValueError(f'base12 must be exactly 12 digits, got: {base12!r}')
    total = 0
    for n, ch in enumerate(reversed(base12), start=1):
        weight = 1 if (n % 2 == 1) else 2
        total += int(ch) * weight
    return str(9 - (total % 9))


def is_valid_corporate_number(value: str) -> bool:
    """Return True if value is a structurally valid 13-digit NTA corporate number with matching check digit."""
    s = (value or '').strip()
    if not _CORP_NUM_RE.match(s):
        return False
    expected_cd = compute_corporate_check_digit(s[1:])
    return s[0] == expected_cd


def is_valid_entity_id(value: str) -> bool:
    """Return True if value matches either a valid 13-digit corporate number or [DUMP]+12 digits."""
    s = (value or '').strip()
    if len(s) != 13:
        return False
    if _PREFIXED_ID_RE.match(s):
        return True
    return is_valid_corporate_number(s)


def classify_entity_id(entity_id: str) -> str:
    """Classify a valid 13-digit unified entity ID into its semantic entity_type."""
    s = (entity_id or '').strip()
    if not is_valid_entity_id(s):
        raise ValueError(f'Invalid 13-char unified entity_id: {entity_id!r}')
    prefix = s[0]
    if prefix in _ENTITY_TYPE_BY_PREFIX:
        return _ENTITY_TYPE_BY_PREFIX[prefix]
    return 'corporation'


def fiscal_year_code(label: str) -> str:
    """Convert a fiscal-year representation (e.g. '令和7年', '令和元年', '2025年', 'R7') to 'R{n}'."""
    text = unicodedata.normalize('NFKC', str(label or '')).strip()
    if not text:
        raise ValueError(f'Empty fiscal year label: {label!r}')

    m_r = re.fullmatch(r'r\s*(\d+)', text, re.IGNORECASE)
    if m_r:
        num = int(m_r.group(1))
        if num < 1:
            raise ValueError(f'Fiscal year number must be >= 1: {label!r}')
        return f'R{num}'

    m_reiwa = re.search(r'令和\s*(元|\d+)\s*年', text)
    if m_reiwa:
        tok = m_reiwa.group(1)
        num = 1 if tok == '元' else int(tok)
        if num < 1:
            raise ValueError(f'Reiwa year number must be >= 1: {label!r}')
        return f'R{num}'

    m_west = re.fullmatch(r'(\d{4})\s*年?', text)
    if m_west:
        yr = int(m_west.group(1))
        if yr < 2019:
            raise ValueError(f'Western year must be >= 2019 (Reiwa era): {label!r}')
        return f'R{yr - 2018}'

    raise ValueError(f'Unrecognized fiscal year label: {label!r}')


def fiscal_year_label(code: str) -> str:
    """Convert canonical fiscal_year code ('R7', 'R1') to Japanese era label ('令和7年', '令和元年')."""
    s = unicodedata.normalize('NFKC', str(code or '')).strip().upper()
    if not FISCAL_YEAR_RE.match(s):
        raise ValueError(f'Invalid fiscal_year code (expected R<int>): {code!r}')
    num = int(s[1:])
    if num < 1:
        raise ValueError(f'fiscal_year number must be >= 1: {code!r}')
    if num == 1:
        return '令和元年'
    return f'令和{num}年'


def is_valid_node_id(node_id: str) -> bool:
    """Return True if node_id is a valid 13-char unique_entity_id with optional '#other_in'|'#other_out'."""
    s = str(node_id or '').strip()
    if not NODE_ID_RE.match(s):
        return False
    base = s.split('#', 1)[0]
    return is_valid_entity_id(base)


def make_node_id(unique_entity_id: str, synthetic: Optional[str] = None) -> str:
    """Build D1 graph node_id from canonical 13-char unique_entity_id and optional synthetic role."""
    uid = str(unique_entity_id or '').strip()
    if not is_valid_entity_id(uid):
        raise ValueError(f'Invalid 13-char unique_entity_id for node_id: {unique_entity_id!r}')
    if synthetic is None:
        return uid
    if synthetic not in SYNTHETIC_SUFFIXES:
        raise ValueError(f'Invalid synthetic node suffix (expected {SYNTHETIC_SUFFIXES}): {synthetic!r}')
    return f'{uid}#{synthetic}'


def make_edge_id(
    fiscal_year: str,
    src_node_id: str,
    tgt_node_id: str,
    edge_type: str,
    category: Optional[str] = '',
) -> str:
    """Build deterministic D1 graph edge_id '{fy}:{src}>{tgt}:{edge_type}:{sha1(category)[:8]}'."""
    fy = str(fiscal_year or '').strip()
    if not FISCAL_YEAR_RE.match(fy) or int(fy[1:]) < 1:
        raise ValueError(f'Invalid fiscal_year code: {fiscal_year!r}')
    src = str(src_node_id or '').strip()
    tgt = str(tgt_node_id or '').strip()
    if not is_valid_node_id(src):
        raise ValueError(f'Invalid src_node_id: {src_node_id!r}')
    if not is_valid_node_id(tgt):
        raise ValueError(f'Invalid tgt_node_id: {tgt_node_id!r}')
    if edge_type not in EDGE_TYPES:
        raise ValueError(f'Invalid edge_type (expected {EDGE_TYPES}): {edge_type!r}')
    cat_hash = hashlib.sha1(str(category or '').encode('utf-8')).hexdigest()[:8]
    return f'{fy}:{src}>{tgt}:{edge_type}:{cat_hash}'
