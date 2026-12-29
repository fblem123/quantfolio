import { useEffect, useState } from 'react'
import { Alert, Button, Progress, Space, Table, Tag, message } from 'antd'
import {
  BugOutlined,
  CheckCircleOutlined,
  ClockCircleOutlined,
  ExclamationCircleOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  SyncOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons'
import { apiErrorMessage, automationApi } from '../api/client'
import type { CheckupItem, CheckupSuggestion, DailyCheckupResponse } from '../api/types'
import SmartSyncModal from '../components/portfolio/SmartSyncModal'
import { useWorkspace } from '../context/WorkspaceContext'

const LAST_CHECKUP_KEY = 'qf_last_checkup_v1'

function loadCachedCheckup(): DailyCheckupResponse | null {
  try {
    const raw = localStorage.getItem(LAST_CHECKUP_KEY)
    return raw ? (JSON.parse(raw) as DailyCheckupResponse) : null
  } catch {
    return null
  }
}

export default function AutomationCenter() {
  const { triggerRefresh } = useWorkspace()
  const [report, setReport] = useState<DailyCheckupResponse | null>(() => loadCachedCheckup())
  const [running, setRunning] = useState(false)
  const [syncOpen, setSyncOpen] = useState(false)
  const [errorText, setErrorText] = useState('')

  const runCheckup = async () => {
    setRunning(true)
    setErrorText('')
    try {
      const res = await automationApi.checkup()
      setReport(res.data)
      try {
        localStorage.setItem(LAST_CHECKUP_KEY, JSON.stringify(res.data))
      } catch {
        // ignore
      }
      message.success(`体检完成：健康评分 ${res.data.score} 分`)
    } catch (e) {
      setErrorText(apiErrorMessage(e, '执行体检失败'))
    } finally {
      setRunning(false)
    }
  }

  useEffect(() => {
    if (!report) {
      void runCheckup()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const scoreColor = !report
    ? '#2563eb'
    : report.score >= 85
      ? '#059669'
      : report.score >= 65
        ? '#d97706'
        : '#e11d48'

  const checkColumns = [
    {
      title: '巡检项',
      dataIndex: 'title',
      width: 210,
      render: (val: string) => <span style={{ fontWeight: 600 }}>{val}</span>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 96,
      render: (status: CheckupItem['status']) => {
        if (status === 'pass') return <Tag icon={<CheckCircleOutlined />} color="green">通过</Tag>
        if (status === 'warn') return <Tag icon={<ExclamationCircleOutlined />} color="orange">关注</Tag>
        return <Tag icon={<BugOutlined />} color="red">异常</Tag>
      },
    },
    {
      title: '诊断详情',
      dataIndex: 'detail',
    },
    {
      title: '耗时',
      dataIndex: 'latency_ms',
      width: 96,
      align: 'right' as const,
      render: (ms?: number | null) => (
        <span className="num-mono" style={{ color: 'var(--text-muted)', fontSize: 12.5 }}>
          {ms != null ? `${ms} ms` : '—'}
        </span>
      ),
    },
  ]

  const categoryLabel: Record<CheckupSuggestion['category'], string> = {
    bug: 'Bug / 异常',
    data: '行情与数据',
    optimization: '体验 / 性能优化',
    risk: '仓位风控',
  }

  const severityColor: Record<CheckupSuggestion['severity'], string> = {
    high: 'red',
    medium: 'orange',
    low: 'blue',
  }

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {/* 顶部操作与总览条 */}
      <div
        className="surface-card"
        style={{
          padding: '18px 22px',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 16,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
          <Progress
            type="circle"
            size={64}
            percent={report?.score ?? 0}
            strokeColor={scoreColor}
            format={(p) => <span className="num-mono" style={{ fontSize: 16, fontWeight: 700 }}>{p}</span>}
          />
          <div>
            <div style={{ fontSize: 17, fontWeight: 700, color: 'var(--text-primary)' }}>
              半自动化运维与智能持仓中心
            </div>
            <div style={{ fontSize: 13, color: 'var(--text-secondary)', marginTop: 4 }}>
              {report
                ? `最近体检时间：${report.checked_at.replace('T', ' ')} · 实时核验数据库、大盘与持仓行情、账本规范与潜在优化点`
                : '点击右侧按钮立即刷新行情并执行全链路体检'}
            </div>
          </div>
        </div>

        <Space wrap>
          <Button
            icon={<RobotOutlined />}
            onClick={() => setSyncOpen(true)}
          >
            指令 / 截图同步持仓
          </Button>
          <Button
            type="primary"
            icon={<ThunderboltOutlined />}
            loading={running}
            onClick={() => void runCheckup()}
          >
            立即执行全面体检
          </Button>
        </Space>
      </div>

      {errorText && <Alert type="error" showIcon message={errorText} />}

      {/* 核心体检指标 */}
      {report && (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
            gap: 12,
          }}
        >
          <div className="kpi-card">
            <div className="kpi-label"><span>持仓估值覆盖</span></div>
            <div className="kpi-value num-mono">
              {report.summary.valued_count} / {report.summary.total_holdings}
            </div>
            <div className="kpi-foot">
              <span>{report.summary.stocks} 股 · {report.summary.funds} 基</span>
            </div>
          </div>

          <div className="kpi-card">
            <div className="kpi-label"><span>核心指数行情源</span></div>
            <div className="kpi-value num-mono">
              {report.summary.market_indices_ok} / {report.summary.market_indices_total}
            </div>
            <div className="kpi-foot">
              <span>行情刷新耗时 {report.summary.quote_refresh_ms} ms</span>
            </div>
          </div>

          <div className="kpi-card">
            <div className="kpi-label"><span>账本异常项</span></div>
            <div className="kpi-value num-mono">{report.summary.ledger_issues}</div>
            <div className="kpi-foot">
              <span>陈旧基金净值 {report.summary.stale_funds} 只</span>
            </div>
          </div>

          <div className="kpi-card">
            <div className="kpi-label"><span>待确认优化 / 修复建议</span></div>
            <div className="kpi-value num-mono">{report.suggestions.length}</div>
            <div className="kpi-foot">
              <span>半自动迭代：核对后按需执行</span>
            </div>
          </div>
        </div>
      )}

      {/* 诊断检查项明细 */}
      <div className="surface-card-flush fin-table">
        <div className="section-header">
          <Space size={8}>
            <SafetyCertificateOutlined style={{ color: 'var(--brand-primary)' }} />
            <span className="section-title">系统、行情与账本诊断明细</span>
          </Space>
          <Button size="small" icon={<SyncOutlined />} loading={running} onClick={() => void runCheckup()}>
            重新检测
          </Button>
        </div>
        <Table
          rowKey="key"
          size="small"
          pagination={false}
          loading={running}
          columns={checkColumns}
          dataSource={report?.checks || []}
        />
      </div>

      {/* 发现的问题与半自动优化建议 */}
      <div className="surface-card" style={{ padding: '16px 20px' }}>
        <div style={{ fontSize: 14.5, fontWeight: 600, marginBottom: 12 }}>
          发现的问题与优化建议（半自动迭代清单）
        </div>
        {!report || report.suggestions.length === 0 ? (
          <Alert
            type="success"
            showIcon
            message="当前未发现高优先级异常或待修复 Bug"
            description="所有核心行情源、持仓估值和账本规范检查均表现正常。"
          />
        ) : (
          <Space direction="vertical" size={10} style={{ width: '100%' }}>
            {report.suggestions.map((s, idx) => (
              <div
                key={idx}
                style={{
                  padding: '12px 14px',
                  borderRadius: 8,
                  border: '1px solid var(--border-subtle)',
                  background: 'var(--bg-elevated)',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <Space size={8}>
                    <Tag color={severityColor[s.severity]}>
                      {s.severity === 'high' ? '高优先' : s.severity === 'medium' ? '中优先' : '建议'}
                    </Tag>
                    <Tag>{categoryLabel[s.category]}</Tag>
                    <span style={{ fontWeight: 600, fontSize: 13.5 }}>{s.title}</span>
                  </Space>
                </div>
                <div style={{ fontSize: 13, color: 'var(--text-secondary)', marginTop: 6 }}>{s.detail}</div>
                <div style={{ fontSize: 12.5, color: 'var(--brand-primary)', marginTop: 4 }}>
                  建议动作：{s.action_hint}
                </div>
              </div>
            ))}
          </Space>
        )}
      </div>

      {/* 后台自动任务说明 */}
      <div className="surface-card" style={{ padding: '16px 20px' }}>
        <Space size={8} style={{ marginBottom: 10 }}>
          <ClockCircleOutlined style={{ color: 'var(--brand-primary)' }} />
          <span style={{ fontSize: 14.5, fontWeight: 600 }}>已开启的后台半自动化流程</span>
        </Space>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 12 }}>
          <div style={{ padding: '10px 12px', borderRadius: 8, background: 'var(--bg-elevated)', border: '1px solid var(--border-subtle)' }}>
            <div style={{ fontWeight: 600, fontSize: 13 }}>每日 15:40（北京时间）半自动迭代巡检</div>
            <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginTop: 4 }}>
              收盘后自动执行项目回归测试、线上服务与行情新鲜度检测、Bug 与优化点扫描，并生成日报等你确认后再修改部署。
            </div>
          </div>
          <div style={{ padding: '10px 12px', borderRadius: 8, background: 'var(--bg-elevated)', border: '1px solid var(--border-subtle)' }}>
            <div style={{ fontWeight: 600, fontSize: 13 }}>每 5 分钟云端 ↔ 原服务器双向同步</div>
            <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginTop: 4 }}>
              通过「智能同步」提交的持仓改动会实时持久化到云端共享工作台，并在 5 分钟内自动同步至原服务器 agentzc.online。
            </div>
          </div>
        </div>
      </div>

      <SmartSyncModal
        open={syncOpen}
        onClose={() => setSyncOpen(false)}
        onApplied={() => {
          triggerRefresh()
          void runCheckup()
        }}
      />
    </Space>
  )
}
