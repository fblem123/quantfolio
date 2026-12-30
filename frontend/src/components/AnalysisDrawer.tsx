import { useEffect, useRef, useState } from 'react'
import { Button, Drawer, Empty, Space, Spin, Tag, message } from 'antd'
import { PlusCircleOutlined, StarOutlined } from '@ant-design/icons'
import { apiErrorMessage, watchApi } from '../api/client'
import type { FundAnalysis, StockAnalysis } from '../api/types'
import { useWorkspace } from '../context/WorkspaceContext'
import FundAnalysisView from './analysis/FundAnalysisView'
import StockAnalysisView from './analysis/StockAnalysisView'

type Analysis = (
  | (FundAnalysis & { _type: 'fund'; price?: never })
  | (StockAnalysis & { _type: 'stock'; fund?: never })
) & { _name?: string | null }

export default function AnalysisDrawer() {
  const { drawerTarget, closeAnalysis, openQuickTrade, isDark, refreshTick } = useWorkspace()
  const [loading, setLoading] = useState(false)
  const [analysis, setAnalysis] = useState<Analysis | null>(null)
  const [klineDays, setKlineDays] = useState(60)
  const [addingWatch, setAddingWatch] = useState(false)
  const lastLoadedKey = useRef('')

  useEffect(() => {
    if (!drawerTarget) {
      setAnalysis(null)
      lastLoadedKey.current = ''
      return
    }
    let cancelled = false
    const targetKey = `${drawerTarget.type}:${drawerTarget.code}:${klineDays}`
    const silent = lastLoadedKey.current === targetKey
    const run = async () => {
      if (!silent) setLoading(true)
      try {
        if (drawerTarget.type === 'fund') {
          const res = await watchApi.fundAnalysis(drawerTarget.code)
          if (!cancelled) {
            lastLoadedKey.current = targetKey
            setAnalysis({ ...res.data, _type: 'fund', _name: drawerTarget.name })
          }
        } else {
          const res = await watchApi.stockAnalysis(drawerTarget.code, klineDays)
          if (!cancelled) {
            lastLoadedKey.current = targetKey
            setAnalysis({ ...res.data, _type: 'stock', _name: drawerTarget.name })
          }
        }
      } catch (e) {
        if (!cancelled && !silent) {
          message.error(apiErrorMessage(e, '获取深度分析数据失败'))
        }
      } finally {
        if (!cancelled && !silent) setLoading(false)
      }
    }
    run()
    return () => {
      cancelled = true
    }
  }, [drawerTarget, klineDays, refreshTick])

  const handleQuickWatch = async () => {
    if (!drawerTarget) return
    setAddingWatch(true)
    try {
      await watchApi.add({
        type: drawerTarget.type,
        code: analysis?.code || drawerTarget.code,
        name: analysis?.name || analysis?.fund?.name || drawerTarget.name,
      })
      message.success('已加入自选观察')
    } catch (e) {
      message.info(apiErrorMessage(e, '已在自选列表中'))
    } finally {
      setAddingWatch(false)
    }
  }

  const handleQuickBuy = () => {
    if (!drawerTarget) return
    const isFund = drawerTarget.type === 'fund'
    const curPrice = isFund
      ? analysis?.fund?.est_nav || analysis?.fund?.nav
      : analysis?.price
    openQuickTrade({
      type: drawerTarget.type,
      code: analysis?.code || drawerTarget.code,
      name: analysis?.name || analysis?.fund?.name || drawerTarget.name,
      price: curPrice,
      action: 'buy',
    })
  }

  const isIndex = Boolean((analysis?.code || drawerTarget?.code || '').match(/^(sh000|sz399)/))
  const displayTitle =
    analysis?.name ||
    analysis?.fund?.name ||
    drawerTarget?.name ||
    drawerTarget?.code ||
    '深度投研诊断'

  return (
    <Drawer
      open={!!drawerTarget}
      onClose={closeAnalysis}
      width={680}
      destroyOnClose
      title={
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', paddingRight: 8 }}>
          <Space size={8} wrap>
            <span style={{ fontWeight: 700, fontSize: 16 }}>{displayTitle}</span>
            <span className="code-chip">{analysis?.code || drawerTarget?.code}</span>
            <Tag color={drawerTarget?.type === 'fund' ? 'blue' : isIndex ? 'purple' : 'gold'} style={{ margin: 0 }}>
              {drawerTarget?.type === 'fund' ? '公募基金' : isIndex ? '核心指数' : 'A股标的'}
            </Tag>
          </Space>
          {!isIndex && (
            <Space size={8}>
              <Button size="small" icon={<StarOutlined />} loading={addingWatch} onClick={handleQuickWatch}>
                加自选
              </Button>
              <Button size="small" type="primary" icon={<PlusCircleOutlined />} onClick={handleQuickBuy}>
                记一笔买入
              </Button>
            </Space>
          )}
        </div>
      }
    >
      <Spin spinning={loading}>
        {!loading && !analysis && <Empty description="暂无该标的分析数据" />}

        {analysis?._type === 'stock' && (
          <StockAnalysisView
            analysis={analysis}
            isDark={isDark}
            isIndex={isIndex}
            klineDays={klineDays}
            onKlineDaysChange={setKlineDays}
          />
        )}

        {analysis?._type === 'fund' && (
          <FundAnalysisView analysis={analysis} isDark={isDark} />
        )}
      </Spin>
    </Drawer>
  )
}
