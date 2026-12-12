export type NodeType =
  | 'party'
  | 'politician'
  | 'organization'
  | 'corp'
  | 'individual'
  | 'other_income'
  | 'other_expense';

export type EdgeType = 'income' | 'expense' | 'affiliation';

export type ThemeMode = 'dark' | 'light';

export interface MetaYear {
  fiscal_year: string;
  label: string;
  org_count: number;
  node_count: number;
  edge_count: number;
  total_income: number;
  total_expense: number;
}

export interface GraphNodeRow {
  fiscal_year: string;
  node_id: string;
  node_type: NodeType;
  label: string;
  party_name: string;
  color: string;
  x: number;
  y: number;
  size: number;
  total_in: number;
  total_out: number;
  total_volume: number;
  lod_tier: number;
  org_category: string;
  prefecture: string;
  occupation: string;
  diet_member_id: string;
  house: string;
  source_pdf_name: string;
  source_pdf_url: string;
  report_uid?: number;
}

export interface GraphEdgeRow {
  fiscal_year: string;
  edge_id: string;
  source_id: string;
  target_id: string;
  edge_type: EdgeType;
  amount: number;
  tx_count: number;
  lod_tier: number;
  category: string;
  source_pdf_name: string;
  source_pdf_url: string;
  report_uid?: number;
}

export interface GraphChunkResponse {
  fiscal_year: string;
  lod: number;
  nodes: GraphNodeRow[];
  edges: GraphEdgeRow[];
  has_more_nodes: boolean;
  has_more_edges: boolean;
  next_offset: number;
}

export interface NodeNeighborsResponse {
  node: GraphNodeRow | null;
  neighbors: GraphNodeRow[];
  edges: GraphEdgeRow[];
  other_income_amount?: number;
  other_expense_amount?: number;
}

export type ExpenseCategoryFilter = 'all' | 'donation' | 'political' | 'operating';

export interface FilterState {
  fiscalYear: string;
  party: string;
  minAmount: number;
  showIndividuals: boolean;
  showAffiliations: boolean;
  flowFilter: 'all' | 'income' | 'expense';
  expenseCategoryFilter: ExpenseCategoryFilter;
}
