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
  is_fund_management_org?: number;
  is_diet_member_related_org?: number;
  law_clause?: string;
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

export interface WorldBounds {
  min_x: number;
  max_x: number;
  min_y: number;
  max_y: number;
}

export interface SpatialTileSpec {
  key: string;
  tx: number;
  ty: number;
  min_x: number;
  max_x: number;
  min_y: number;
  max_y: number;
  files: string[];
  node_count: number;
  edge_count: number;
}

export interface TileLevelSpec {
  z: number;
  lod: number;
  cols: number;
  rows: number;
  max_ratio: number;
  tiles: SpatialTileSpec[];
}

export interface TileIndexManifest {
  fiscal_year: string;
  bounds: WorldBounds;
  levels: TileLevelSpec[];
}

export interface ViewportState {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
  ratio: number;
}

export interface OrgCategoryBreakdown {
  dues_amount: number;
  donation_individual: number;
  donation_corp: number;
  donation_political_org: number;
  donation_anonymous: number;
  business_income_total: number;
  loan_income_total: number;
  grant_income_total: number;
  other_income_total: number;
  ordinary_expense_total: number;
  political_expense_total: number;
}

export interface NodeNeighborsResponse {
  node: GraphNodeRow | null;
  neighbors: GraphNodeRow[];
  edges: GraphEdgeRow[];
  other_income_amount?: number;
  other_expense_amount?: number;
  breakdown?: OrgCategoryBreakdown | null;
}

export type FeedbackIssueType = 'amount_error' | 'merge_error' | 'category_error' | 'other';
export type FeedbackStatus = 'open' | 'resolved';

export interface OcrFeedbackItem {
  feedback_id: number;
  fiscal_year: string;
  report_uid: number | null;
  node_id: string;
  label: string;
  node_type: string;
  issue_type: FeedbackIssueType;
  note: string | null;
  source_pdf_name: string | null;
  source_pdf_url: string | null;
  status: FeedbackStatus;
  created_at: string;
  updated_at: string;
}

export type ExpenseCategoryFilter = 'all' | 'donation' | 'political' | 'operating';

export interface FilterState {
  fiscalYear: string;
  party: string;
  minAmount: number;
  showIndividuals: boolean;
  showEdges: boolean;
  flowFilter: 'all' | 'income' | 'expense';
  expenseCategoryFilter: ExpenseCategoryFilter;
}
