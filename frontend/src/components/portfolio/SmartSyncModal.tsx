import { useEffect, useMemo, useState } from 'react'
import { Alert, Button, Modal, Space, message } from 'antd'
import { CheckCircleOutlined, RobotOutlined, SyncOutlined } from '@ant-design/icons'
import { apiErrorMessage, automationApi } from '../../api/client'
import type {
  HoldingDiffItem,
  ReconcileApplyOperation,
  ReconcileMode,
  ReconcilePreviewResponse,
} from '../../api/types'
import {
  buildVisionPayload,
  clearStoredVision,
  loadStoredVision,
  saveStoredVision,
  type StoredVision,
} from '../../utils/byokModelStorage'
import SmartSyncInputStep, { type UploadedImageItem } from './SmartSyncInputStep'
import SmartSyncPreviewTable from './SmartSyncPreviewTable'

interface Props {
  open: boolean
  onClose: () => void
  onApplied: () => void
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
  const [images, setImages] = useState<UploadedImageItem[]>([])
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

  const handleSaveVision = (next: StoredVision) => {
    setVision(next)
    saveStoredVision(next)
  }

  const handleClearVision = () => {
    setVision(clearStoredVision())
    message.info('已清除本机保存的视觉模型配置')
  }

  const addImageFiles = async (files: File[]) => {
    const remaining = Math.max(0, 3 - images.length)
    if (remaining === 0) {
      message.warning('单次最多上传 3 张持仓截图')
      return
    }
    const picked = files.slice(0, remaining)
    const added: UploadedImageItem[] = []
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
      const res = await automationApi.previewReconcile({
        instruction,
        images: images.map((i) => i.dataUrl),
        reconcile_mode: mode,
        vision: buildVisionPayload(vision),
      })
      setPreview(res.data)
      setDraftItems(res.data.items)
    } catch (e) {
      setErrorText(apiErrorMessage(e, '解析失败，请检查输入格式或模型配置'))
    } finally {
      setParsing(false)
    }
  }

  const selectedOps = useMemo(
    () => draftItems.filter((item) => item.selected && item.action !== 'noop'),
    [draftItems]
  )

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
          <SmartSyncInputStep
            mode={mode}
            onModeChange={setMode}
            instruction={instruction}
            onInstructionChange={setInstruction}
            images={images}
            onAddImages={(files) => void addImageFiles(files)}
            onRemoveImage={(id) => setImages((prev) => prev.filter((x) => x.id !== id))}
            vision={vision}
            hasVisionKey={hasVisionKey}
            onSaveVision={handleSaveVision}
            onClearVision={handleClearVision}
          />
        ) : (
          <SmartSyncPreviewTable
            preview={preview}
            draftItems={draftItems}
            onUpdateItem={updateDraftItem}
          />
        )}
      </div>
    </Modal>
  )
}
