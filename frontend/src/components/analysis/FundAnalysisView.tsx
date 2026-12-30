import { lazy, Suspense, useMemo } from 'react'
import { Alert, Table } from 'antd'
import type { FundAnalysis } from '../../api/types'
import { ChangePill } from '../Formatters'
import { buildFundNavOption } from './chartOptions'

const ReactECharts = lazy(() => import('../EChartView'))

interface FundAnalysisViewProps {
  analysis: FundAnalysis
  isDark: boolean
}

export default function FundAnalysisView({ analysis, isDark }: FundAnalysisViewProps) {
  const fundChartOption = useMemo(() => buildFundNavOption(analysis, isDark), [analysis, isDark])

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {analysis.data_status === 'unavailable' && (
        <Alert
          type="warning"
          showIcon
          message="基金净值与历史数据暂缺"
          description={analysis.suggestion || '暂无法获取该基金的行情与历史净值数据。'}
        />
      )}
      <div
        style={{
          display: 'flex',
          alignItems: 'baseline',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 12,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 12 }}>
          <span
            className={`num-mono ${analysis.fund?.est_change_pct != null ? (analysis.fund.est_change_pct >= 0 ? 'text-up' : 'text-down') : ''}`}
            style={{ fontSize: 30, fontWeight: 700, lineHeight: 1 }}
          >
            {analysis.fund?.nav != null
              ? Number(analysis.fund.nav).toFixed(4)
              : analysis.fund?.est_nav != null
                ? Number(analysis.fund.est_nav).toFixed(4)
                : '--'}
          </span>
          <ChangePill value={analysis.fund?.est_change_pct} />
        </div>
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
          净值日期：{analysis.fund?.nav_date || analysis.fund?.est_time || '--'}
        </span>
      </div>

      <div className="quote-spec-grid">
        <div className="quote-spec-item">
          <span className="quote-spec-label">最新确认净值</span>
          <span className="quote-spec-val num-mono">
            {analysis.fund?.nav != null ? Number(analysis.fund.nav).toFixed(4) : '--'}
          </span>
        </div>
        <div className="quote-spec-item">
          <span className="quote-spec-label">净值日期</span>
          <span className="quote-spec-val num-mono">{analysis.fund?.nav_date || '--'}</span>
        </div>
        <div className="quote-spec-item">
          <span className="quote-spec-label">5 日均价</span>
          <span className="quote-spec-val num-mono">
            {analysis.avg_nav_5d != null ? Number(analysis.avg_nav_5d).toFixed(4) : '--'}
          </span>
        </div>
        <div className="quote-spec-item">
          <span className="quote-spec-label">综合评级分</span>
          <span className="quote-spec-val num-mono" style={{ color: 'var(--brand-primary)' }}>
            {analysis.score != null ? `${analysis.score} / 10` : '--'}
          </span>
        </div>
      </div>

      {analysis.data_status !== 'unavailable' && (
        <div
          style={{
            padding: '13px 16px',
            borderRadius: 10,
            background: 'var(--brand-soft)',
            borderLeft: '3px solid var(--brand-primary)',
            fontSize: 13.5,
          }}
        >
          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--brand-primary)', marginBottom: 4 }}>
            定投与波段建议
          </div>
          <div>{analysis.suggestion}</div>
        </div>
      )}

      {fundChartOption && (
        <div
          style={{
            border: '1px solid var(--border-subtle)',
            borderRadius: 10,
            padding: '12px 10px 6px',
            background: 'var(--bg-surface)',
          }}
        >
          <div style={{ padding: '0 8px 4px', fontSize: 13, fontWeight: 600 }}>
            单位净值走势与 5 日均线（近 20 期）
          </div>
          <Suspense fallback={<div style={{ height: 230 }} />}>
            <ReactECharts option={fundChartOption} style={{ height: 230 }} notMerge />
          </Suspense>
        </div>
      )}

      {!!analysis.history?.length && (
        <div className="fin-table surface-card-flush">
          <div className="section-header" style={{ padding: '10px 14px' }}>
            <span style={{ fontSize: 13, fontWeight: 600 }}>近期历史净值明细</span>
          </div>
          <Table
            dataSource={analysis.history.slice(0, 10)}
            rowKey="date"
            size="small"
            pagination={false}
            columns={[
              { title: '净值日期', dataIndex: 'date', render: (v) => <span className="num-mono">{v}</span> },
              {
                title: '单位净值',
                dataIndex: 'nav',
                align: 'right',
                render: (v) => <span className="num-mono">{Number(v).toFixed(4)}</span>,
              },
              {
                title: '累计净值',
                dataIndex: 'acc_nav',
                align: 'right',
                render: (v) => <span className="num-mono">{v != null ? Number(v).toFixed(4) : '--'}</span>,
              },
              {
                title: '日涨跌幅',
                dataIndex: 'change_pct',
                align: 'right',
                render: (v) => <ChangePill value={v != null ? Number(v) : null} />,
              },
            ]}
          />
        </div>
      )}
    </div>
  )
}
