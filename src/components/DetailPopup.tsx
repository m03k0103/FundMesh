import React from 'react';
import { X, ArrowDownLeft, ArrowUpRight, Crosshair, FileText, ExternalLink } from 'lucide-react';
import type { GraphEdgeRow, GraphNodeRow } from '../types/graph';
import { formatPrefectureDisplay, formatYen, getEdgeTypeLabel, getNodeTypeLabel, getPartyFormalName } from '../lib/format';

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
  isLoadingNeighbors: boolean;
  onClose: () => void;
  onFocusNode: (nodeId: string) => void;
}

export const DetailPopup: React.FC<DetailPopupProps> = ({
  selectedNode,
  selectedEdge,
  getNodeById,
  neighborEdges,
  otherIncomeAmount = 0,
  otherExpenseAmount = 0,
  isLoadingNeighbors,
  onClose,
  onFocusNode,
}) => {
  if (!selectedNode && !selectedEdge) return null;

  if (selectedEdge && !selectedNode) {
    const src = getNodeById(selectedEdge.source_id);
    const tgt = getNodeById(selectedEdge.target_id);
    return (
      <aside className="fixed top-[164px] right-4 z-40 w-80 sm:w-96 glass-panel rounded-2xl p-4 shadow-2xl max-h-[calc(100vh-184px)] overflow-y-auto">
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

  const incoming = neighborEdges
    .filter((e) => e.target_id === selectedNode.node_id && e.edge_type !== 'affiliation')
    .sort((a, b) => b.amount - a.amount);
  const outgoing = neighborEdges
    .filter((e) => e.source_id === selectedNode.node_id && e.edge_type !== 'affiliation')
    .sort((a, b) => b.amount - a.amount);
  const affiliations = neighborEdges.filter((e) => e.edge_type === 'affiliation');

  return (
    <aside className="fixed top-[164px] right-4 z-40 w-80 sm:w-[400px] glass-panel rounded-2xl p-4 shadow-2xl max-h-[calc(100vh-184px)] overflow-y-auto">
      <div className="flex items-start justify-between gap-2 mb-3">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span
              className="inline-block w-2.5 h-2.5 rounded-full shrink-0"
              style={{ backgroundColor: selectedNode.color }}
            />
            <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-slate-500/15">
              {getNodeTypeLabel(selectedNode.node_type)}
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
        </div>
        <div className="flex items-center gap-1 shrink-0">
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
          <div className="text-[11px] flex items-center gap-1" style={{ color: 'var(--income-color)' }}>
            <ArrowDownLeft className="w-3.5 h-3.5" />
            <span>収入（IN）</span>
          </div>
          <div className="text-sm font-bold font-mono mt-0.5">{formatYen(selectedNode.total_in)}</div>
        </div>
        <div className="p-2.5 rounded-xl" style={{ backgroundColor: 'var(--bg-subtle)' }}>
          <div className="text-[11px] flex items-center gap-1" style={{ color: 'var(--expense-color)' }}>
            <ArrowUpRight className="w-3.5 h-3.5" />
            <span>支出（OUT）</span>
          </div>
          <div className="text-sm font-bold font-mono mt-0.5">{formatYen(selectedNode.total_out)}</div>
        </div>
      </div>

      {isLoadingNeighbors ? (
        <div className="text-xs opacity-70 py-3 text-center">近傍の資金フローを取得中...</div>
      ) : (
        <div className="space-y-3 text-xs">
          {/* Incoming list */}
          <div>
            <div className="font-bold text-[11px] mb-1.5 flex items-center justify-between" style={{ color: 'var(--income-color)' }}>
              <span>主な収入元 ({incoming.length}件)</span>
            </div>
            {incoming.length === 0 ? (
              <div className="text-[11px] opacity-60">収入エッジなし</div>
            ) : (
              <div className="space-y-1 max-h-44 overflow-y-auto pr-1">
                {incoming.slice(0, 25).map((e) => {
                  const peer = getNodeById(e.source_id);
                  return (
                    <button
                      key={e.edge_id}
                      type="button"
                      onClick={() => onFocusNode(e.source_id)}
                      className="w-full text-left px-2 py-1.5 rounded-lg hover:bg-blue-500/10 flex items-center justify-between gap-2 cursor-pointer"
                      style={{ backgroundColor: 'var(--bg-subtle)' }}
                    >
                      <span className="truncate">{peer ? peer.label : e.source_id}</span>
                      <span className="font-mono text-[11px] shrink-0">{formatYen(e.amount)}</span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Outgoing list */}
          <div>
            <div className="font-bold text-[11px] mb-1.5 flex items-center justify-between" style={{ color: 'var(--expense-color)' }}>
              <span>主な支出先 ({outgoing.length}件)</span>
            </div>
            {outgoing.length === 0 ? (
              <div className="text-[11px] opacity-60">支出エッジなし</div>
            ) : (
              <div className="space-y-1 max-h-44 overflow-y-auto pr-1">
                {outgoing.slice(0, 25).map((e) => {
                  const peer = getNodeById(e.target_id);
                  return (
                    <button
                      key={e.edge_id}
                      type="button"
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
            )}
          </div>

          {(otherIncomeAmount > 0 || otherExpenseAmount > 0) && (
            <div
              className="p-2.5 rounded-xl text-xs space-y-1.5"
              style={{ backgroundColor: 'var(--bg-subtle)' }}
            >
              <div className="font-bold text-[11px] opacity-85">その他収支（総括表との差額）</div>
              {otherIncomeAmount > 0 && (
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px]" style={{ color: 'var(--income-color)' }}>
                    その他の収入
                  </span>
                  <span className="font-mono text-[11px] font-semibold">{formatYen(otherIncomeAmount)}</span>
                </div>
              )}
              {otherExpenseAmount > 0 && (
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px]" style={{ color: 'var(--expense-color)' }}>
                    その他の支出
                  </span>
                  <span className="font-mono text-[11px] font-semibold">{formatYen(otherExpenseAmount)}</span>
                </div>
              )}
              <div className="text-[10px] opacity-65 leading-snug">
                ※ 5万円以下の少額寄附・会費・明細記載基準未満の支出など、個別明細と総括表の差額
              </div>
            </div>
          )}

          {affiliations.length > 0 && (
            <div>
              <div className="font-bold text-[11px] mb-1.5 opacity-80">
                関係・所属 ({affiliations.length}件)
              </div>
              <div className="space-y-1 max-h-36 overflow-y-auto pr-1">
                {affiliations.slice(0, 25).map((e) => {
                  const peerId = e.source_id === selectedNode.node_id ? e.target_id : e.source_id;
                  const peer = getNodeById(peerId);
                  return (
                    <button
                      key={e.edge_id}
                      type="button"
                      onClick={() => onFocusNode(peerId)}
                      className="w-full text-left px-2 py-1.5 rounded-lg hover:bg-slate-500/15 flex items-center justify-between gap-2 cursor-pointer"
                      style={{ backgroundColor: 'var(--bg-subtle)' }}
                    >
                      <span className="truncate">{peer ? peer.label : peerId}</span>
                      <span className="text-[10px] opacity-70 shrink-0">
                        {peer ? getNodeTypeLabel(peer.node_type) : ''}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}

      {selectedNode.node_type === 'individual' && (
        <div className="mt-3 pt-2 border-t text-[10px] opacity-65" style={{ borderColor: 'var(--border-color)' }}>
          ※ 個人情報保護のため個人の氏名・詳細住所は非公開（都道府県・職業のみ表示）。
        </div>
      )}
    </aside>
  );
};
