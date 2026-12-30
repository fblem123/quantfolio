import { Alert, Checkbox, InputNumber, Space, Table, Tag } from 'antd'
import { DeleteOutlined, EditOutlined, PlusCircleOutlined } from '@ant-design/icons'
import type { HoldingDiffItem, ReconcilePreviewResponse } from '../../api/types'

interface SmartSyncPreviewTableProps {
  preview: ReconcilePreviewResponse
  draftItems: HoldingDiffItem[]
  onUpdateItem: (itemId: string, patch: Partial<HoldingDiffItem>) => void
}

export default function SmartSyncPreviewTable({
  preview,
  draftItems,
  onUpdateItem,
}: SmartSyncPreviewTableProps) {
  const columns = [
    {
      title: '执行',
      dataIndex: 'selected',
      width: 58,
      render: (_: unknown, record: HoldingDiffItem) => (
        <Checkbox
          checked={record.selected}
          disabled={record.action === 'noop'}
          onChange={(e) => onUpdateItem(record.item_id, { selected: e.target.checked })}
        />
      ),
    },
    {
      title: '动作',
      dataIndex: 'action',
      width: 82,
      render: (action: HoldingDiffItem['action']) => {
        if (action === 'create') return <Tag icon={<PlusCircleOutlined />} color="blue">新增</Tag>
        if (action === 'update') return <Tag icon={<EditOutlined />} color="orange">更新</Tag>
        if (action === 'delete') return <Tag icon={<DeleteOutlined />} color="red">删除</Tag>
        return <Tag color="default">无变化</Tag>
      },
    },
    {
      title: '标的',
      key: 'asset',
      width: 190,
      render: (_: unknown, record: HoldingDiffItem) => (
        <div>
          <div style={{ fontWeight: 600, fontSize: 13 }}>{record.name || record.code}</div>
          <Space size={4} style={{ marginTop: 2 }}>
            <Tag style={{ margin: 0, fontSize: 11 }}>{record.type === 'stock' ? '股票' : '基金'}</Tag>
            <span className="num-mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
              {record.code}
            </span>
          </Space>
        </div>
      ),
    },
    {
      title: '变更后数值（可直接微调）',
      key: 'values',
      width: 245,
      render: (_: unknown, record: HoldingDiffItem) => {
        if (record.action === 'delete') {
          return <span style={{ color: 'var(--up-color)', fontSize: 12.5 }}>将从持仓账本中移除</span>
        }
        if (record.type === 'fund') {
          return (
            <Space size={6} wrap>
              <InputNumber
                size="small"
                style={{ width: 112 }}
                prefix="¥"
                placeholder="金额"
                value={record.holding_amount ?? undefined}
                onChange={(v) => onUpdateItem(record.item_id, { holding_amount: v ?? null })}
              />
              <InputNumber
                size="small"
                style={{ width: 92 }}
                suffix="%"
                placeholder="收益率"
                value={record.yield_rate ?? undefined}
                onChange={(v) => onUpdateItem(record.item_id, { yield_rate: v ?? null })}
              />
            </Space>
          )
        }
        return (
          <Space size={6} wrap>
            <InputNumber
              size="small"
              style={{ width: 102 }}
              suffix="股"
              placeholder="股数"
              value={record.shares ?? undefined}
              onChange={(v) => onUpdateItem(record.item_id, { shares: v ?? null })}
            />
            <InputNumber
              size="small"
              style={{ width: 102 }}
              prefix="¥"
              placeholder="成本价"
              value={record.cost_price ?? undefined}
              onChange={(v) => onUpdateItem(record.item_id, { cost_price: v ?? null })}
            />
          </Space>
        )
      },
    },
    {
      title: '差异对比与识别依据',
      key: 'diff',
      render: (_: unknown, record: HoldingDiffItem) => (
        <div style={{ fontSize: 12.5 }}>
          {record.changes.map((c, idx) => (
            <div key={idx} className="num-mono" style={{ color: 'var(--text-primary)' }}>{c}</div>
          ))}
          {record.reason && (
            <div style={{ fontSize: 11.5, color: 'var(--text-muted)', marginTop: 2 }}>{record.reason}</div>
          )}
        </div>
      ),
    },
  ]

  return (
    <Space direction="vertical" size={12} style={{ width: '100%' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
        <Space size={8} wrap>
          <Tag color="blue">新增 {preview.summary.create || 0}</Tag>
          <Tag color="orange">更新 {preview.summary.update || 0}</Tag>
          <Tag color="red">删除 {preview.summary.delete || 0}</Tag>
          <Tag color="default">无变化 {preview.summary.noop || 0}</Tag>
        </Space>
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
          解析引擎：{preview.parser_used}
        </span>
      </div>

      {preview.warnings.length > 0 && (
        <Alert
          type="warning"
          showIcon
          message="核对提示"
          description={preview.warnings.map((w, i) => <div key={i}>{w}</div>)}
        />
      )}

      {preview.unmatched.length > 0 && (
        <Alert
          type="info"
          showIcon
          message={`以下 ${preview.unmatched.length} 条内容未自动匹配，请补充代码或检查格式`}
          description={preview.unmatched.map((u, i) => <div key={i}>{u}</div>)}
        />
      )}

      <Table
        rowKey="item_id"
        size="small"
        pagination={false}
        scroll={{ x: 760, y: 360 }}
        columns={columns}
        dataSource={draftItems}
        locale={{ emptyText: '未解析到任何可同步的持仓变更，请返回调整指令或截图。' }}
      />
    </Space>
  )
}
