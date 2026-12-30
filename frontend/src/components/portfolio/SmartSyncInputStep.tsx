import { Button, Collapse, Input, Segmented, Select, Space, Tag, Tooltip, Upload } from 'antd'
import { CameraOutlined, DeleteOutlined, PictureOutlined, SettingOutlined } from '@ant-design/icons'
import type { ReconcileMode } from '../../api/types'
import { VISION_PRESETS, type StoredVision } from '../../utils/byokModelStorage'

export interface UploadedImageItem {
  id: string
  name: string
  dataUrl: string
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

interface SmartSyncInputStepProps {
  mode: ReconcileMode
  onModeChange: (mode: ReconcileMode) => void
  instruction: string
  onInstructionChange: (text: string) => void
  images: UploadedImageItem[]
  onAddImages: (files: File[]) => void
  onRemoveImage: (id: string) => void
  vision: StoredVision
  hasVisionKey: boolean
  onSaveVision: (next: StoredVision) => void
  onClearVision: () => void
}

export default function SmartSyncInputStep({
  mode,
  onModeChange,
  instruction,
  onInstructionChange,
  images,
  onAddImages,
  onRemoveImage,
  vision,
  hasVisionKey,
  onSaveVision,
  onClearVision,
}: SmartSyncInputStepProps) {
  return (
    <Space direction="vertical" size={14} style={{ width: '100%' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
        <Segmented
          value={mode}
          onChange={(val) => onModeChange(val as ReconcileMode)}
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
              onClick={() => onInstructionChange(ex.text)}
            >
              {ex.label}
            </Button>
          ))}
        </Space>
      </div>

      <Input.TextArea
        rows={5}
        value={instruction}
        onChange={(e) => onInstructionChange(e.target.value)}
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
              onAddImages([file])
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
                    onClick={() => onRemoveImage(img.id)}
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
                        onSaveVision({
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
                      onChange={(val) => onSaveVision({ ...vision, provider: val })}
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
                      onChange={(e) => onSaveVision({ ...vision, model: e.target.value })}
                    />
                  </div>
                  <div>
                    <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>API Key（仅存本机）</div>
                    <Input.Password
                      placeholder="填入你自己的视觉模型 API Key"
                      value={vision.api_key}
                      onChange={(e) => onSaveVision({ ...vision, api_key: e.target.value })}
                    />
                  </div>
                </div>
                {vision.provider === 'openai_compatible' && (
                  <div>
                    <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>HTTPS 接口地址（Chat Completions）</div>
                    <Input
                      placeholder="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
                      value={vision.base_url}
                      onChange={(e) => onSaveVision({ ...vision, base_url: e.target.value })}
                    />
                  </div>
                )}
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                    安全说明：文字指令与表格粘贴完全无需填写 Key；填写的 Key 仅保存在本机浏览器，服务端不存储不记录日志。
                  </span>
                  {hasVisionKey && (
                    <Button size="small" danger type="link" onClick={onClearVision}>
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
  )
}
