import type { EChartsOption } from 'echarts'
import type { FundAnalysis, StockAnalysis } from '../../api/types'

/** 真实蜡烛 K 线 + MA5/MA10/MA20 + 底部成交量柱状联动图配置 */
export function buildStockKlineOption(analysis: StockAnalysis, isDark: boolean): EChartsOption | null {
  if (!analysis.kline?.length) return null
  const bars = analysis.kline
  const dates = bars.map((b) => b.date.slice(5))
  const ohlc = bars.map((b) => [b.open, b.close, b.low, b.high])
  const ma5 = analysis.ma5 || []
  const ma10 = analysis.ma10 || []
  const ma20 = analysis.ma20 || []

  const axisColor = isDark ? '#334155' : '#e2e8f0'
  const labelColor = isDark ? '#94a3b8' : '#64748b'
  const upColor = isDark ? '#fb7185' : '#e11d48'
  const downColor = isDark ? '#34d399' : '#059669'

  const volumes = bars.map((b) => ({
    value: Math.round(b.volume),
    itemStyle: {
      color:
        b.close >= b.open
          ? isDark
            ? 'rgba(251, 113, 133, 0.72)'
            : 'rgba(225, 29, 72, 0.72)'
          : isDark
            ? 'rgba(52, 211, 153, 0.72)'
            : 'rgba(5, 150, 105, 0.72)',
    },
  }))

  return {
    animation: false,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'cross' },
      backgroundColor: isDark ? 'rgba(15, 23, 42, 0.96)' : 'rgba(255, 255, 255, 0.97)',
      borderColor: axisColor,
      padding: [10, 12],
      textStyle: { color: isDark ? '#f1f5f9' : '#0f172a', fontSize: 12 },
      formatter: (params) => {
        if (!Array.isArray(params) || !params.length) return ''
        const idx = params[0].dataIndex
        const bar = bars[idx]
        if (!bar) return ''
        const prevClose = idx > 0 ? bars[idx - 1].close : bar.open
        const chgPct = prevClose ? (((bar.close - prevClose) / prevClose) * 100).toFixed(2) : '0.00'
        const tone = bar.close >= prevClose ? upColor : downColor
        const sign = Number(chgPct) > 0 ? '+' : ''
        const volStr =
          bar.volume >= 10000
            ? `${(bar.volume / 10000).toFixed(2)} 万手`
            : `${Math.round(bar.volume).toLocaleString()} 手`

        return `
          <div style="font-family:'JetBrains Mono',monospace;min-width:176px;line-height:1.65;">
            <div style="display:flex;justify-content:space-between;font-weight:700;margin-bottom:4px;border-bottom:1px solid ${axisColor};padding-bottom:3px;">
              <span>${bar.date}</span>
              <span style="color:${tone}">${sign}${chgPct}%</span>
            </div>
            <div style="display:flex;justify-content:space-between;"><span style="color:${labelColor}">开盘</span><span>${bar.open.toFixed(2)}</span></div>
            <div style="display:flex;justify-content:space-between;"><span style="color:${labelColor}">收盘</span><span style="color:${tone};font-weight:600;">${bar.close.toFixed(2)}</span></div>
            <div style="display:flex;justify-content:space-between;"><span style="color:${labelColor}">最高 / 最低</span><span>${bar.high.toFixed(2)} / ${bar.low.toFixed(2)}</span></div>
            <div style="display:flex;justify-content:space-between;"><span style="color:${labelColor}">成交量</span><span>${volStr}</span></div>
            <div style="margin-top:4px;padding-top:3px;border-top:1px dashed ${axisColor};font-size:11px;display:flex;gap:8px;">
              <span style="color:#f59e0b">MA5:${ma5[idx] ?? '--'}</span>
              <span style="color:#3b82f6">MA10:${ma10[idx] ?? '--'}</span>
              <span style="color:#8b5cf6">MA20:${ma20[idx] ?? '--'}</span>
            </div>
          </div>
        `
      },
    },
    axisPointer: {
      link: [{ xAxisIndex: 'all' }],
    },
    legend: {
      data: ['日K', 'MA5', 'MA10', 'MA20'],
      top: 2,
      right: 8,
      itemWidth: 12,
      itemHeight: 8,
      textStyle: { color: labelColor, fontSize: 11 },
    },
    grid: [
      { left: 52, right: 16, top: 32, height: '58%' },
      { left: 52, right: 16, top: '74%', height: '18%' },
    ],
    xAxis: [
      {
        type: 'category',
        data: dates,
        boundaryGap: true,
        axisLine: { lineStyle: { color: axisColor } },
        axisLabel: { show: false },
        axisTick: { show: false },
      },
      {
        type: 'category',
        gridIndex: 1,
        data: dates,
        boundaryGap: true,
        axisLine: { lineStyle: { color: axisColor } },
        axisLabel: { color: labelColor, fontSize: 10 },
        axisTick: { show: false },
      },
    ],
    yAxis: [
      {
        scale: true,
        splitNumber: 4,
        axisLabel: { color: labelColor, fontSize: 11 },
        splitLine: { lineStyle: { color: axisColor, type: 'dashed' } },
      },
      {
        scale: true,
        gridIndex: 1,
        splitNumber: 2,
        axisLabel: { show: false },
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { show: false },
      },
    ],
    dataZoom: [{ type: 'inside', xAxisIndex: [0, 1], start: 0, end: 100 }],
    series: [
      {
        name: '日K',
        type: 'candlestick',
        data: ohlc,
        itemStyle: {
          color: upColor,
          color0: downColor,
          borderColor: upColor,
          borderColor0: downColor,
        },
      },
      {
        name: 'MA5',
        type: 'line',
        data: ma5,
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.5, color: '#f59e0b' },
      },
      {
        name: 'MA10',
        type: 'line',
        data: ma10,
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.5, color: '#3b82f6' },
      },
      {
        name: 'MA20',
        type: 'line',
        data: ma20,
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.5, color: '#8b5cf6' },
      },
      {
        name: '成交量(手)',
        type: 'bar',
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: volumes,
      },
    ],
  }
}

/** 基金近 20 日净值走势图配置 */
export function buildFundNavOption(analysis: FundAnalysis, isDark: boolean): EChartsOption | null {
  if (!analysis.history?.length) return null
  const list = [...analysis.history].reverse()
  const axisColor = isDark ? '#334155' : '#e2e8f0'
  const labelColor = isDark ? '#94a3b8' : '#64748b'

  return {
    tooltip: {
      trigger: 'axis',
      backgroundColor: isDark ? '#1e293b' : 'rgba(255,255,255,0.96)',
      borderColor: axisColor,
      textStyle: { color: isDark ? '#f1f5f9' : '#0f172a', fontSize: 12 },
    },
    grid: { left: 52, right: 20, top: 24, bottom: 28 },
    xAxis: {
      type: 'category',
      data: list.map((h) => (h.date || '').slice(5)),
      axisLine: { lineStyle: { color: axisColor } },
      axisLabel: { color: labelColor, fontSize: 11 },
    },
    yAxis: {
      type: 'value',
      scale: true,
      axisLabel: { color: labelColor, fontSize: 11, formatter: (v: number) => v.toFixed(3) },
      splitLine: { lineStyle: { color: axisColor, type: 'dashed' } },
    },
    series: [
      {
        name: '单位净值',
        type: 'line',
        data: list.map((h) => h.nav),
        smooth: true,
        showSymbol: false,
        lineStyle: { color: '#3b82f6', width: 2.2 },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(59, 130, 246, 0.25)' },
              { offset: 1, color: 'rgba(59, 130, 246, 0.01)' },
            ],
          },
        },
        markLine: analysis.avg_nav_5d
          ? {
              symbol: 'none',
              label: { formatter: 'MA5: {c}', color: '#f59e0b', fontSize: 11 },
              data: [{ yAxis: analysis.avg_nav_5d, lineStyle: { color: '#f59e0b', type: 'dashed' } }],
            }
          : undefined,
      },
    ],
  }
}
