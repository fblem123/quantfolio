import { useEffect, useMemo, useState } from 'react'
import {
  Alert,
  Button,
  Checkbox,
  Collapse,
  Input,
  InputNumber,
  Modal,
  Segmented,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Upload,
  message,
} from 'antd'
import {
  CameraOutlined,
  CheckCircleOutlined,
  DeleteOutlined,
  EditOutlined,
  PictureOutlined,
  PlusCircleOutlined,
  RobotOutlined,
  SettingOutlined,
  SyncOutlined,
} from '@ant-design/icons'
import { apiErrorMessage, automationApi } from '../../api/client'
import type {
  HoldingDiffItem,
  ReconcileApplyOperation,
  ReconcileMode,
  ReconcilePreviewResponse,
  VisionModelConfig,
  VisionProvider,
} from '../../api/types'

const VISION_STORAGE_KEY = 'qf_vision_config_v1'

interface Props {
  open: boolean
  onClose: () => void
  onApplied: () => void
}

interface StoredVision {
  provider: VisionProvider
  api_key: string
  model: string
  base_url: string
}

const VISION_PRESETS: Record<string, { label: string; provider: VisionProvider; model: string; base_url: string }> = {
  gemini: {
    label: 'Google Gemini (推荐)',
    provider: 'gemini',
    model: 'gemini-2.5-flash',
    base_url: '',
  },
  qwen: {
    label: '阿里云百炼 / 通义千问 VL',
    provider: 'openai_compatible',
    model: 'qwen-vl-max-latest',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions',
  },
  openai: {
    label: 'OpenAI GPT-4o mini',
    provider: 'openai_compatible',
    model: 'gpt-4o-mini',
    base_url: 'https://api.openai.com/v1/chat/completions',
  },
  custom: {
    label: '自定义 OpenAI 兼容接口（豆包 / 硅基流动等）',
    provider: 'openai_compatible',
    model: '',
    base_url: '',
  },
}

const QUICK_EXAMPLES = [
  {
    label: '股票加仓',
    text: '招商银行加仓 100 股，成本 42.10',
  },
  {
    label: '更新基金金额与收益率',
    text: '华安汇宏精选混合A 持有金额改为 5500 元，收益率 -18.5%',
  },
  {
    label: '批量多条指令',
    text: '招商银行加仓 100 股 成本 42.1；\n广发科创人工智能 金额 4100 元 收益率 -12.3%；\n清仓 009505',
  },
  {
    label: '粘贴表格',
    text: '代码\t名称\t持有金额\t收益率\n011144\t华安汇宏精选混合A\t5500.00\t-18.5%\n013402\t华夏恒生科技ETF联接(QDII)A\t4200.00\t-11.2%',
  },
]

function loadStoredVision(): StoredVision {
  try {
    const raw = localStorage.getItem(VISION_STORAGE_KEY)
    if (!raw) return { provider: 'gemini', api_key: '', model: 'gemini-2.5-flash', base_url: '' }
    const parsed = JSON.parse(raw) as Partial<StoredVision>
    return {
      provider: parsed.provider === 'openai_compatible' ? 'openai_compatible' : 'gemini',
      api_key: typeof parsed.api_key === 'string' ? parsed.api_key : '',
      model: typeof parsed.model === 'string' ? parsed.model : 'gemini-2.5-flash',
      base_url: typeof parsed.base_url === 'string' ? parsed.base_url : '',
    }
  } catch {
    return { provider: 'gemini', api_key: '', model: 'gemini-2.5-flash', base_url: '' }
  }
}

async function compressImageToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new Error('读取图片失败'))
    reader.onload = () => {
      const img = new Image()
      img.onerror = () => reject(new Error('图片格式无法解码'))
      img.onload = () => {
        const maxSide = 1600
        let { width, height } = img
        if (width > maxSide || height > maxSide) {
          const scale = maxSide / Math.max(width, height)
          width = Math.round(width * scale)
          height = Math.round(height * scale)
        }
        const canvas = document.createElement('canvas')
        canvas.width = width
        canvas.height = height
        const ctx = canvas.getContext('2d')
        if (!ctx) {
          resolve(String(reader.result))
          return
        }
        ctx.drawImage(img, 0, 0, width, height)
        resolve(canvas.toDataURL('image/jpeg', 0.86))
      }
      img.src = String(reader.result)
    }
    reader.readAsDataURL(file)
  })
}

export default function SmartSyncModal({ open, onClose, onApplied }: Props) {
  const [instruction, setInstruction] = useState('')
  const [images, setImages] = useState<Array<{ id: string; name: string; dataUrl: string }>>([])
  const [mode, setMode] = useState<ReconcileMode>('patch')
  const [vision, setVision] = useState<StoredVision>(() => loadStoredVision())
  const [parsing, setParsing] = useState(false)
  const [applying, setApplying] = useState(false)
  const [preview, setPreview] = useState<ReconcilePreviewResponse | null>(null)
  const [draftItems, setDraftItems] = useState<HoldingDiffItem[]>([])
  const [errorText, setErrorText] = useState('')

  useEffect(() => {
    if (!open) return
    setErrorText('')
  }, [open])

  const hasVisionKey = vision.api_key.trim().length >= 6

  const saveVision = (next: StoredVision) => {
    setVision(next)
    try {
      localStorage.setItem(VISION_STORAGE_KEY, JSON.stringify(next))
    } catch {
      // ignore storage quota errors
    }
  }

  const clearVision = () => {
    const empty: StoredVision = { provider: 'gemini', api_key: '', model: 'gemini-2.5-flash', base_url: '' }
    setVision(empty)
    try {
      localStorage.removeItem(VISION_STORAGE_KEY)
    } catch {
      // ignore
    }
    message.info('已清除本机保存的视觉模型配置')
  }

  const addImageFiles = async (files: File[]) => {
    const remaining = Math.max(0, 3 - images.length)
    if (remaining === 0) {
      message.warning('单次最多上传 3 张持仓截图')
      return
    }
    const picked = files.slice(0, remaining)
    const added: Array<{ id: string; name: string; dataUrl: string }> = []
    for (const file of picked) {
      if (!file.type.startsWith('image/')) continue
      try {
        const dataUrl = await compressImageToDataUrl(file)
        added.push({
          id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
          name: file.name || '粘贴截图.jpg',
          dataUrl,
        })
      } catch (e) {
        message.error(e instanceof Error ? e.message : '图片处理失败')
      }
    }
    if (added.length) {
      setImages((prev) => [...prev, ...added])
    }
  }

  const handlePaste = (e: React.ClipboardEvent) => {
    const items = Array.from(e.clipboardData?.items || [])
    const imgFiles = items
      .filter((item) => item.type.startsWith('image/'))
      .map((item) => item.getAsFile())
      .filter((f): f is File => Boolean(f))
    if (imgFiles.length > 0) {
      e.preventDefault()
      void addImageFiles(imgFiles)
      message.success(`已从剪贴板粘贴 ${imgFiles.length} 张截图`)
    }
  }

  const handlePreview = async () => {
    setErrorText('')
    if (!instruction.trim() && images.length === 0) {
      setErrorText('请输入持仓更新指令、粘贴表格，或上传/粘贴持仓截图。')
      return
    }
    setParsing(true)
    try {
      const visionPayload: VisionModelConfig | null = hasVisionKey
        ? {
            provider: vision.provider,
            api_key: vision.api_key.trim(),
            model: vision.model.trim() || undefined,
            base_url: vision.provider === 'openai_compatible' ? (vision.base_url.trim() || undefined) : undefined,
          }
        : null
      const res = await automationApi.previewReconcile({
        instruction,
        images: images.map((i) => i.dataUrl),
        reconcile_mode: mode,
        vision: visionPayload,
      })
      setPreview(res.data)
      setDraftItems(res.data.items)
    } catch (e) {
      setErrorText(apiErrorMessage(e, '解析失败，请检查输入格式或模型配置'))
    } finally {
      setParsing(false)
    }
  }

  const selectedOps = useMemo(() => {
    return draftItems.filter((item) => item.selected && item.action !== 'noop')
  }, [draftItems])

  const updateDraftItem = (itemId: string, patch: Partial<HoldingDiffItem>) => {
    setDraftItems((prev) => prev.map((it) => (it.item_id === itemId ? { ...it, ...patch } : it)))
  }

  const handleApply = async () => {
    if (selectedOps.length === 0) {
      message.warning('请至少勾选一条待同步的变更')
      return
    }
    setApplying(true)
    setErrorText('')
    try {
      const operations: ReconcileApplyOperation[] = selectedOps.map((item) => ({
        action: item.action as 'create' | 'update' | 'delete',
        holding_id: item.holding_id ?? null,
        type: item.type,
        code: item.code,
        name: item.name ?? null,
        holding_amount: item.holding_amount ?? null,
        yield_rate: item.yield_rate ?? null,
        shares: item.shares ?? null,
        cost_price: item.cost_price ?? null,
        buy_date: item.buy_date ?? null,
      }))
      const res = await automationApi.applyReconcile(operations)
      const { created, updated, deleted } = res.data
      message.success(`持仓已同步：新增 ${created} 条，更新 ${updated} 条，删除 ${deleted} 条`)
      setPreview(null)
      setDraftItems([])
      setInstruction('')
      setImages([])
      onApplied()
      onClose()
    } catch (e) {
      setErrorText(apiErrorMessage(e, '同步写入失败，已自动回滚'))
    } finally {
      setApplying(false)
    }
  }

  const handleResetToInput = () => {
    setPreview(null)
    setDraftItems([])
    setErrorText('')
  }

  const columns = [
    {
      title: '执行',
      dataIndex: 'selected',
      width: 58,
      render: (_: unknown, record: HoldingDiffItem) => (
        <Checkbox
          checked={record.selected}
          disabled={record.action === 'noop'}
          onChange={(e) => updateDraftItem(record.item_id, { selected: e.target.checked })}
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
                onChange={(v) => updateDraftItem(record.item_id, { holding_amount: v ?? null })}
              />
              <InputNumber
                size="small"
                style={{ width: 92 }}
                suffix="%"
                placeholder="收益率"
                value={record.yield_rate ?? undefined}
                onChange={(v) => updateDraftItem(record.item_id, { yield_rate: v ?? null })}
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
              onChange={(v) => updateDraftItem(record.item_id, { shares: v ?? null })}
            />
            <InputNumber
              size="small"
              style={{ width: 102 }}
              prefix="¥"
              placeholder="成本价"
              value={record.cost_price ?? undefined}
              onChange={(v) => updateDraftItem(record.item_id, { cost_price: v ?? null })}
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
    <Modal
      open={open}
      onCancel={onClose}
      width={900}
      destroyOnClose={false}
      title={
        <Space size={8}>
          <RobotOutlined style={{ color: 'var(--brand-primary)' }} />
          <span>智能持仓同步（指令 / 表格 / 截图）</span>
        </Space>
      }
      footer={
        preview ? (
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <Button onClick={handleResetToInput}>返回修改输入</Button>
            <Space>
              <Button onClick={onClose}>取消</Button>
              <Button
                type="primary"
                icon={<CheckCircleOutlined />}
                loading={applying}
                disabled={selectedOps.length === 0}
                onClick={() => void handleApply()}
              >
                确认同步（已选 {selectedOps.length} 项）
              </Button>
            </Space>
          </div>
        ) : (
          <Space>
            <Button onClick={onClose}>取消</Button>
            <Button
              type="primary"
              icon={<SyncOutlined />}
              loading={parsing}
              onClick={() => void handlePreview()}
            >
              智能解析并预览差异
            </Button>
          </Space>
        )
      }
    >
      <div onPaste={handlePaste}>
        {errorText && (
          <Alert type="error" showIcon message={errorText} style={{ marginBottom: 12 }} />
        )}

        {!preview ? (
          <Space direction="vertical" size={14} style={{ width: '100%' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
              <Segmented
                value={mode}
                onChange={(val) => setMode(val as ReconcileMode)}
                options={[
                  { label: '增量更新（只改提及的标的）', value: 'patch' },
                  { label: '全量快照对账（缺失项标为待删除）', value: 'full_snapshot' },
                ]}
              />
              <Space size={6} wrap>
                <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>快捷示例：</span>
                {QUICK_EXAMPLES.map((ex) => (
                  <Button
                    key={ex.label}
                    size="small"
                    type="dashed"
                    onClick={() => setInstruction(ex.text)}
                  >
                    {ex.label}
                  </Button>
                ))}
              </Space>
            </div>

            <Input.TextArea
              rows={5}
              value={instruction}
              onChange={(e) => setInstruction(e.target.value)}
              placeholder={
                '输入中文指令或直接粘贴券商/支付宝/天天基金持仓表格，例如：\n' +
                '• 招商银行加仓 100 股，成本 42.10\n' +
                '• 华安汇宏精选混合A 持有金额改为 5500 元，收益率 -18.5%\n' +
                '• 清仓 009505\n' +
                '也可以直接按 Ctrl+V / Cmd+V 粘贴持仓截图'
              }
            />

            <div
              style={{
                border: '1px dashed var(--border-strong)',
                borderRadius: 10,
                padding: '12px 14px',
                background: 'var(--bg-elevated)',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                <Space>
                  <CameraOutlined style={{ color: 'var(--brand-primary)' }} />
                  <span style={{ fontWeight: 600, fontSize: 13 }}>
                    上传或粘贴持仓截图（最多 3 张）
                  </span>
                  {hasVisionKey ? (
                    <Tag color="green">已配置识图模型 ({vision.model || vision.provider})</Tag>
                  ) : (
                    <Tag color="default">识图需在下方填写个人 API Key</Tag>
                  )}
                </Space>
                <Upload
                  accept="image/png,image/jpeg,image/webp"
                  multiple
                  showUploadList={false}
                  beforeUpload={(file) => {
                    void addImageFiles([file])
                    return false
                  }}
                >
                  <Button size="small" icon={<PictureOutlined />} disabled={images.length >= 3}>
                    选择截图
                  </Button>
                </Upload>
              </div>

              {images.length > 0 && (
                <div style={{ display: 'flex', gap: 10, marginTop: 10, flexWrap: 'wrap' }}>
                  {images.map((img) => (
                    <div
                      key={img.id}
                      style={{
                        position: 'relative',
                        width: 112,
                        height: 82,
                        borderRadius: 8,
                        overflow: 'hidden',
                        border: '1px solid var(--border-subtle)',
                      }}
                    >
                      <img
                        src={img.dataUrl}
                        alt={img.name}
                        style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                      />
                      <Tooltip title="移除截图">
                        <Button
                          size="small"
                          danger
                          shape="circle"
                          icon={<DeleteOutlined />}
                          onClick={() => setImages((prev) => prev.filter((x) => x.id !== img.id))}
                          style={{ position: 'absolute', top: 4, right: 4, width: 22, height: 22, minWidth: 22 }}
                        />
                      </Tooltip>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <Collapse
              size="small"
              items={[
                {
                  key: 'vision-settings',
                  label: (
                    <Space size={6}>
                      <SettingOutlined />
                      <span>视觉大模型设置（上传截图时使用，API Key 仅存当前浏览器）</span>
                    </Space>
                  ),
                  children: (
                    <Space direction="vertical" size={10} style={{ width: '100%' }}>
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                        <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>快速预设：</span>
                        {Object.entries(VISION_PRESETS).map(([key, preset]) => (
                          <Button
                            key={key}
                            size="small"
                            onClick={() =>
                              saveVision({
                                ...vision,
                                provider: preset.provider,
                                model: preset.model || vision.model,
                                base_url: preset.base_url,
                              })
                            }
                          >
                            {preset.label}
                          </Button>
                        ))}
                      </div>
                      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10 }}>
                        <div>
                          <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>协议类型</div>
                          <Select
                            style={{ width: '100%' }}
                            value={vision.provider}
                            onChange={(val) => saveVision({ ...vision, provider: val })}
                            options={[
                              { value: 'gemini', label: 'Google Gemini 原生协议' },
                              { value: 'openai_compatible', label: 'OpenAI 兼容协议（GPT / 千问 VL / 豆包）' },
                            ]}
                          />
                        </div>
                        <div>
                          <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>模型名称</div>
                          <Input
                            placeholder={vision.provider === 'gemini' ? 'gemini-2.5-flash' : 'gpt-4o-mini / qwen-vl-max-latest'}
                            value={vision.model}
                            onChange={(e) => saveVision({ ...vision, model: e.target.value })}
                          />
                        </div>
                        <div>
                          <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>API Key（仅存本机）</div>
                          <Input.Password
                            placeholder="填入你自己的视觉模型 API Key"
                            value={vision.api_key}
                            onChange={(e) => saveVision({ ...vision, api_key: e.target.value })}
                          />
                        </div>
                      </div>
                      {vision.provider === 'openai_compatible' && (
                        <div>
                          <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>HTTPS 接口地址（Chat Completions）</div>
                          <Input
                            placeholder="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
                            value={vision.base_url}
                            onChange={(e) => saveVision({ ...vision, base_url: e.target.value })}
                          />
                        </div>
                      )}
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                          安全说明：文字指令与表格粘贴完全无需填写 Key；填写的 Key 仅保存在本机浏览器，服务端不存储不记录日志。
                        </span>
                        {hasVisionKey && (
                          <Button size="small" danger type="link" onClick={clearVision}>
                            清除本地 Key
                          </Button>
                        )}
                      </div>
                    </Space>
                  ),
                },
              ]}
            />
          </Space>
        ) : (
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
        )}
      </div>
    </Modal>
  )
}
