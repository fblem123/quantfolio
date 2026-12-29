export type AssetType = 'stock' | 'fund'
export type TransactionAction = 'buy' | 'sell' | 'dividend'
export type Amount = number | null

export interface AssetInput {
  type: AssetType
  code: string
  name?: string | null
}

export interface Quote {
  code?: string
  name?: string
  price?: Amount
  prev_close?: Amount
  high?: Amount
  low?: Amount
  open?: Amount
  change?: Amount
  change_pct?: Amount
  amount?: Amount
  turnover?: Amount
  market_cap?: Amount
  vol_ratio?: Amount
  pe?: Amount
  pb?: Amount
  nav?: Amount
  nav_date?: string
  est_nav?: Amount
  est_time?: string
  est_change_pct?: Amount
}

export interface AssetSearchResult {
  code: string
  name: string
}

export interface MarketIndex extends Quote {
  code: string
  name: string
}

export interface HoldingInput extends AssetInput {
  holding_amount?: Amount
  yield_rate?: Amount
  shares?: Amount
  cost_price?: Amount
  buy_date?: string | null
}

export interface HoldingRecord extends HoldingInput {
  id: number
}

export interface Holding extends HoldingRecord {
  realized_profit?: number | null
  market: Quote
  valuation_status?: 'available' | 'missing' | 'unsupported_type'
  current_value?: Amount
  weight_pct?: Amount
  cost_amount?: Amount
  profit_rate?: Amount
  quote_status?: "available" | "missing" | "stale"
  quote_source?: string | null
  stock_day_date?: string | null
  quote_time?: string | null
  fund_nav_date?: string | null
  fund_previous_nav_date?: string | null
  day_profit?: Amount
  total_profit?: Amount
}

export interface FundPeriodInput {
  nav_date: string
  previous_nav_date: string
  confirmed: true
  basis: 'opening_amount' | 'closing_amount' | 'shares'
  amount?: number
  opening_shares?: number
  closing_shares?: number
  flows: {
    action: 'subscription' | 'redemption'
    effective_date: string
    shares: number
    amount: number
    fee: number
  }[]
}

export interface Portfolio {
  holdings: Holding[]
  summary: Partial<Record<
    'total_assets' | 'total_cost' | 'total_profit' | 'total_profit_rate' | 'today_profit' |
    'fund_today' | 'stock_today' | 'fund_total' | 'stock_total' | 'fund_assets' | 'stock_assets',
    Amount
  >> & {
    unvalued_count?: number
    unvalued_today_count?: number
    fund_daily_by_date?: { nav_date: string; profit: Amount; missing_count: number; incomplete: boolean }[]
    fund_daily_missing_count?: number
    unvalued_profit_count?: number
    valuation_status?: 'complete' | 'partial' | 'missing'
  }
}

export interface TransactionInput extends AssetInput {
  action: TransactionAction
  amount?: Amount
  price?: Amount
  shares?: Amount
  fee?: Amount
  date: string
  notes?: string | null
  sync_portfolio?: boolean
}

export interface TransactionReversal {
  id: number
  transaction_id: number
  reason: string
  request_id: string
  created_at: string
}

export interface TransactionReversalAudit extends TransactionReversal {
  actor: string
  realized_profit: string
  audit: {
    replayed: { transaction_id: number; realized_profit: string }[]
    invalidated_yield_evidence: unknown[]
  }
}

export interface Transaction extends TransactionInput {
  id: number
  created_at: string
  can_reverse?: boolean
  reversal?: TransactionReversal
}

export interface TransactionFilters {
  type?: AssetType
  action?: TransactionAction
  keyword?: string
  start_date?: string
  end_date?: string
}

export interface ScreenFilters {
  pe_max?: Amount
  pb_max?: Amount
  roe_min?: Amount
  change_min?: Amount
  change_max?: Amount
  turnover_min?: Amount
  turnover_max?: Amount
  vol_ratio_min?: Amount
}

export interface ScreenSettings extends ScreenFilters {
  cap_min?: Amount
  cap_max?: Amount
}

export interface RankingAlgorithm {
  id: string
  label: string
  description: string
}

export interface StrategyAlgorithms {
  default: string
  algorithms: RankingAlgorithm[]
}

export interface ScreenQuery extends ScreenFilters {
  algorithm?: string
  market_cap_min?: number
  market_cap_max?: number
}

export interface StrategyPreset {
  id: number
  name: string
  settings: ScreenSettings
}

export interface ScreenStock extends MarketIndex {
  roe?: Amount
  net_inflow?: Amount
  quality_score?: Amount
}

export interface ScreenResult {
  algorithm: string
  source: string
  universe_size?: number
  stocks: ScreenStock[]
  total: number
}

export interface DailyRecommendations {
  algorithm: string
  source: string
  universe_size?: number
  date: string
  recommendations: ScreenStock[]
}

export interface WatchRecord extends AssetInput {
  id: number
  added_at: string
}

export interface WatchItem extends WatchRecord {
  market: Quote
}

export interface KlineBar {
  date: string
  open: number
  close: number
  low: number
  high: number
  volume: number
}

export interface StockAnalysis extends Quote {
  kline?: KlineBar[]
  ma5?: Amount[]
  ma10?: Amount[]
  ma20?: Amount[]
  today_flow?: Amount
  five_day_flow?: Amount
  flow_estimated?: boolean
  data_status?: 'complete' | 'partial' | 'unavailable'
  missing_data?: string[]
  kline_adjust?: 'qfq' | 'raw' | null
  score?: number | null
  position?: number | null
  suggestion?: string
  signals?: { label: string; value: string; color: string }[]
}

export interface FundHistory {
  date: string
  nav: number
  acc_nav: Amount
  change_pct: Amount
}

export interface FundAnalysis {
  code?: string
  name?: string
  fund?: Quote
  history?: FundHistory[]
  avg_nav_5d?: Amount
  data_status?: 'complete' | 'partial' | 'unavailable'
  missing_data?: string[]
  score?: number | null
  suggestion?: string
}

export interface KnowledgeDocumentInput {
  title: string
  filename: string
  content: string
}

export interface KnowledgeDocumentSummary {
  id: string
  title: string
  filename: string
  digest: string
  created_at: string
  updated_at: string
}

export interface KnowledgeDocument extends KnowledgeDocumentSummary {
  content: string
}

export interface KnowledgeCitation {
  id: number
  document_id: string
  title: string
  filename: string
  heading: string
  start_line: number
  end_line: number
  excerpt: string
  quote?: string
}

export type VisionProvider = 'gemini' | 'openai_compatible'

export interface VisionModelConfig {
  provider: VisionProvider
  api_key: string
  model?: string
  base_url?: string
}

export type ReconcileMode = 'patch' | 'full_snapshot'
export type HoldingDiffAction = 'create' | 'update' | 'delete' | 'noop'

export interface HoldingDiffItem {
  item_id: string
  action: HoldingDiffAction
  holding_id?: number | null
  type: AssetType
  code: string
  name?: string | null
  holding_amount?: number | null
  yield_rate?: number | null
  shares?: number | null
  cost_price?: number | null
  buy_date?: string | null
  before?: Record<string, unknown> | null
  changes: string[]
  reason: string
  confidence: number
  selected: boolean
}

export interface ReconcilePreviewRequest {
  instruction: string
  images: string[]
  reconcile_mode: ReconcileMode
  vision?: VisionModelConfig | null
}

export interface ReconcilePreviewResponse {
  parser_used: string
  reconcile_mode: ReconcileMode
  summary: Record<string, number>
  items: HoldingDiffItem[]
  warnings: string[]
  unmatched: string[]
}

export interface ReconcileApplyOperation {
  action: 'create' | 'update' | 'delete'
  holding_id?: number | null
  type: AssetType
  code: string
  name?: string | null
  holding_amount?: number | null
  yield_rate?: number | null
  shares?: number | null
  cost_price?: number | null
  buy_date?: string | null
}

export interface ReconcileApplyResponse {
  created: number
  updated: number
  deleted: number
  total_holdings: number
}

export interface CheckupItem {
  key: string
  title: string
  status: 'pass' | 'warn' | 'fail'
  detail: string
  latency_ms?: number | null
}

export interface CheckupSuggestion {
  severity: 'high' | 'medium' | 'low'
  category: 'bug' | 'data' | 'optimization' | 'risk'
  title: string
  detail: string
  action_hint: string
}

export interface DailyCheckupResponse {
  checked_at: string
  overall_status: 'healthy' | 'warning' | 'error'
  score: number
  summary: {
    total_holdings: number
    stocks: number
    funds: number
    valued_count: number
    unvalued_count: number
    stale_funds: number
    ledger_issues: number
    market_indices_ok: number
    market_indices_total: number
    total_assets?: number | null
    total_profit?: number | null
    quote_refresh_ms: number
  }
  checks: CheckupItem[]
  suggestions: CheckupSuggestion[]
}

export interface RagModelConfig {
  provider: VisionProvider
  api_key: string
  chat_model?: string
  embedding_model?: string
  base_url?: string
  embedding_base_url?: string
  enable_embeddings?: boolean
}

export interface RagDocumentItem {
  id: string
  title: string
  filename: string
  digest: string
  char_count: number
  chunk_count: number
  preview?: string
  created_at?: string | null
  updated_at?: string | null
}

export interface RagDocumentsResponse {
  stats: {
    total_documents: number
    total_chunks: number
    total_chars: number
  }
  documents: RagDocumentItem[]
}

export interface RagChunkItem {
  id: number
  ordinal: number
  heading: string
  start_line: number
  end_line: number
  content: string
  char_count: number
  term_count: number
}

export interface RagSearchHit {
  id: number
  chunk_id: number
  document_id: string
  title: string
  filename: string
  heading: string
  ordinal: number
  start_line: number
  end_line: number
  excerpt: string
  lexical_score: number
  semantic_score?: number | null
  combined_score: number
  matched_terms: string[]
}

export interface RagSearchResponse {
  strategy: string
  total_chunks: number
  latency_ms: number
  hits: RagSearchHit[]
  warnings: string[]
}

export interface RagAskResponse {
  answer: string
  citations: KnowledgeCitation[]
  hits: RagSearchHit[]
  mode: 'llm' | 'extractive'
  strategy: string
  portfolio_attached: boolean
  latency_ms: number
  warnings: string[]
}
