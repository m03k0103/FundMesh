import React, { useEffect, useState } from 'react';
import { X, ArrowDownLeft, ArrowUpRight, ArrowLeft, ArrowRight, Crosshair, FileText, ExternalLink, Flag, Trash2, Check, AlertTriangle, Building2, Search } from 'lucide-react';
import type { FeedbackIssueType, GraphEdgeRow, GraphNodeRow, OcrFeedbackItem, OrgCategoryBreakdown } from '../types/graph';
import {
  aggregateCounterpartyFlows,
  checkOrganizationBalance,
  createOcrFeedback,
  deleteOcrFeedback,
  fetchNodeFeedback,
  isLocalhostClient,
  partitionDetailEdges,
  updateOcrFeedbackStatus,
} from '../lib/api';
import { formatPrefectureDisplay, formatYen, formatYenCompact, getEdgeTypeLabel, getNodeTypeLabel, getNtaCorporateUrl, getPartyFormalName } from '../lib/format';

function isSafeHttpUrl(url: string | undefined): url is string {
  return Boolean(url && /^https?:\/\//i.test(url));
}

interface DetailPopupProps {
  selectedNode: GraphNodeRow | null;
  selectedEdge: GraphEdgeRow | null;
  getNodeById: (nodeId: string) => GraphNodeRow | undefined;
  neighborEdges: GraphEdgeRow[];
  otherIncomeAmount?: number;
  otherExpenseAmount?: number;
  breakdown?: OrgCategoryBreakdown | null;
  isLoadingNeighbors: boolean;
  topOffset?: number;
  canGoBack?: boolean;
  canGoForward?: boolean;
  onGoBack?: () => void;
  onGoForward?: () => void;
  onHoverPeer?: (nodeId: string | null) => void;
  onClose: () => void;
  onFocusNode: (nodeId: string) => void;
}

const DEFAULT_LIST_LIMIT = 25;

export const DetailPopup: React.FC<DetailPopupProps> = ({
  selectedNode,
  selectedEdge,
  getNodeById,
  neighborEdges,
  breakdown = null,
  isLoadingNeighbors,
  topOffset = 136,
  canGoBack = false,
  canGoForward = false,
  onGoBack,
  onGoForward,
  onHoverPeer,
  onClose,
  onFocusNode,
}) => {
  const isLocalHost = isLocalhostClient();
  const [feedbackItems, setFeedbackItems] = useState<OcrFeedbackItem[]>([]);
  const [issueType, setIssueType] = useState<FeedbackIssueType>('amount_error');
  const [noteInput, setNoteInput] = useState('');
  const [savingFeedback, setSavingFeedback] = useState(false);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);
  const [incomingLimit, setIncomingLimit] = useState(DEFAULT_LIST_LIMIT);
  const [outgoingLimit, setOutgoingLimit] = useState(DEFAULT_LIST_LIMIT);
  const [affiliationsLimit, setAffiliationsLimit] = useState(DEFAULT_LIST_LIMIT);
  const [incomingFilter, setIncomingFilter] = useState('');
  const [outgoingFilter, setOutgoingFilter] = useState('');
  const [affiliationsFilter, setAffiliationsFilter] = useState('');
  const [showZeroIncomeRows, setShowZeroIncomeRows] = useState(false);
  const [showZeroExpenseRows, setShowZeroExpenseRows] = useState(false);

  useEffect(() => {
    setIncomingLimit(DEFAULT_LIST_LIMIT);
    setOutgoingLimit(DEFAULT_LIST_LIMIT);
    setAffiliationsLimit(DEFAULT_LIST_LIMIT);
    setIncomingFilter('');
    setOutgoingFilter('');
    setAffiliationsFilter('');
    setShowZeroIncomeRows(false);
    setShowZeroExpenseRows(false);
    onHoverPeer?.(null);
  }, [selectedNode?.node_id, onHoverPeer]);

  useEffect(() => {
    return () => {
      onHoverPeer?.(null);
    };
  }, [onHoverPeer]);

  useEffect(() => {
    if (!isLocalHost || !selectedNode) {
      setFeedbackItems([]);
      setFeedbackError(null);
      return;
    }
    let cancelled = false;
    fetchNodeFeedback(selectedNode.fiscal_year, selectedNode.node_id, selectedNode.report_uid)
      .then((items) => {
        if (!cancelled) setFeedbackItems(items);
      })
      .catch(() => {
        if (!cancelled) setFeedbackItems([]);
      });
    return () => {
      cancelled = true;
    };
  }, [isLocalHost, selectedNode?.fiscal_year, selectedNode?.node_id, selectedNode?.report_uid]);

  if (!selectedNode && !selectedEdge) return null;

  if (selectedEdge && !selectedNode) {
    const src = getNodeById(selectedEdge.source_id);
    const tgt = getNodeById(selectedEdge.target_id);
    return (
      <aside
        className="detail-popup-sheet glass-panel rounded-2xl p-4 shadow-2xl overflow-y-auto"
        style={
          {
            '--detail-top': `${topOffset}px`,
            '--detail-max-h': `calc(100vh - ${topOffset + 16}px)`,
          } as React.CSSProperties
        }
      >
        <div className="sm:hidden w-10 h-1 rounded-full bg-slate-400/50 mx-auto mb-2.5" />
        <div className="flex items-start justify-between gap-2 mb-3">
          <div>
            <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-blue-500/15 text-blue-400">
              {getEdgeTypeLabel(selectedEdge.edge_type)}
            </span>
            <h2 className="text-sm font-bold mt-1.5">資金フロー詳細</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="閉じる"
            className="p-1 rounded-lg hover:bg-slate-500/20 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="space-y-2.5 text-xs">
          <div className="p-3 rounded-xl" style={{ backgroundColor: 'var(--bg-subtle)' }}>
            <div className="text-[11px] opacity-70">金額 / 件数</div>
            <div className="text-lg font-bold font-mono mt-0.5">
              {formatYen(selectedEdge.amount)}
              <span className="text-xs font-normal opacity-75 ml-2">({selectedEdge.tx_count}件)</span>
            </div>
          </div>

          <div className="space-y-1.5">
            <div className="text-[11px] opacity-70">送金元 (From)</div>
            <button
              type="button"
              onClick={() => onFocusNode(selectedEdge.source_id)}
              className="w-full text-left px-2.5 py-1.5 rounded-lg border hover:bg-blue-500/10 font-medium cursor-pointer"
              style={{ borderColor: 'var(--border-color)' }}
            >
              {src ? src.label : selectedEdge.source_id}
            </button>
            <div className="text-[11px] opacity-70 pt-1">送金先 (To)</div>
            <button
              type="button"
              onClick={() => onFocusNode(selectedEdge.target_id)}
              className="w-full text-left px-2.5 py-1.5 rounded-lg border hover:bg-blue-500/10 font-medium cursor-pointer"
              style={{ borderColor: 'var(--border-color)' }}
            >
              {tgt ? tgt.label : selectedEdge.target_id}
            </button>
          </div>

          {selectedEdge.category && (
            <div className="text-[11px] opacity-75">区分: {selectedEdge.category}</div>
          )}
          {selectedEdge.source_pdf_name && (
            <div className="flex items-center gap-1.5 text-[11px] opacity-85 break-all">
              <FileText className="w-3.5 h-3.5 shrink-0" />
              {isSafeHttpUrl(selectedEdge.source_pdf_url) ? (
                <a
                  href={selectedEdge.source_pdf_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-sky-400 hover:text-sky-300 hover:underline"
                >
                  <span>{selectedEdge.source_pdf_name}</span>
                  <ExternalLink className="w-3 h-3 shrink-0" />
                </a>
              ) : (
                <span>{selectedEdge.source_pdf_name}</span>
              )}
            </div>
          )}
        </div>
      </aside>
    );
  }

  if (!selectedNode) return null;

  const { incoming: rawIncoming, outgoing: rawOutgoing, affiliations } = partitionDetailEdges(selectedNode, neighborEdges);
  const incoming = aggregateCounterpartyFlows(rawIncoming, 'incoming');
  const outgoing = aggregateCounterpartyFlows(rawOutgoing, 'outgoing');
  const isOrgNode = selectedNode.node_type === 'organization' || selectedNode.node_type === 'party';
  const orgBalance =
    isOrgNode && !isLoadingNeighbors && breakdown
      ? checkOrganizationBalance(selectedNode, incoming, outgoing, 0, 0, breakdown)
      : null;
  const ntaCorporateUrl = getNtaCorporateUrl(selectedNode.node_id, selectedNode.node_type);
  const incomeBreakdownRows: Array<{ label: string; amount: number }> = breakdown
    ? [
        { label: '党費・会費', amount: Number(breakdown.dues_amount || 0) },
        { label: '寄附（個人献金）', amount: Number(breakdown.donation_individual || 0) },
        { label: '寄附（企業・団体献金）', amount: Number(breakdown.donation_corp || 0) },
        { label: '寄附（政治団体）', amount: Number(breakdown.donation_political_org || 0) },
        ...(Number(breakdown.donation_anonymous || 0) > 0
          ? [{ label: '政党匿名寄附', amount: Number(breakdown.donation_anonymous || 0) }]
          : []),
        { label: '事業（パーティー等）', amount: Number(breakdown.business_income_total || 0) },
        { label: '借入金', amount: Number(breakdown.loan_income_total || 0) },
        { label: '本部・支部からの交付金', amount: Number(breakdown.grant_income_total || 0) },
        { label: 'その他の収入', amount: Number(breakdown.other_income_total || 0) },
      ]
    : [];
  const expenseBreakdownRows: Array<{ label: string; amount: number }> = breakdown
    ? [
        { label: '経常経費', amount: Number(breakdown.ordinary_expense_total || 0) },
        { label: '政治活動費', amount: Number(breakdown.political_expense_total || 0) },
      ]
    : [];

  const incomeQuery = incomingFilter.trim().toLowerCase();
  const filteredIncoming = incomeQuery
    ? incoming.filter((e) => {
        const peer = getNodeById(e.source_id);
        return (
          (peer?.label || e.source_id).toLowerCase().includes(incomeQuery) ||
          (e.category || '').toLowerCase().includes(incomeQuery)
        );
      })
    : incoming;

  const outgoingQuery = outgoingFilter.trim().toLowerCase();
  const filteredOutgoing = outgoingQuery
    ? outgoing.filter((e) => {
        const peer = getNodeById(e.target_id);
        return (
          (peer?.label || e.target_id).toLowerCase().includes(outgoingQuery) ||
          (e.category || '').toLowerCase().includes(outgoingQuery)
        );
      })
    : outgoing;

  const affiliationsQuery = affiliationsFilter.trim().toLowerCase();
  const filteredAffiliations = affiliationsQuery
    ? affiliations.filter((e) => {
        const peerId = e.source_id === selectedNode.node_id ? e.target_id : e.source_id;
        const peer = getNodeById(peerId);
        const typeLabel = peer ? getNodeTypeLabel(peer.node_type, peer.org_category) : '';
        return (
          (peer?.label || peerId).toLowerCase().includes(affiliationsQuery) ||
          typeLabel.toLowerCase().includes(affiliationsQuery)
        );
      })
    : affiliations;

  const incomeBreakdownTotal = incomeBreakdownRows.reduce((s, r) => s + Math.max(0, r.amount), 0);
  const expenseBreakdownTotal = expenseBreakdownRows.reduce((s, r) => s + Math.max(0, r.amount), 0);
  const zeroIncomeRowCount = incomeBreakdownRows.filter((r) => r.amount === 0).length;
  const zeroExpenseRowCount = expenseBreakdownRows.filter((r) => r.amount === 0).length;
  const visibleIncomeRows =
    showZeroIncomeRows || zeroIncomeRowCount === incomeBreakdownRows.length
      ? incomeBreakdownRows
      : incomeBreakdownRows.filter((r) => r.amount !== 0);
  const visibleExpenseRows =
    showZeroExpenseRows || zeroExpenseRowCount === expenseBreakdownRows.length
      ? expenseBreakdownRows
      : expenseBreakdownRows.filter((r) => r.amount !== 0);

  return (
    <aside
      className="detail-popup-sheet glass-panel rounded-2xl p-4 shadow-2xl overflow-y-auto"
      style={
        {
          '--detail-top': `${topOffset}px`,
          '--detail-max-h': `calc(100vh - ${topOffset + 16}px)`,
        } as React.CSSProperties
      }
    >
      <div className="sm:hidden w-10 h-1 rounded-full bg-slate-400/50 mx-auto mb-2.5" />
      <div className="flex items-start justify-between gap-2 mb-3">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span
              className="inline-block w-2.5 h-2.5 rounded-full shrink-0"
              style={{ backgroundColor: selectedNode.color }}
            />
            <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-slate-500/15">
              {getNodeTypeLabel(selectedNode.node_type, selectedNode.org_category)}
            </span>
            {selectedNode.party_name && selectedNode.node_type !== 'party' && (
              <span className="text-[11px] font-semibold opacity-80">{getPartyFormalName(selectedNode.party_name)}</span>
            )}
          </div>
          <h2 className="text-base font-bold mt-1 leading-snug break-words">{selectedNode.label}</h2>
          <div className="text-[11px] opacity-70 mt-0.5">
            {[
              selectedNode.org_category,
              selectedNode.house,
              formatPrefectureDisplay(selectedNode.prefecture),
              selectedNode.occupation,
            ]
              .filter(Boolean)
              .join(' / ')}
          </div>
          {(selectedNode.is_fund_management_org === 1 || selectedNode.is_diet_member_related_org === 1) && (
            <div className="flex items-center gap-1.5 flex-wrap mt-1.5">
              {selectedNode.is_fund_management_org === 1 && (
                <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded-full bg-amber-500/15 text-amber-300 border border-amber-500/30">
                  資金管理団体
                </span>
              )}
              {selectedNode.is_diet_member_related_org === 1 && (
                <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded-full bg-sky-500/15 text-sky-300 border border-sky-500/30">
                  {selectedNode.law_clause
                    ? `国会議員関係政治団体（${selectedNode.law_clause}）`
                    : '国会議員関係政治団体'}
                </span>
              )}
            </div>
          )}
        </div>
        <div className="flex items-center gap-0.5 shrink-0">
          {onGoBack && (
            <button
              id="detail-nav-back"
              type="button"
              onClick={onGoBack}
              disabled={!canGoBack}
              title="前のノードに戻る"
              aria-label="戻る"
              className="p-1.5 rounded-lg hover:bg-slate-500/20 cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed"
            >
              <ArrowLeft className="w-4 h-4" />
            </button>
          )}
          {onGoForward && (
            <button
              id="detail-nav-forward"
              type="button"
              onClick={onGoForward}
              disabled={!canGoForward}
              title="次のノードへ進む"
              aria-label="進む"
              className="p-1.5 rounded-lg hover:bg-slate-500/20 cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed"
            >
              <ArrowRight className="w-4 h-4" />
            </button>
          )}
          <button
            type="button"
            onClick={() => onFocusNode(selectedNode.node_id)}
            title="このノードへフォーカス"
            aria-label="フォーカス"
            className="p-1.5 rounded-lg hover:bg-slate-500/20 cursor-pointer"
          >
            <Crosshair className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={onClose}
            title="閉じる"
            aria-label="閉じる"
            className="p-1.5 rounded-lg hover:bg-slate-500/20 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      {ntaCorporateUrl && (
        <div className="flex items-center gap-1.5 text-[11px] opacity-85 mb-2 break-all">
          <Building2 className="w-3.5 h-3.5 shrink-0" />
          <span>法人番号: </span>
          <a
            id="detail-nta-corp-link"
            href={ntaCorporateUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-sky-400 hover:text-sky-300 hover:underline font-mono"
          >
            <span>{selectedNode.node_id}</span>
            <ExternalLink className="w-3 h-3 shrink-0" />
          </a>
        </div>
      )}

      {selectedNode.source_pdf_name && (
        <div className="flex items-center gap-1.5 text-[11px] opacity-85 mb-3 break-all">
          <FileText className="w-3.5 h-3.5 shrink-0" />
          <span>出典: </span>
          {isSafeHttpUrl(selectedNode.source_pdf_url) ? (
            <a
              href={selectedNode.source_pdf_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 text-sky-400 hover:text-sky-300 hover:underline"
            >
              <span>{selectedNode.source_pdf_name}</span>
              <ExternalLink className="w-3 h-3 shrink-0" />
            </a>
          ) : (
            <span>{selectedNode.source_pdf_name}</span>
          )}
        </div>
      )}

      {/* Income / Expense KPI cards */}
      <div className="grid grid-cols-2 gap-2 mb-3">
        <div className="p-2.5 rounded-xl" style={{ backgroundColor: 'var(--bg-subtle)' }}>
          <div className="text-[11px] flex items-center justify-between gap-1" style={{ color: 'var(--income-color)' }}>
            <span className="flex items-center gap-1">
              <ArrowDownLeft className="w-3.5 h-3.5 shrink-0" />
              <span>本年の収入</span>
            </span>
            {orgBalance && !orgBalance.incomeMatches && (
              <span
                className="text-[10px] font-semibold px-1 py-0.5 rounded border shrink-0"
                style={{
                  backgroundColor: 'var(--notice-bg)',
                  borderColor: 'var(--notice-border)',
                  color: 'var(--notice-text)',
                }}
              >
                データ調整中
              </span>
            )}
          </div>
          <div className="text-sm font-bold font-mono mt-0.5">{formatYen(selectedNode.total_in)}</div>
          {Number(selectedNode.total_in) >= 10_000_000 && (
            <div className="text-[10px] opacity-70 font-mono">約 {formatYenCompact(selectedNode.total_in)}</div>
          )}
        </div>
        <div className="p-2.5 rounded-xl" style={{ backgroundColor: 'var(--bg-subtle)' }}>
          <div className="text-[11px] flex items-center justify-between gap-1" style={{ color: 'var(--expense-color)' }}>
            <span className="flex items-center gap-1">
              <ArrowUpRight className="w-3.5 h-3.5 shrink-0" />
              <span>本年の支出</span>
            </span>
            {orgBalance && !orgBalance.expenseMatches && (
              <span
                className="text-[10px] font-semibold px-1 py-0.5 rounded border shrink-0"
                style={{
                  backgroundColor: 'var(--notice-bg)',
                  borderColor: 'var(--notice-border)',
                  color: 'var(--notice-text)',
                }}
              >
                データ調整中
              </span>
            )}
          </div>
          <div className="text-sm font-bold font-mono mt-0.5">{formatYen(selectedNode.total_out)}</div>
          {Number(selectedNode.total_out) >= 10_000_000 && (
            <div className="text-[10px] opacity-70 font-mono">約 {formatYenCompact(selectedNode.total_out)}</div>
          )}
        </div>
      </div>

      {orgBalance && !orgBalance.isConsistent && (
        <div
          id="detail-balance-mismatch-notice"
          className="mb-3 px-2.5 py-2 rounded-xl border text-[11px] flex items-start gap-2 leading-snug"
          style={{
            backgroundColor: 'var(--notice-bg)',
            borderColor: 'var(--notice-border)',
            color: 'var(--notice-text)',
          }}
        >
          <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
          <div className="space-y-0.5 min-w-0">
            <div className="font-semibold">データ調整中（本年の収支とカテゴリ内訳合計が一致していません）</div>
            {!orgBalance.incomeMatches && (
              <div className="opacity-90 font-mono text-[10px] break-all">
                本年の収入 ≠ 収入内訳合計（合計 {formatYen(orgBalance.incomeSum)}）
              </div>
            )}
            {!orgBalance.expenseMatches && (
              <div className="opacity-90 font-mono text-[10px] break-all">
                本年の支出 ≠ 支出内訳合計（合計 {formatYen(orgBalance.expenseSum)}）
              </div>
            )}
          </div>
        </div>
      )}

      {isLoadingNeighbors && neighborEdges.length === 0 ? (
        <div className="text-xs opacity-70 py-3 text-center">近傍の資金フローを取得中...</div>
      ) : (
        <div className="space-y-3 text-xs">
          {isLoadingNeighbors && (
            <div className="text-[11px] opacity-70 text-right">詳細フローを同期中...</div>
          )}

          {/* Income category breakdown (organization & party) */}
          {isOrgNode && breakdown && (
            <div className="p-2.5 rounded-xl space-y-1.5" style={{ backgroundColor: 'var(--bg-subtle)' }}>
              <div className="flex items-center justify-between gap-2">
                <span className="font-bold text-[11px]" style={{ color: 'var(--income-color)' }}>
                  収入内訳
                </span>
                {zeroIncomeRowCount > 0 && zeroIncomeRowCount < incomeBreakdownRows.length && (
                  <button
                    id="detail-toggle-zero-income"
                    type="button"
                    onClick={() => setShowZeroIncomeRows((v) => !v)}
                    className="text-[10px] opacity-70 hover:opacity-100 underline cursor-pointer"
                  >
                    {showZeroIncomeRows ? '0円項目を隠す' : `0円項目 (${zeroIncomeRowCount}件) を表示`}
                  </button>
                )}
              </div>
              {visibleIncomeRows.map((row) => {
                const pct = incomeBreakdownTotal > 0 ? (Math.max(0, row.amount) / incomeBreakdownTotal) * 100 : 0;
                return (
                  <div key={row.label} className={`space-y-0.5 text-[11px] ${row.amount === 0 ? 'opacity-50' : ''}`}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="opacity-85 truncate">{row.label}</span>
                      <span className="font-mono shrink-0">
                        {formatYen(row.amount)}
                        {incomeBreakdownTotal > 0 && row.amount > 0 && (
                          <span className="text-[10px] opacity-65 ml-1">({pct.toFixed(1)}%)</span>
                        )}
                      </span>
                    </div>
                    {incomeBreakdownTotal > 0 && (
                      <div className="h-[3px] w-full rounded-full bg-slate-500/15 overflow-hidden">
                        <div
                          className="h-full rounded-full transition-[width] duration-300"
                          style={{ width: `${Math.min(100, pct)}%`, backgroundColor: 'var(--income-color)' }}
                        />
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {/* Incoming list */}
          <div>
            <div className="font-bold text-[11px] mb-1.5 flex items-center justify-between" style={{ color: 'var(--income-color)' }}>
              <span>
                主な収入元 ({incomeQuery ? `${filteredIncoming.length} / ${incoming.length}` : incoming.length}件)
              </span>
            </div>
            {incoming.length > 10 && (
              <div className="relative flex items-center mb-1.5">
                <Search className="w-3 h-3 absolute left-2 opacity-60 pointer-events-none" />
                <input
                  id="detail-filter-incoming"
                  type="text"
                  value={incomingFilter}
                  onChange={(e) => {
                    setIncomingFilter(e.target.value);
                    setIncomingLimit(DEFAULT_LIST_LIMIT);
                  }}
                  placeholder="収入元を絞り込み..."
                  aria-label="主な収入元を絞り込み"
                  className="w-full pl-6 pr-6 py-1 rounded-lg border text-[11px] outline-none"
                  style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-color)', color: 'var(--text-primary)' }}
                />
                {incomingFilter && (
                  <button
                    type="button"
                    onClick={() => setIncomingFilter('')}
                    aria-label="収入元絞り込みクリア"
                    className="absolute right-1.5 opacity-60 hover:opacity-100 cursor-pointer"
                  >
                    <X className="w-3 h-3" />
                  </button>
                )}
              </div>
            )}
            {incoming.length === 0 ? (
              <div className="text-[11px] opacity-60">収入エッジなし</div>
            ) : filteredIncoming.length === 0 ? (
              <div className="text-[11px] opacity-60">一致する収入元がありません</div>
            ) : (
              <>
                <div className="space-y-1 max-h-56 overflow-y-auto pr-1">
                  {filteredIncoming.slice(0, incomingLimit).map((e) => {
                    const peer = getNodeById(e.source_id);
                    return (
                      <button
                        key={e.edge_id}
                        type="button"
                        onMouseEnter={() => onHoverPeer?.(e.source_id)}
                        onMouseLeave={() => onHoverPeer?.(null)}
                        onClick={() => onFocusNode(e.source_id)}
                        className="w-full text-left px-2 py-1.5 rounded-lg hover:bg-blue-500/10 flex items-center justify-between gap-2 cursor-pointer"
                        style={{ backgroundColor: 'var(--bg-subtle)' }}
                      >
                        <div className="min-w-0 flex-1">
                          <div className="truncate">{peer ? peer.label : e.source_id}</div>
                          {e.category && (
                            <div className="text-[10px] opacity-65 truncate">{e.category}</div>
                          )}
                        </div>
                        <span className="font-mono text-[11px] shrink-0">{formatYen(e.amount)}</span>
                      </button>
                    );
                  })}
                </div>
                {filteredIncoming.length > incomingLimit && (
                  <div className="mt-1.5 flex items-center gap-1.5 text-[10px]">
                    <button
                      type="button"
                      onClick={() => setIncomingLimit((n) => n + DEFAULT_LIST_LIMIT)}
                      className="flex-1 px-2 py-1 rounded-lg border hover:bg-blue-500/10 cursor-pointer"
                      style={{ borderColor: 'var(--border-color)' }}
                    >
                      さらに表示 (+{Math.min(DEFAULT_LIST_LIMIT, filteredIncoming.length - incomingLimit)}件 / 残 {filteredIncoming.length - incomingLimit}件)
                    </button>
                    <button
                      type="button"
                      onClick={() => setIncomingLimit(filteredIncoming.length)}
                      className="px-2 py-1 rounded-lg border hover:bg-blue-500/10 cursor-pointer shrink-0"
                      style={{ borderColor: 'var(--border-color)' }}
                    >
                      すべて ({filteredIncoming.length}件)
                    </button>
                  </div>
                )}
              </>
            )}
          </div>

          {/* Expense category breakdown (organization & party) */}
          {isOrgNode && breakdown && (
            <div className="p-2.5 rounded-xl space-y-1.5" style={{ backgroundColor: 'var(--bg-subtle)' }}>
              <div className="flex items-center justify-between gap-2">
                <span className="font-bold text-[11px]" style={{ color: 'var(--expense-color)' }}>
                  支出内訳
                </span>
                {zeroExpenseRowCount > 0 && zeroExpenseRowCount < expenseBreakdownRows.length && (
                  <button
                    id="detail-toggle-zero-expense"
                    type="button"
                    onClick={() => setShowZeroExpenseRows((v) => !v)}
                    className="text-[10px] opacity-70 hover:opacity-100 underline cursor-pointer"
                  >
                    {showZeroExpenseRows ? '0円項目を隠す' : `0円項目 (${zeroExpenseRowCount}件) を表示`}
                  </button>
                )}
              </div>
              {visibleExpenseRows.map((row) => {
                const pct = expenseBreakdownTotal > 0 ? (Math.max(0, row.amount) / expenseBreakdownTotal) * 100 : 0;
                return (
                  <div key={row.label} className={`space-y-0.5 text-[11px] ${row.amount === 0 ? 'opacity-50' : ''}`}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="opacity-85 truncate">{row.label}</span>
                      <span className="font-mono shrink-0">
                        {formatYen(row.amount)}
                        {expenseBreakdownTotal > 0 && row.amount > 0 && (
                          <span className="text-[10px] opacity-65 ml-1">({pct.toFixed(1)}%)</span>
                        )}
                      </span>
                    </div>
                    {expenseBreakdownTotal > 0 && (
                      <div className="h-[3px] w-full rounded-full bg-slate-500/15 overflow-hidden">
                        <div
                          className="h-full rounded-full transition-[width] duration-300"
                          style={{ width: `${Math.min(100, pct)}%`, backgroundColor: 'var(--expense-color)' }}
                        />
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {/* Outgoing list */}
          <div>
            <div className="font-bold text-[11px] mb-1.5 flex items-center justify-between" style={{ color: 'var(--expense-color)' }}>
              <span>
                主な支出先 ({outgoingQuery ? `${filteredOutgoing.length} / ${outgoing.length}` : outgoing.length}件)
              </span>
            </div>
            {outgoing.length > 10 && (
              <div className="relative flex items-center mb-1.5">
                <Search className="w-3 h-3 absolute left-2 opacity-60 pointer-events-none" />
                <input
                  id="detail-filter-outgoing"
                  type="text"
                  value={outgoingFilter}
                  onChange={(e) => {
                    setOutgoingFilter(e.target.value);
                    setOutgoingLimit(DEFAULT_LIST_LIMIT);
                  }}
                  placeholder="支出先を絞り込み..."
                  aria-label="主な支出先を絞り込み"
                  className="w-full pl-6 pr-6 py-1 rounded-lg border text-[11px] outline-none"
                  style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-color)', color: 'var(--text-primary)' }}
                />
                {outgoingFilter && (
                  <button
                    type="button"
                    onClick={() => setOutgoingFilter('')}
                    aria-label="支出先絞り込みクリア"
                    className="absolute right-1.5 opacity-60 hover:opacity-100 cursor-pointer"
                  >
                    <X className="w-3 h-3" />
                  </button>
                )}
              </div>
            )}
            {outgoing.length === 0 ? (
              <div className="text-[11px] opacity-60">支出エッジなし</div>
            ) : filteredOutgoing.length === 0 ? (
              <div className="text-[11px] opacity-60">一致する支出先がありません</div>
            ) : (
              <>
                <div className="space-y-1 max-h-56 overflow-y-auto pr-1">
                  {filteredOutgoing.slice(0, outgoingLimit).map((e) => {
                    const peer = getNodeById(e.target_id);
                    return (
                      <button
                        key={e.edge_id}
                        type="button"
                        onMouseEnter={() => onHoverPeer?.(e.target_id)}
                        onMouseLeave={() => onHoverPeer?.(null)}
                        onClick={() => onFocusNode(e.target_id)}
                        className="w-full text-left px-2 py-1.5 rounded-lg hover:bg-rose-500/10 flex items-center justify-between gap-2 cursor-pointer"
                        style={{ backgroundColor: 'var(--bg-subtle)' }}
                      >
                        <div className="min-w-0 flex-1">
                          <div className="truncate">{peer ? peer.label : e.target_id}</div>
                          {e.category && (
                            <div className="text-[10px] opacity-65 truncate">{e.category}</div>
                          )}
                        </div>
                        <span className="font-mono text-[11px] shrink-0">{formatYen(e.amount)}</span>
                      </button>
                    );
                  })}
                </div>
                {filteredOutgoing.length > outgoingLimit && (
                  <div className="mt-1.5 flex items-center gap-1.5 text-[10px]">
                    <button
                      id="detail-more-outgoing"
                      type="button"
                      onClick={() => setOutgoingLimit((n) => n + DEFAULT_LIST_LIMIT)}
                      className="flex-1 px-2 py-1 rounded-lg border hover:bg-rose-500/10 cursor-pointer"
                      style={{ borderColor: 'var(--border-color)' }}
                    >
                      さらに表示 (+{Math.min(DEFAULT_LIST_LIMIT, filteredOutgoing.length - outgoingLimit)}件 / 残 {filteredOutgoing.length - outgoingLimit}件)
                    </button>
                    <button
                      type="button"
                      onClick={() => setOutgoingLimit(filteredOutgoing.length)}
                      className="px-2 py-1 rounded-lg border hover:bg-rose-500/10 cursor-pointer shrink-0"
                      style={{ borderColor: 'var(--border-color)' }}
                    >
                      すべて ({filteredOutgoing.length}件)
                    </button>
                  </div>
                )}
              </>
            )}
          </div>

          {affiliations.length > 0 && (
            <div>
              <div className="font-bold text-[11px] mb-1.5 opacity-80">
                関係・所属 ({affiliationsQuery ? `${filteredAffiliations.length} / ${affiliations.length}` : affiliations.length}件)
              </div>
              {affiliations.length > 10 && (
                <div className="relative flex items-center mb-1.5">
                  <Search className="w-3 h-3 absolute left-2 opacity-60 pointer-events-none" />
                  <input
                    id="detail-filter-affiliations"
                    type="text"
                    value={affiliationsFilter}
                    onChange={(e) => {
                      setAffiliationsFilter(e.target.value);
                      setAffiliationsLimit(DEFAULT_LIST_LIMIT);
                    }}
                    placeholder="関係・所属を絞り込み..."
                    aria-label="関係・所属を絞り込み"
                    className="w-full pl-6 pr-6 py-1 rounded-lg border text-[11px] outline-none"
                    style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-color)', color: 'var(--text-primary)' }}
                  />
                  {affiliationsFilter && (
                    <button
                      type="button"
                      onClick={() => setAffiliationsFilter('')}
                      aria-label="関係・所属絞り込みクリア"
                      className="absolute right-1.5 opacity-60 hover:opacity-100 cursor-pointer"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  )}
                </div>
              )}
              {filteredAffiliations.length === 0 ? (
                <div className="text-[11px] opacity-60">一致する関係・所属がありません</div>
              ) : (
                <>
                  <div className="space-y-1 max-h-48 overflow-y-auto pr-1">
                    {filteredAffiliations.slice(0, affiliationsLimit).map((e) => {
                      const peerId = e.source_id === selectedNode.node_id ? e.target_id : e.source_id;
                      const peer = getNodeById(peerId);
                      return (
                        <button
                          key={e.edge_id}
                          type="button"
                          onMouseEnter={() => onHoverPeer?.(peerId)}
                          onMouseLeave={() => onHoverPeer?.(null)}
                          onClick={() => onFocusNode(peerId)}
                          className="w-full text-left px-2 py-1.5 rounded-lg hover:bg-slate-500/15 flex items-center justify-between gap-2 cursor-pointer"
                          style={{ backgroundColor: 'var(--bg-subtle)' }}
                        >
                          <span className="truncate">{peer ? peer.label : peerId}</span>
                          <span className="text-[10px] opacity-70 shrink-0">
                            {peer ? getNodeTypeLabel(peer.node_type, peer.org_category) : ''}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                  {filteredAffiliations.length > affiliationsLimit && (
                    <div className="mt-1.5 flex items-center gap-1.5 text-[10px]">
                      <button
                        type="button"
                        onClick={() => setAffiliationsLimit((n) => n + DEFAULT_LIST_LIMIT)}
                        className="flex-1 px-2 py-1 rounded-lg border hover:bg-slate-500/15 cursor-pointer"
                        style={{ borderColor: 'var(--border-color)' }}
                      >
                        さらに表示 (+{Math.min(DEFAULT_LIST_LIMIT, filteredAffiliations.length - affiliationsLimit)}件 / 残 {filteredAffiliations.length - affiliationsLimit}件)
                      </button>
                      <button
                        type="button"
                        onClick={() => setAffiliationsLimit(filteredAffiliations.length)}
                        className="px-2 py-1 rounded-lg border hover:bg-slate-500/15 cursor-pointer shrink-0"
                        style={{ borderColor: 'var(--border-color)' }}
                      >
                        すべて ({filteredAffiliations.length}件)
                      </button>
                    </div>
                  )}
                </>
              )}
            </div>
          )}
        </div>
      )}

      {selectedNode.node_type === 'individual' && (
        <div className="mt-3 pt-2 border-t text-[10px] opacity-65" style={{ borderColor: 'var(--border-color)' }}>
          ※ 個人情報保護のため個人の氏名・詳細住所は非公開（都道府県・職業のみ表示）。
        </div>
      )}

      {isLocalHost && (
        <div className="mt-3 pt-3 border-t space-y-2 text-xs" style={{ borderColor: 'var(--border-color)' }}>
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1 font-bold text-[11px] text-amber-400">
              <Flag className="w-3.5 h-3.5" />
              <span>目視レビュー記録 (Local DB)</span>
            </span>
            <span className="text-[10px] opacity-65">localhost専用</span>
          </div>

          <form
            className="space-y-1.5"
            onSubmit={async (e) => {
              e.preventDefault();
              if (!selectedNode || savingFeedback) return;
              setSavingFeedback(true);
              setFeedbackError(null);
              try {
                const created = await createOcrFeedback({
                  fiscal_year: selectedNode.fiscal_year || 'R7',
                  report_uid: selectedNode.report_uid ?? null,
                  node_id: selectedNode.node_id,
                  label: selectedNode.label,
                  node_type: selectedNode.node_type,
                  issue_type: issueType,
                  note: noteInput.trim(),
                  source_pdf_name: selectedNode.source_pdf_name || undefined,
                  source_pdf_url: selectedNode.source_pdf_url || undefined,
                });
                if (created) {
                  setFeedbackItems((prev) => [created, ...prev]);
                  setNoteInput('');
                }
              } catch (err) {
                setFeedbackError(err instanceof Error ? err.message : '保存に失敗しました');
              } finally {
                setSavingFeedback(false);
              }
            }}
          >
            <div className="flex items-center gap-1.5">
              <select
                aria-label="不整合種別"
                value={issueType}
                onChange={(e) => setIssueType(e.target.value as FeedbackIssueType)}
                className="px-2 py-1 rounded-lg border text-[11px] cursor-pointer"
                style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-color)', color: 'var(--text-primary)' }}
              >
                <option value="amount_error">金額・桁誤り</option>
                <option value="merge_error">名寄せ誤り</option>
                <option value="category_error">区分・政党誤り</option>
                <option value="other">その他</option>
              </select>
              <button
                type="submit"
                disabled={savingFeedback}
                className="px-2.5 py-1 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 border border-amber-500/40 text-amber-300 text-[11px] font-medium cursor-pointer disabled:opacity-50 shrink-0"
              >
                {savingFeedback ? '保存中...' : '記録'}
              </button>
            </div>
            <input
              type="text"
              aria-label="レビュー指摘メモ"
              value={noteInput}
              onChange={(e) => setNoteInput(e.target.value)}
              placeholder="指摘メモ（例: 総括表の桁落ち・名寄せ不一致）"
              className="w-full px-2.5 py-1 rounded-lg border text-[11px] outline-none"
              style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-color)', color: 'var(--text-primary)' }}
            />
          </form>

          {feedbackError && <div className="text-[10px] text-rose-400">{feedbackError}</div>}

          {feedbackItems.length > 0 && (
            <div className="space-y-1 max-h-32 overflow-y-auto pr-1">
              {feedbackItems.map((fb) => (
                <div
                  key={fb.feedback_id}
                  className="px-2 py-1.5 rounded-lg flex items-start justify-between gap-2 text-[11px]"
                  style={{ backgroundColor: 'var(--bg-subtle)' }}
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300">
                        {fb.issue_type}
                      </span>
                      <span className={`text-[10px] ${fb.status === 'resolved' ? 'text-emerald-400' : 'opacity-70'}`}>
                        {fb.status === 'resolved' ? '解決済' : '未対応'}
                      </span>
                    </div>
                    {fb.note && <div className="mt-0.5 break-words opacity-90">{fb.note}</div>}
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      title={fb.status === 'resolved' ? '未対応に戻す' : '解決済にする'}
                      aria-label="ステータス切替"
                      onClick={async () => {
                        const next = fb.status === 'resolved' ? 'open' : 'resolved';
                        const updated = await updateOcrFeedbackStatus(fb.feedback_id, next);
                        if (updated) {
                          setFeedbackItems((prev) =>
                            prev.map((x) => (x.feedback_id === fb.feedback_id ? updated : x))
                          );
                        }
                      }}
                      className="p-1 rounded hover:bg-slate-500/20 cursor-pointer"
                    >
                      <Check className={`w-3.5 h-3.5 ${fb.status === 'resolved' ? 'text-emerald-400' : 'opacity-60'}`} />
                    </button>
                    <button
                      type="button"
                      title="削除"
                      aria-label="レビュー記録を削除"
                      onClick={async () => {
                        await deleteOcrFeedback(fb.feedback_id);
                        setFeedbackItems((prev) => prev.filter((x) => x.feedback_id !== fb.feedback_id));
                      }}
                      className="p-1 rounded hover:bg-rose-500/20 text-rose-400 cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </aside>
  );
};
