import { lazy, Suspense, useMemo } from 'react'
import { Alert, Segmented } from 'antd'
import type { StockAnalysis } from '../../api/types'
import { ChangePill, DayRangeBar } from '../Formatters'
import { buildStockKlineOption } from './chartOptions'

const ReactECharts = lazy(() => import('../EChartView'))

const SIGNAL_DOT: Record<string, string> = {
  red: 'var(--up-color)',
  green: 'var(--down-color)',
  blue: '#3b82f6',
  orange: '#f59e0b',
  gray: '#94a3b8',
}

interface StockAnalysisViewProps {
  analysis: StockAnalysis
  isDark: boolean
  isIndex: boolean
  klineDays: number
  onKlineDaysChange: (days: number) => void
}

export default function StockAnalysisView({
  analysis,
  isDark,
  isIndex,
  klineDays,
  onKlineDaysChange,
}: StockAnalysisViewProps) {
  const klineOption = useMemo(() => buildStockKlineOption(analysis, isDark), [analysis, isDark])

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {/* 顶部行情快照头 + 日内高低点游标 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 12,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 12 }}>
          <span
            className={`num-mono ${Number(analysis.change_pct) >= 0 ? 'text-up' : 'text-down'}`}
            style={{ fontSize: 32, fontWeight: 700, lineHeight: 1 }}
          >
            {analysis.price?.toFixed(2)}
          </span>
          <span
            className={`num-mono ${Number(analysis.change_pct) >= 0 ? 'text-up' : 'text-down'}`}
            style={{ fontSize: 14, fontWeight: 600 }}
          >
            {Number(analysis.change) >= 0 ? '+' : ''}
            {analysis.change?.toFixed(2)}
          </span>
          <ChangePill value={analysis.change_pct} />
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
          <div>
            <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 2 }}>日内价格位置</div>
            <DayRangeBar
              low={analysis.low}
              high={analysis.high}
              current={analysis.price}
              prevClose={analysis.prev_close}
            />
          </div>
          <div style={{ textAlign: 'right' }}>
            <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>成交总额</div>
            <div className="num-mono" style={{ fontWeight: 600, fontSize: 13.5 }}>
              {analysis.amount ? `${(analysis.amount / 10000).toFixed(2)}亿` : '--'}
            </div>
          </div>
        </div>
      </div>

      {/* 终端级 8 宫格核心盘口参数 */}
      <div className="quote-spec-grid">
        <div className="quote-spec-item">
          <span className="quote-spec-label">今开 / 昨收</span>
          <span className="quote-spec-val num-mono">
            {analysis.open?.toFixed(2) || '--'} / {analysis.prev_close?.toFixed(2) || '--'}
          </span>
        </div>
        <div className="quote-spec-item">
          <span className="quote-spec-label">最高 / 最低</span>
          <span className="quote-spec-val num-mono">
            {analysis.high?.toFixed(2) || '--'} / {analysis.low?.toFixed(2) || '--'}
          </span>
        </div>
        <div className="quote-spec-item">
          <span className="quote-spec-label">换手 / 量比</span>
          <span className="quote-spec-val num-mono">
            {analysis.turnover?.toFixed(2) ?? '--'}% / {analysis.vol_ratio?.toFixed(2) ?? '--'}
          </span>
        </div>
        <div className="quote-spec-item">
          <span className="quote-spec-label">总市值</span>
          <span className="quote-spec-val num-mono">
            {analysis.market_cap ? `${analysis.market_cap.toFixed(1)}亿` : '--'}
          </span>
        </div>
        <div className="quote-spec-item">
          <span className="quote-spec-label">动态市盈率 (PE)</span>
          <span className="quote-spec-val num-mono">{analysis.pe ? `${analysis.pe.toFixed(2)}x` : '--'}</span>
        </div>
        <div className="quote-spec-item">
          <span className="quote-spec-label">市净率 (PB)</span>
          <span className="quote-spec-val num-mono">{analysis.pb ? `${analysis.pb.toFixed(2)}x` : '--'}</span>
        </div>
        <div className="quote-spec-item">
          <span className="quote-spec-label">今日主力估算</span>
          <span className={`quote-spec-val num-mono ${analysis.today_flow != null ? (Number(analysis.today_flow) >= 0 ? 'text-up' : 'text-down') : ''}`}>
            {analysis.today_flow != null ? `${Number(analysis.today_flow) >= 0 ? '+' : ''}${analysis.today_flow.toFixed(2)}亿` : '--'}
          </span>
        </div>
        <div className="quote-spec-item">
          <span className="quote-spec-label">5日主力估算</span>
          <span className={`quote-spec-val num-mono ${analysis.five_day_flow != null ? (Number(analysis.five_day_flow) >= 0 ? 'text-up' : 'text-down') : ''}`}>
            {analysis.five_day_flow != null ? `${Number(analysis.five_day_flow) >= 0 ? '+' : ''}${analysis.five_day_flow.toFixed(2)}亿` : '--'}
          </span>
        </div>
      </div>

      {/* 蜡烛 K 线 + 多周期切换 + 均线 + 成交量联动图 */}
      {klineOption ? (
        <div
          style={{
            border: '1px solid var(--border-subtle)',
            borderRadius: 10,
            padding: '10px 10px 6px',
            background: 'var(--bg-surface)',
          }}
        >
          <div
            style={{
              padding: '0 6px 6px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <span style={{ fontSize: 13, fontWeight: 600 }}>
              {analysis.kline_adjust === 'raw' ? '未复权日 K 线与量能结构（前复权暂缺）' : '前复权日 K 线与量能结构'}
            </span>
            <Segmented
              size="small"
              value={klineDays}
              onChange={(v) => onKlineDaysChange(Number(v))}
              options={[
                { label: '近30日', value: 30 },
                { label: '近60日', value: 60 },
                { label: '近120日', value: 120 },
              ]}
            />
          </div>
          <Suspense fallback={<div style={{ height: 320 }} />}>
            <ReactECharts option={klineOption} style={{ height: 320 }} notMerge />
          </Suspense>
        </div>
      ) : (
        <Alert
          type="warning"
          showIcon
          message="历史 K 线数据暂缺"
          description="未能获取该标的的历史日 K 线数据，均线图、趋势评分及仓位建议暂不可用。"
        />
      )}

      {/* 量化评分与仓位模型横条 */}
      {!isIndex && (
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          <div
            style={{
              padding: '14px 16px',
              borderRadius: 10,
              border: '1px solid var(--border-subtle)',
              background: 'var(--bg-elevated)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>多因子综合评分</span>
              <span className="num-mono" style={{ fontSize: 20, fontWeight: 700, color: 'var(--brand-primary)' }}>
                {analysis.score != null ? (
                  <>
                    {analysis.score}{' '}
                    <span style={{ fontSize: 12, fontWeight: 400, color: 'var(--text-muted)' }}>/ 100</span>
                  </>
                ) : '--'}
              </span>
            </div>
            <div
              style={{
                height: 7,
                borderRadius: 999,
                background: 'var(--border-subtle)',
                marginTop: 10,
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  width: `${analysis.score ?? 0}%`,
                  height: '100%',
                  borderRadius: 999,
                  background:
                    Number(analysis.score) >= 70 ? '#e11d48' : Number(analysis.score) >= 50 ? '#3b82f6' : '#64748b',
                }}
              />
            </div>
          </div>

          <div
            style={{
              padding: '14px 16px',
              borderRadius: 10,
              border: '1px solid var(--border-subtle)',
              background: 'var(--bg-elevated)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>模型建议仓位上限</span>
              <span className="num-mono" style={{ fontSize: 20, fontWeight: 700 }}>
                {analysis.position != null ? `${analysis.position}%` : '--'}
              </span>
            </div>
            <div
              style={{
                height: 7,
                borderRadius: 999,
                background: 'var(--border-subtle)',
                marginTop: 10,
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  width: `${analysis.position ?? 0}%`,
                  height: '100%',
                  borderRadius: 999,
                  background: '#10b981',
                }}
              />
            </div>
          </div>
        </div>
      )}

      {/* 投研操作建议卡片 */}
      <div
        style={{
          padding: '13px 16px',
          borderRadius: 10,
          background: 'var(--brand-soft)',
          borderLeft: '3px solid var(--brand-primary)',
          fontSize: 13.5,
          lineHeight: 1.6,
        }}
      >
        <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--brand-primary)', marginBottom: 4 }}>
          策略诊断结论
        </div>
        <div>{analysis.suggestion}</div>
      </div>

      {/* 多维信号矩阵 */}
      {!!analysis.signals?.length && (
        <div
          style={{
            border: '1px solid var(--border-subtle)',
            borderRadius: 10,
            padding: '12px 16px',
          }}
        >
          <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 10 }}>量价与估值信号拆解</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
            {analysis.signals.map((sig, idx) => (
              <div
                key={idx}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  fontSize: 13,
                }}
              >
                <span style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--text-secondary)' }}>
                  <span
                    style={{
                      width: 7,
                      height: 7,
                      borderRadius: '50%',
                      background: SIGNAL_DOT[sig.color] || '#94a3b8',
                    }}
                  />
                  {sig.label}
                </span>
                <span
                  className="num-mono"
                  style={{ fontWeight: 600, color: SIGNAL_DOT[sig.color] || 'var(--text-primary)' }}
                >
                  {sig.value}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
