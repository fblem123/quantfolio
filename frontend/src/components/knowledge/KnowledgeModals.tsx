import { Alert, Button, Drawer, Empty, Input, Modal, Select, Space, Switch, Tag } from 'antd'
import { ThunderboltOutlined } from '@ant-design/icons'
import type { RagChunkItem, RagDocumentItem } from '../../api/types'
import { RAG_MODEL_PRESETS, type StoredRagModel } from '../../utils/byokModelStorage'

export interface DocFormState {
  title: string
  filename: string
  content: string
}

interface KnowledgeModalsProps {
  editorOpen: boolean
  editingId: string | null
  docForm: DocFormState
  savingDoc: boolean
  onEditorClose: () => void
  onDocFormChange: (next: DocFormState) => void
  onSaveDoc: () => void
  chunkDoc: RagDocumentItem | null
  chunks: RagChunkItem[]
  loadingChunks: boolean
  onChunkDrawerClose: () => void
  settingsOpen: boolean
  modelCfg: StoredRagModel
  hasModelKey: boolean
  onSettingsClose: () => void
  onSaveModelCfg: (next: StoredRagModel) => void
  onClearModelCfg: () => void
}

export default function KnowledgeModals({
  editorOpen,
  editingId,
  docForm,
  savingDoc,
  onEditorClose,
  onDocFormChange,
  onSaveDoc,
  chunkDoc,
  chunks,
  loadingChunks,
  onChunkDrawerClose,
  settingsOpen,
  modelCfg,
  hasModelKey,
  onSettingsClose,
  onSaveModelCfg,
  onClearModelCfg,
}: KnowledgeModalsProps) {
  return (
    <>
      {/* 新建 / 编辑文档弹窗 */}
      <Modal
        open={editorOpen}
        onCancel={onEditorClose}
        onOk={onSaveDoc}
        confirmLoading={savingDoc}
        width={740}
        title={editingId ? '编辑知识库文档' : '新建知识库笔记'}
        okText="保存并建立索引"
      >
        <Space direction="vertical" size={12} style={{ width: '100%', marginTop: 12 }}>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 220px', gap: 10 }}>
            <div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>文档标题</div>
              <Input
                maxLength={160}
                placeholder="例如：个人投资纪律与风控手册"
                value={docForm.title}
                onChange={(e) => onDocFormChange({ ...docForm, title: e.target.value })}
              />
            </div>
            <div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>文件名（.md / .txt）</div>
              <Input
                maxLength={160}
                placeholder="策略笔记.md"
                value={docForm.filename}
                onChange={(e) => onDocFormChange({ ...docForm, filename: e.target.value })}
              />
            </div>
          </div>
          <div>
            <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>
              正文内容（支持 Markdown 标题自动按章节切分，最多 64,000 字）
            </div>
            <Input.TextArea
              rows={13}
              maxLength={64000}
              showCount
              placeholder="粘贴研报摘要、交易纪律或复盘记录..."
              value={docForm.content}
              onChange={(e) => onDocFormChange({ ...docForm, content: e.target.value })}
            />
          </div>
        </Space>
      </Modal>

      {/* 分块明细查看抽屉 */}
      <Drawer
        open={Boolean(chunkDoc)}
        onClose={onChunkDrawerClose}
        width="min(620px, 100vw)"
        title={chunkDoc ? `分块索引明细 · ${chunkDoc.title}` : '分块索引明细'}
      >
        {loadingChunks ? (
          <div style={{ color: 'var(--text-muted)' }}>正在加载分块...</div>
        ) : chunks.length === 0 ? (
          <Empty description="暂无分块" />
        ) : (
          <Space direction="vertical" size={10} style={{ width: '100%' }}>
            <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
              共切分为 {chunks.length} 个检索块，每个分块自动继承 Markdown 章节路径与原文行号。
            </div>
            {chunks.map((ch) => (
              <div
                key={ch.id}
                style={{
                  padding: '10px 12px',
                  borderRadius: 8,
                  border: '1px solid var(--border-subtle)',
                  background: 'var(--bg-elevated)',
                }}
              >
                <Space size={6} wrap style={{ marginBottom: 6 }}>
                  <Tag color="blue" style={{ margin: 0 }}>Chunk #{ch.ordinal}</Tag>
                  {ch.heading && <Tag style={{ margin: 0 }}>{ch.heading}</Tag>}
                  <span className="num-mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                    L{ch.start_line}–L{ch.end_line} · {ch.char_count} 字 · {ch.term_count} 词项
                  </span>
                </Space>
                <div style={{ fontSize: 12.5, whiteSpace: 'pre-wrap', lineHeight: 1.55 }}>{ch.content}</div>
              </div>
            ))}
          </Space>
        )}
      </Drawer>

      {/* BYOK 模型与向量检索配置弹窗 */}
      <Modal
        open={settingsOpen}
        onCancel={onSettingsClose}
        footer={
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            {hasModelKey ? (
              <Button danger type="link" onClick={onClearModelCfg}>清除本地 Key</Button>
            ) : <span />}
            <Button type="primary" onClick={onSettingsClose}>完成</Button>
          </div>
        }
        width={660}
        title={
          <Space size={8}>
            <ThunderboltOutlined style={{ color: 'var(--brand-primary)' }} />
            <span>RAG 大模型与语义向量配置（仅存本地浏览器）</span>
          </Space>
        }
      >
        <Space direction="vertical" size={12} style={{ width: '100%', marginTop: 10 }}>
          <Alert
            type="info"
            showIcon
            message="不填 Key 也可免费使用 BM25 + 金融同义词检索引擎；填入你自己的 Key 后将同时解锁 AI 深度问答与语义向量混合检索（RRF），Key 仅存于本机浏览器，服务端不落盘。"
          />
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
            <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>一键预设：</span>
            {Object.entries(RAG_MODEL_PRESETS).map(([key, item]) => (
              <Button
                key={key}
                size="small"
                onClick={() => onSaveModelCfg({ ...modelCfg, ...item.cfg })}
              >
                {item.label}
              </Button>
            ))}
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10 }}>
            <div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>模型协议</div>
              <Select
                style={{ width: '100%' }}
                value={modelCfg.provider}
                onChange={(val) => onSaveModelCfg({ ...modelCfg, provider: val })}
                options={[
                  { value: 'gemini', label: 'Google Gemini 原生协议' },
                  { value: 'openai_compatible', label: 'OpenAI 兼容协议（千问 / DeepSeek / GPT）' },
                ]}
              />
            </div>
            <div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>API Key（仅存本机）</div>
              <Input.Password
                placeholder="输入你的 API Key"
                value={modelCfg.api_key}
                onChange={(e) => onSaveModelCfg({ ...modelCfg, api_key: e.target.value })}
              />
            </div>
            <div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>问答模型（Chat Model）</div>
              <Input
                placeholder={modelCfg.provider === 'gemini' ? 'gemini-2.5-flash' : 'qwen-plus / deepseek-chat / gpt-4o-mini'}
                value={modelCfg.chat_model}
                onChange={(e) => onSaveModelCfg({ ...modelCfg, chat_model: e.target.value })}
              />
            </div>
            <div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>向量模型（Embedding Model）</div>
              <Input
                disabled={!modelCfg.enable_embeddings}
                placeholder={modelCfg.provider === 'gemini' ? 'text-embedding-004' : 'text-embedding-v3 / text-embedding-3-small'}
                value={modelCfg.embedding_model}
                onChange={(e) => onSaveModelCfg({ ...modelCfg, embedding_model: e.target.value })}
              />
            </div>
          </div>

          {modelCfg.provider === 'openai_compatible' && (
            <div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>Chat Completions HTTPS 地址</div>
              <Input
                placeholder="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
                value={modelCfg.base_url}
                onChange={(e) => onSaveModelCfg({ ...modelCfg, base_url: e.target.value })}
              />
            </div>
          )}

          <Space size={8}>
            <Switch
              size="small"
              checked={modelCfg.enable_embeddings}
              onChange={(checked) => onSaveModelCfg({ ...modelCfg, enable_embeddings: checked })}
            />
            <span style={{ fontSize: 12.5 }}>启用向量语义混合检索（若所用服务商不支持 `/embeddings` 可关闭，自动保留 BM25）</span>
          </Space>
        </Space>
      </Modal>
    </>
  )
}
