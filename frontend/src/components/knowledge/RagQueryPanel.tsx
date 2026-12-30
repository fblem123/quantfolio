import { Alert, Button, Empty, Input, Progress, Segmented, Select, Space, Switch, Tag } from 'antd'
import { FileTextOutlined, SearchOutlined, SendOutlined } from '@ant-design/icons'
import type { RagAskResponse, RagDocumentItem, RagSearchResponse } from '../../api/types'
import { QUICK_QUESTIONS } from './constants'

interface RagQueryPanelProps {
  documents: RagDocumentItem[]
  panelMode: 'ask' | 'search'
  onPanelModeChange: (mode: 'ask' | 'search') => void
  scopeDocId: string
  onScopeDocIdChange: (id: string) => void
  topK: number
  onTopKChange: (value: number) => void
  includePortfolio: boolean
  onIncludePortfolioChange: (checked: boolean) => void
  question: string
  onQuestionChange: (value: string) => void
  querying: boolean
  queryError: string
  askResult: RagAskResponse | null
  searchResult: RagSearchResponse | null
  onExecuteQuery: (overrideQuestion?: string) => void
}

export default function RagQueryPanel({
  documents,
  panelMode,
  onPanelModeChange,
  scopeDocId,
  onScopeDocIdChange,
  topK,
  onTopKChange,
  includePortfolio,
  onIncludePortfolioChange,
  question,
  onQuestionChange,
  querying,
  queryError,
  askResult,
  searchResult,
  onExecuteQuery,
}: RagQueryPanelProps) {
  return (
    <div className="surface-card" style={{ padding: '16px 18px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, gap: 8, flexWrap: 'wrap' }}>
        <Segmented
          value={panelMode}
          onChange={(v) => onPanelModeChange(v as 'ask' | 'search')}
          options={[
            { label: 'RAG 溯源问答', value: 'ask' },
            { label: '混合检索调试', value: 'search' },
          ]}
        />
        <Space size={8} wrap>
          <Select
            size="small"
            style={{ width: 165 }}
            value={scopeDocId}
            onChange={onScopeDocIdChange}
            options={[
              { value: 'all', label: `全部文档 (${documents.length})` },
              ...documents.map((d) => ({ value: d.id, label: d.title })),
            ]}
          />
          <Select
            size="small"
            style={{ width: 88 }}
            value={topK}
            onChange={onTopKChange}
            options={[
              { value: 3, label: 'Top 3' },
              { value: 5, label: 'Top 5' },
              { value: 8, label: 'Top 8' },
              { value: 12, label: 'Top 12' },
            ]}
          />
        </Space>
      </div>

      {panelMode === 'ask' && (
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            padding: '8px 12px',
            borderRadius: 8,
            background: 'var(--bg-elevated)',
            border: '1px solid var(--border-subtle)',
            marginBottom: 10,
            gap: 8,
            flexWrap: 'wrap',
          }}
        >
          <Space size={8}>
            <Switch size="small" checked={includePortfolio} onChange={onIncludePortfolioChange} />
            <span style={{ fontSize: 12.5, fontWeight: 500 }}>结合当前实时持仓联动分析</span>
          </Space>
          <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
            开启后可对照知识库纪律核查现仓位
          </span>
        </div>
      )}

      <Space.Compact style={{ width: '100%', marginBottom: 10 }}>
        <Input
          value={question}
          onChange={(e) => onQuestionChange(e.target.value)}
          onPressEnter={() => onExecuteQuery()}
          placeholder={
            panelMode === 'ask'
              ? '基于知识库提问（如：对照投资纪律，我的持仓有没有超仓风险？）'
              : '输入关键词或自然语言，查看 BM25 + 语义召回得分与命中片段'
          }
        />
        <Button
          type="primary"
          icon={panelMode === 'ask' ? <SendOutlined /> : <SearchOutlined />}
          loading={querying}
          onClick={() => onExecuteQuery()}
        >
          {panelMode === 'ask' ? '提问' : '检索'}
        </Button>
      </Space.Compact>

      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 14 }}>
        {QUICK_QUESTIONS.map((q) => (
          <Button
            key={q}
            size="small"
            type="dashed"
            style={{ fontSize: 12, maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis' }}
            onClick={() => onExecuteQuery(q)}
          >
            {q}
          </Button>
        ))}
      </div>

      {queryError && <Alert type="error" showIcon message={queryError} style={{ marginBottom: 12 }} />}

      {/* Tab 1: RAG 问答结果 */}
      {panelMode === 'ask' && askResult && (
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
            <Tag color={askResult.mode === 'llm' ? 'green' : 'blue'}>
              {askResult.mode === 'llm' ? 'AI 深度合成' : '零 Key 证据摘录'}
            </Tag>
            <Tag>{askResult.strategy === 'hybrid_bm25_vector' ? 'BM25 + 向量 RRF' : 'BM25 关键词检索'}</Tag>
            {askResult.portfolio_attached && <Tag color="orange">已联动实时持仓</Tag>}
            <span className="num-mono" style={{ fontSize: 12, color: 'var(--text-muted)' }}>
              {askResult.latency_ms} ms
            </span>
          </div>

          {askResult.warnings.length > 0 && (
            <Alert type="warning" showIcon message={askResult.warnings.join(' ')} />
          )}

          <div
            style={{
              padding: '14px 16px',
              borderRadius: 10,
              background: 'var(--bg-elevated)',
              border: '1px solid var(--border-subtle)',
              whiteSpace: 'pre-wrap',
              lineHeight: 1.7,
              fontSize: 13.5,
            }}
          >
            {askResult.answer}
          </div>

          {askResult.citations.length > 0 && (
            <div>
              <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--text-secondary)', marginBottom: 8 }}>
                引用原文出处（{askResult.citations.length} 条）
              </div>
              <Space direction="vertical" size={8} style={{ width: '100%' }}>
                {askResult.citations.map((c) => (
                  <div
                    key={`${c.id}-${c.document_id}-${c.start_line}`}
                    style={{
                      padding: '10px 12px',
                      borderRadius: 8,
                      border: '1px solid var(--border-subtle)',
                      background: 'var(--bg-surface)',
                    }}
                  >
                    <Space size={6} wrap style={{ marginBottom: 4 }}>
                      <Tag color="blue" style={{ margin: 0 }}>[{c.id}]</Tag>
                      <FileTextOutlined style={{ color: 'var(--text-muted)' }} />
                      <span style={{ fontWeight: 600, fontSize: 12.5 }}>{c.title}</span>
                      {c.heading && <Tag style={{ margin: 0, fontSize: 11 }}>{c.heading}</Tag>}
                      <span className="num-mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                        L{c.start_line}–L{c.end_line}
                      </span>
                    </Space>
                    <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', whiteSpace: 'pre-wrap', lineHeight: 1.55 }}>
                      {c.excerpt}
                    </div>
                  </div>
                ))}
              </Space>
            </div>
          )}
        </Space>
      )}

      {/* Tab 2: 混合检索调试结果 */}
      {panelMode === 'search' && searchResult && (
        <Space direction="vertical" size={10} style={{ width: '100%' }}>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <Tag color="blue">
              策略：{searchResult.strategy === 'hybrid_bm25_vector' ? 'BM25 + 向量 RRF' : 'BM25 + 金融词典'}
            </Tag>
            <span className="num-mono" style={{ fontSize: 12, color: 'var(--text-muted)' }}>
              扫描 {searchResult.total_chunks} 分块 · 命中 {searchResult.hits.length} 条 · {searchResult.latency_ms} ms
            </span>
          </div>
          {searchResult.warnings.length > 0 && (
            <Alert type="warning" showIcon message={searchResult.warnings.join(' ')} />
          )}
          {searchResult.hits.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="未命中匹配分块，可尝试更换关键词或开启向量语义检索" />
          ) : (
            searchResult.hits.map((hit) => (
              <div
                key={hit.chunk_id}
                style={{
                  padding: '12px 14px',
                  borderRadius: 10,
                  border: '1px solid var(--border-subtle)',
                  background: 'var(--bg-elevated)',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <Space size={6} wrap>
                    <Tag color="blue" style={{ margin: 0 }}>#{hit.id}</Tag>
                    <span style={{ fontWeight: 600, fontSize: 13 }}>{hit.title}</span>
                    {hit.heading && <Tag style={{ margin: 0, fontSize: 11 }}>{hit.heading}</Tag>}
                    <span className="num-mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                      L{hit.start_line}–L{hit.end_line}
                    </span>
                  </Space>
                  <Space size={10}>
                    <span className="num-mono" style={{ fontSize: 11.5, color: 'var(--text-secondary)' }}>
                      BM25 {(hit.lexical_score * 100).toFixed(0)}%
                    </span>
                    {hit.semantic_score != null && (
                      <span className="num-mono" style={{ fontSize: 11.5, color: '#059669' }}>
                        语义 {(hit.semantic_score * 100).toFixed(0)}%
                      </span>
                    )}
                  </Space>
                </div>
                <Progress
                  percent={Math.round(hit.combined_score * 100)}
                  size="small"
                  showInfo={false}
                  strokeColor="var(--brand-primary)"
                  style={{ margin: '6px 0' }}
                />
                {hit.matched_terms.length > 0 && (
                  <div style={{ marginBottom: 6 }}>
                    {hit.matched_terms.map((t) => (
                      <Tag key={t} style={{ fontSize: 11, marginBottom: 4 }}>{t}</Tag>
                    ))}
                  </div>
                )}
                <div style={{ fontSize: 12.5, color: 'var(--text-primary)', whiteSpace: 'pre-wrap', lineHeight: 1.55 }}>
                  {hit.excerpt}
                </div>
              </div>
            ))
          )}
        </Space>
      )}
    </div>
  )
}
