import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert,
  Button,
  Drawer,
  Empty,
  Input,
  Modal,
  Popconfirm,
  Progress,
  Segmented,
  Select,
  Space,
  Switch,
  Tag,
  Tooltip,
  Upload,
  message,
} from 'antd'
import {
  BookOutlined,
  CloudUploadOutlined,
  DeleteOutlined,
  EditOutlined,
  FileAddOutlined,
  FileTextOutlined,
  NodeIndexOutlined,
  PieChartOutlined,
  SearchOutlined,
  SendOutlined,
  SettingOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons'
import { apiErrorMessage, knowledgeApi, ragApi } from '../api/client'
import type {
  RagAskResponse,
  RagChunkItem,
  RagDocumentItem,
  RagDocumentsResponse,
  RagModelConfig,
  RagSearchResponse,
  VisionProvider,
} from '../api/types'

const RAG_MODEL_STORAGE_KEY = 'qf_rag_model_v1'
const VISION_FALLBACK_KEY = 'qf_vision_config_v1'

interface StoredRagModel {
  provider: VisionProvider
  api_key: string
  chat_model: string
  embedding_model: string
  base_url: string
  enable_embeddings: boolean
}

const MODEL_PRESETS: Record<string, { label: string; cfg: Omit<StoredRagModel, 'api_key'> }> = {
  gemini: {
    label: 'Google Gemini (推荐)',
    cfg: {
      provider: 'gemini',
      chat_model: 'gemini-2.5-flash',
      embedding_model: 'text-embedding-004',
      base_url: '',
      enable_embeddings: true,
    },
  },
  qwen: {
    label: '阿里云百炼 / 通义千问',
    cfg: {
      provider: 'openai_compatible',
      chat_model: 'qwen-plus',
      embedding_model: 'text-embedding-v3',
      base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions',
      enable_embeddings: true,
    },
  },
  deepseek: {
    label: 'DeepSeek (仅问答 + BM25)',
    cfg: {
      provider: 'openai_compatible',
      chat_model: 'deepseek-chat',
      embedding_model: '',
      base_url: 'https://api.deepseek.com/chat/completions',
      enable_embeddings: false,
    },
  },
  openai: {
    label: 'OpenAI GPT-4o mini',
    cfg: {
      provider: 'openai_compatible',
      chat_model: 'gpt-4o-mini',
      embedding_model: 'text-embedding-3-small',
      base_url: 'https://api.openai.com/v1/chat/completions',
      enable_embeddings: true,
    },
  },
}

const STARTER_TEMPLATES = [
  {
    label: '投资纪律与风控手册',
    title: '个人投资纪律与风控手册',
    filename: '投资纪律手册.md',
    content: `# 个人投资纪律与风控手册

## 1. 仓位控制规则
- 单一股票仓位上限不超过总资产的 20%，单一行业主题基金不超过 25%。
- 黄金与固收类防御底仓保持在 10% 至 20% 之间，用于平滑权益波动。
- 持有金额低于 50 元的碎仓在每月底统一清理。

## 2. 止盈与止损纪律
- 个股跌破买入成本价 12% 时触发基本面复核，若逻辑破坏则分批止损。
- 宽基指数基金浮亏超过 15% 时开启分批定投摊薄成本，单次补仓不超过剩余现金的 20%。
- 主题类高波动基金（AI、半导体、恒生科技）浮盈超过 30% 时止盈 1/3 锁定利润。

## 3. 复盘节奏
- 每周日复盘前五大重仓股基的净值变动与估值分位。
- 每月底归档一次持仓组合快照，对比资产配置偏离度。`,
  },
  {
    label: '个股深度研报笔记',
    title: '招商银行(sh600036) 跟踪笔记',
    filename: '招商银行跟踪笔记.md',
    content: `# 招商银行 (sh600036) 跟踪笔记

## 核心逻辑
- 零售银行龙头，活期存款占比高、负债成本具备结构性优势。
- 分红比例稳定在 35% 左右，长期作为高股息防御底仓持有。

## 关键观察指标
- 关注净息差（NIM）企稳节奏与不良贷款率（维持在 1% 以内）。
- PB 估值低于 0.9 倍时具备较高安全边际，可逢低增配。`,
  },
]

const QUICK_QUESTIONS = [
  '总结我的仓位控制与止损纪律有哪些关键数字？',
  '对照知识库里的风控规则，核查我当前持仓有没有超仓或需要清理的碎仓？',
  '知识库里对招商银行（sh600036）的核心逻辑和估值观察指标是什么？',
]

function loadStoredModel(): StoredRagModel {
  try {
    const raw = localStorage.getItem(RAG_MODEL_STORAGE_KEY)
    if (raw) {
      const p = JSON.parse(raw) as Partial<StoredRagModel>
      return {
        provider: p.provider === 'openai_compatible' ? 'openai_compatible' : 'gemini',
        api_key: typeof p.api_key === 'string' ? p.api_key : '',
        chat_model: typeof p.chat_model === 'string' ? p.chat_model : 'gemini-2.5-flash',
        embedding_model: typeof p.embedding_model === 'string' ? p.embedding_model : 'text-embedding-004',
        base_url: typeof p.base_url === 'string' ? p.base_url : '',
        enable_embeddings: p.enable_embeddings !== false,
      }
    }
    // Reuse BYOK key from SmartSyncModal if user already saved one
    const fallback = localStorage.getItem(VISION_FALLBACK_KEY)
    if (fallback) {
      const v = JSON.parse(fallback) as { provider?: VisionProvider; api_key?: string; model?: string; base_url?: string }
      if (v.api_key) {
        return {
          provider: v.provider === 'openai_compatible' ? 'openai_compatible' : 'gemini',
          api_key: v.api_key,
          chat_model: v.model || (v.provider === 'openai_compatible' ? 'gpt-4o-mini' : 'gemini-2.5-flash'),
          embedding_model: v.provider === 'openai_compatible' ? 'text-embedding-3-small' : 'text-embedding-004',
          base_url: v.base_url || '',
          enable_embeddings: true,
        }
      }
    }
  } catch {
    // ignore storage errors
  }
  return {
    provider: 'gemini',
    api_key: '',
    chat_model: 'gemini-2.5-flash',
    embedding_model: 'text-embedding-004',
    base_url: '',
    enable_embeddings: true,
  }
}

function fileBadge(filename: string) {
  const lower = filename.toLowerCase()
  if (lower.includes('.pdf')) return <Tag color="red">PDF</Tag>
  if (lower.includes('.docx')) return <Tag color="blue">Word</Tag>
  if (lower.includes('.csv')) return <Tag color="green">CSV</Tag>
  if (lower.includes('.json')) return <Tag color="purple">JSON</Tag>
  return <Tag color="default">MD/TXT</Tag>
}

export default function KnowledgeBase() {
  const [kb, setKb] = useState<RagDocumentsResponse>({
    stats: { total_documents: 0, total_chunks: 0, total_chars: 0 },
    documents: [],
  })
  const [loading, setLoading] = useState(true)
  const [uploading, setUploading] = useState(false)
  const [archiving, setArchiving] = useState(false)
  const [filterText, setFilterText] = useState('')

  // Document Editor Modal
  const [editorOpen, setEditorOpen] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [docForm, setDocForm] = useState({ title: '', filename: '', content: '' })
  const [savingDoc, setSavingDoc] = useState(false)

  // Chunk Inspector Drawer
  const [chunkDoc, setChunkDoc] = useState<RagDocumentItem | null>(null)
  const [chunks, setChunks] = useState<RagChunkItem[]>([])
  const [loadingChunks, setLoadingChunks] = useState(false)

  // BYOK Model Settings Modal
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [modelCfg, setModelCfg] = useState<StoredRagModel>(() => loadStoredModel())

  // Right panel: RAG Q&A vs Search Debugger
  const [panelMode, setPanelMode] = useState<'ask' | 'search'>('ask')
  const [question, setQuestion] = useState('')
  const [scopeDocId, setScopeDocId] = useState<string>('all')
  const [includePortfolio, setIncludePortfolio] = useState(true)
  const [topK, setTopK] = useState(5)
  const [querying, setQuerying] = useState(false)
  const [askResult, setAskResult] = useState<RagAskResponse | null>(null)
  const [searchResult, setSearchResult] = useState<RagSearchResponse | null>(null)
  const [queryError, setQueryError] = useState('')

  const hasModelKey = modelCfg.api_key.trim().length >= 6

  const loadDocuments = useCallback(async () => {
    setLoading(true)
    try {
      const res = await ragApi.listDocuments()
      setKb(res.data)
    } catch (e) {
      message.error(apiErrorMessage(e, '加载知识库列表失败'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadDocuments()
  }, [loadDocuments])

  const saveModelCfg = (next: StoredRagModel) => {
    setModelCfg(next)
    try {
      localStorage.setItem(RAG_MODEL_STORAGE_KEY, JSON.stringify(next))
    } catch {
      // ignore
    }
  }

  const clearModelCfg = () => {
    const empty: StoredRagModel = {
      provider: 'gemini',
      api_key: '',
      chat_model: 'gemini-2.5-flash',
      embedding_model: 'text-embedding-004',
      base_url: '',
      enable_embeddings: true,
    }
    setModelCfg(empty)
    try {
      localStorage.removeItem(RAG_MODEL_STORAGE_KEY)
    } catch {
      // ignore
    }
    message.info('已清除本地保存的模型 Key')
  }

  const buildModelPayload = (): RagModelConfig | null => {
    if (!hasModelKey) return null
    return {
      provider: modelCfg.provider,
      api_key: modelCfg.api_key.trim(),
      chat_model: modelCfg.chat_model.trim() || undefined,
      embedding_model: modelCfg.embedding_model.trim() || undefined,
      base_url: modelCfg.provider === 'openai_compatible' ? (modelCfg.base_url.trim() || undefined) : undefined,
      enable_embeddings: modelCfg.enable_embeddings && Boolean(modelCfg.embedding_model.trim() || modelCfg.provider === 'gemini'),
    }
  }

  const handleUploadFile = async (file: File) => {
    setUploading(true)
    try {
      const res = await ragApi.upload(file)
      const doc = res.data.document
      message.success(`已入库「${doc.title}」（${doc.chunk_count} 个分块，${doc.char_count} 字）`)
      if (res.data.warnings?.length) {
        message.warning(res.data.warnings.join(' '))
      }
      await loadDocuments()
    } catch (e) {
      message.error(apiErrorMessage(e, '文件导入失败'))
    } finally {
      setUploading(false)
    }
  }

  const handleArchivePortfolio = async () => {
    setArchiving(true)
    try {
      const res = await ragApi.archivePortfolio()
      message.success(`已归档持仓快照「${res.data.document.title}」（${res.data.document.chunk_count} 个分块）`)
      await loadDocuments()
    } catch (e) {
      message.error(apiErrorMessage(e, '归档持仓快照失败'))
    } finally {
      setArchiving(false)
    }
  }

  const openNewEditor = (template?: typeof STARTER_TEMPLATES[number]) => {
    setEditingId(null)
    setDocForm(
      template
        ? { title: template.title, filename: template.filename, content: template.content }
        : { title: '', filename: '投研笔记.md', content: '' }
    )
    setEditorOpen(true)
  }

  const openEditDoc = async (doc: RagDocumentItem) => {
    try {
      const res = await knowledgeApi.get(doc.id)
      setEditingId(doc.id)
      setDocForm({ title: res.data.title, filename: res.data.filename, content: res.data.content })
      setEditorOpen(true)
    } catch (e) {
      message.error(apiErrorMessage(e, '读取文档内容失败'))
    }
  }

  const handleSaveDoc = async () => {
    if (!docForm.title.trim() || !docForm.filename.trim() || !docForm.content.trim()) {
      message.warning('请填写标题、文件名和正文内容')
      return
    }
    setSavingDoc(true)
    try {
      if (editingId) {
        await knowledgeApi.update(editingId, docForm)
        message.success('文档已更新并重新分块索引')
      } else {
        await knowledgeApi.create(docForm)
        message.success('文档已创建并完成分块索引')
      }
      setEditorOpen(false)
      await loadDocuments()
    } catch (e) {
      message.error(apiErrorMessage(e, '保存文档失败'))
    } finally {
      setSavingDoc(false)
    }
  }

  const handleDeleteDoc = async (doc: RagDocumentItem) => {
    try {
      await knowledgeApi.remove(doc.id)
      message.success(`已删除「${doc.title}」`)
      if (scopeDocId === doc.id) setScopeDocId('all')
      await loadDocuments()
    } catch (e) {
      message.error(apiErrorMessage(e, '删除失败'))
    }
  }

  const openChunkInspector = async (doc: RagDocumentItem) => {
    setChunkDoc(doc)
    setChunks([])
    setLoadingChunks(true)
    try {
      const res = await ragApi.getChunks(doc.id)
      setChunks(res.data)
    } catch (e) {
      message.error(apiErrorMessage(e, '读取分块明细失败'))
    } finally {
      setLoadingChunks(false)
    }
  }

  const handleExecuteQuery = async (overrideQuestion?: string) => {
    const q = (overrideQuestion ?? question).trim()
    if (!q) {
      setQueryError('请输入要检索或提问的问题')
      return
    }
    if (overrideQuestion !== undefined) setQuestion(overrideQuestion)
    setQueryError('')
    setQuerying(true)
    try {
      const docFilter = scopeDocId === 'all' ? null : scopeDocId
      const payloadModel = buildModelPayload()
      if (panelMode === 'ask') {
        const res = await ragApi.ask({
          question: q,
          top_k: topK,
          document_id: docFilter,
          include_portfolio: includePortfolio,
          model: payloadModel,
        })
        setAskResult(res.data)
      } else {
        const res = await ragApi.search({
          question: q,
          top_k: topK,
          document_id: docFilter,
          model: payloadModel,
        })
        setSearchResult(res.data)
      }
    } catch (e) {
      setQueryError(apiErrorMessage(e, '检索或问答执行失败'))
    } finally {
      setQuerying(false)
    }
  }

  const filteredDocs = useMemo(() => {
    const kw = filterText.trim().toLowerCase()
    if (!kw) return kb.documents
    return kb.documents.filter(
      (d) =>
        d.title.toLowerCase().includes(kw) ||
        d.filename.toLowerCase().includes(kw) ||
        (d.preview || '').toLowerCase().includes(kw)
    )
  }, [kb.documents, filterText])

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {/* 顶部总览与快捷入口 */}
      <div
        className="surface-card"
        style={{
          padding: '16px 20px',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 12,
        }}
      >
        <div>
          <Space size={8} align="center">
            <BookOutlined style={{ fontSize: 18, color: 'var(--brand-primary)' }} />
            <span style={{ fontSize: 17, fontWeight: 700 }}>投研 RAG 知识库</span>
            {hasModelKey ? (
              <Tag color="green">
                AI 增强模式 ({modelCfg.chat_model || modelCfg.provider}
                {modelCfg.enable_embeddings ? ' + 向量语义' : ' + BM25'})
              </Tag>
            ) : (
              <Tag color="blue">零配置 BM25 + 金融词典模式</Tag>
            )}
          </Space>
          <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginTop: 4 }}>
            支持上传研报 PDF / Word / Markdown / TXT / CSV，自动按章节分块索引并实时同步云端与原服务器
          </div>
        </div>

        <Space wrap>
          <Button
            icon={<PieChartOutlined />}
            loading={archiving}
            onClick={() => void handleArchivePortfolio()}
          >
            归档当前持仓快照
          </Button>
          <Button icon={<FileAddOutlined />} onClick={() => openNewEditor()}>
            新建笔记
          </Button>
          <Button icon={<SettingOutlined />} onClick={() => setSettingsOpen(true)}>
            {hasModelKey ? '模型与向量设置' : '配置大模型 / 向量 Key'}
          </Button>
        </Space>
      </div>

      {/* KPI 统计 */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12 }}>
        <div className="kpi-card">
          <div className="kpi-label"><span>知识文档总数</span></div>
          <div className="kpi-value num-mono">{kb.stats.total_documents}</div>
          <div className="kpi-foot"><span>支持 PDF / DOCX / MD / CSV</span></div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label"><span>索引分块（Chunks）</span></div>
          <div className="kpi-value num-mono">{kb.stats.total_chunks}</div>
          <div className="kpi-foot"><span>按章节与页码保留精确行号</span></div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label"><span>知识库总字数</span></div>
          <div className="kpi-value num-mono">{kb.stats.total_chars.toLocaleString('zh-CN')}</div>
          <div className="kpi-foot"><span>自动分片持久化至 Firestore</span></div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label"><span>当前检索引擎</span></div>
          <div className="kpi-value" style={{ fontSize: 18 }}>
            {hasModelKey && modelCfg.enable_embeddings ? 'BM25 + 向量 RRF' : 'BM25 + 金融词典'}
          </div>
          <div className="kpi-foot">
            <span>{hasModelKey ? '支持 AI 深度合成与溯源引用' : '零 Key 可查原文证据，配 Key 升级 AI 问答'}</span>
          </div>
        </div>
      </div>

      {/* 双栏主工作区：左侧文档与上传，右侧 RAG 问答与检索调试 */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 420px), 1fr))',
          gap: 16,
          alignItems: 'start',
        }}
      >
        {/* 左侧：文档管理与多格式上传 */}
        <div className="surface-card" style={{ padding: '16px 18px' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, gap: 8, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 15, fontWeight: 600 }}>文档资料库</span>
            <Input
              allowClear
              size="small"
              prefix={<SearchOutlined />}
              placeholder="筛选文档标题或正文..."
              style={{ width: 200 }}
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
            />
          </div>

          <Upload.Dragger
            accept=".pdf,.docx,.md,.markdown,.txt,.csv,.json"
            multiple={false}
            showUploadList={false}
            disabled={uploading}
            beforeUpload={(file) => {
              void handleUploadFile(file)
              return false
            }}
            style={{ marginBottom: 14, padding: '8px 12px', background: 'var(--bg-elevated)' }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 10, padding: '4px 0' }}>
              <CloudUploadOutlined style={{ fontSize: 22, color: 'var(--brand-primary)' }} />
              <div style={{ textAlign: 'left' }}>
                <div style={{ fontWeight: 600, fontSize: 13 }}>
                  {uploading ? '正在提取文字并切分索引...' : '点击或拖拽上传研报 / 笔记文件'}
                </div>
                <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                  支持 PDF（保留页码）、Word (.docx)、Markdown、TXT、CSV、JSON，最大 8 MiB
                </div>
              </div>
            </div>
          </Upload.Dragger>

          {kb.documents.length === 0 && !loading && (
            <div style={{ marginBottom: 12 }}>
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="知识库还是空的，上传文档或选用下方模板快速体验" />
              <Space wrap style={{ width: '100%', justifyContent: 'center', marginTop: 8 }}>
                {STARTER_TEMPLATES.map((tpl) => (
                  <Button key={tpl.label} size="small" type="dashed" onClick={() => openNewEditor(tpl)}>
                    + {tpl.label}
                  </Button>
                ))}
              </Space>
            </div>
          )}

          <Space direction="vertical" size={10} style={{ width: '100%' }}>
            {filteredDocs.map((doc) => (
              <div
                key={doc.id}
                style={{
                  padding: '12px 14px',
                  borderRadius: 10,
                  border: '1px solid var(--border-subtle)',
                  background: 'var(--bg-elevated)',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <Space size={6} wrap>
                      {fileBadge(doc.filename)}
                      <span style={{ fontWeight: 600, fontSize: 13.5, wordBreak: 'break-word' }}>{doc.title}</span>
                    </Space>
                    <div style={{ fontSize: 11.5, color: 'var(--text-muted)', marginTop: 4 }} className="num-mono">
                      {doc.filename} · {doc.chunk_count} 分块 · {doc.char_count.toLocaleString('zh-CN')} 字
                    </div>
                  </div>
                  <Space size={2}>
                    <Tooltip title="查看分块切分明细">
                      <Button size="small" type="text" icon={<NodeIndexOutlined />} onClick={() => void openChunkInspector(doc)} />
                    </Tooltip>
                    <Tooltip title="查看或编辑原文">
                      <Button size="small" type="text" icon={<EditOutlined />} onClick={() => void openEditDoc(doc)} />
                    </Tooltip>
                    <Popconfirm
                      title={`删除「${doc.title}」？`}
                      description="删除后其所有索引分块也会一并移除。"
                      okText="删除"
                      cancelText="取消"
                      onConfirm={() => void handleDeleteDoc(doc)}
                    >
                      <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                    </Popconfirm>
                  </Space>
                </div>
                {doc.preview && (
                  <div
                    style={{
                      fontSize: 12,
                      color: 'var(--text-secondary)',
                      marginTop: 6,
                      lineHeight: 1.5,
                      display: '-webkit-box',
                      WebkitLineClamp: 2,
                      WebkitBoxOrient: 'vertical',
                      overflow: 'hidden',
                    }}
                  >
                    {doc.preview}
                  </div>
                )}
              </div>
            ))}
          </Space>

          {kb.documents.length > 0 && (
            <div style={{ marginTop: 12, display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
              <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>内置模板：</span>
              {STARTER_TEMPLATES.map((tpl) => (
                <Button key={tpl.label} size="small" type="dashed" onClick={() => openNewEditor(tpl)}>
                  + {tpl.label}
                </Button>
              ))}
            </div>
          )}
        </div>

        {/* 右侧：RAG 溯源问答与混合检索调试 */}
        <div className="surface-card" style={{ padding: '16px 18px' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, gap: 8, flexWrap: 'wrap' }}>
            <Segmented
              value={panelMode}
              onChange={(v) => setPanelMode(v as 'ask' | 'search')}
              options={[
                { label: 'RAG 溯源问答', value: 'ask' },
                { label: '混合检索调试', value: 'search' },
              ]}
            />
            <Space size={8} wrap>
              <Select
                size="small"
                style={{ width: 165 }}
                value={scopeDocId}
                onChange={setScopeDocId}
                options={[
                  { value: 'all', label: `全部文档 (${kb.documents.length})` },
                  ...kb.documents.map((d) => ({ value: d.id, label: d.title })),
                ]}
              />
              <Select
                size="small"
                style={{ width: 88 }}
                value={topK}
                onChange={setTopK}
                options={[
                  { value: 3, label: 'Top 3' },
                  { value: 5, label: 'Top 5' },
                  { value: 8, label: 'Top 8' },
                  { value: 12, label: 'Top 12' },
                ]}
              />
            </Space>
          </div>

          {panelMode === 'ask' && (
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                padding: '8px 12px',
                borderRadius: 8,
                background: 'var(--bg-elevated)',
                border: '1px solid var(--border-subtle)',
                marginBottom: 10,
                gap: 8,
                flexWrap: 'wrap',
              }}
            >
              <Space size={8}>
                <Switch size="small" checked={includePortfolio} onChange={setIncludePortfolio} />
                <span style={{ fontSize: 12.5, fontWeight: 500 }}>结合当前实时持仓联动分析</span>
              </Space>
              <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                开启后可对照知识库纪律核查现仓位
              </span>
            </div>
          )}

          <Space.Compact style={{ width: '100%', marginBottom: 10 }}>
            <Input
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onPressEnter={() => void handleExecuteQuery()}
              placeholder={
                panelMode === 'ask'
                  ? '基于知识库提问（如：对照投资纪律，我的持仓有没有超仓风险？）'
                  : '输入关键词或自然语言，查看 BM25 + 语义召回得分与命中片段'
              }
            />
            <Button
              type="primary"
              icon={panelMode === 'ask' ? <SendOutlined /> : <SearchOutlined />}
              loading={querying}
              onClick={() => void handleExecuteQuery()}
            >
              {panelMode === 'ask' ? '提问' : '检索'}
            </Button>
          </Space.Compact>

          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 14 }}>
            {QUICK_QUESTIONS.map((q) => (
              <Button
                key={q}
                size="small"
                type="dashed"
                style={{ fontSize: 12, maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis' }}
                onClick={() => void handleExecuteQuery(q)}
              >
                {q}
              </Button>
            ))}
          </div>

          {queryError && <Alert type="error" showIcon message={queryError} style={{ marginBottom: 12 }} />}

          {/* Tab 1: RAG 问答结果 */}
          {panelMode === 'ask' && askResult && (
            <Space direction="vertical" size={12} style={{ width: '100%' }}>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                <Tag color={askResult.mode === 'llm' ? 'green' : 'blue'}>
                  {askResult.mode === 'llm' ? 'AI 深度合成' : '零 Key 证据摘录'}
                </Tag>
                <Tag>{askResult.strategy === 'hybrid_bm25_vector' ? 'BM25 + 向量 RRF' : 'BM25 关键词检索'}</Tag>
                {askResult.portfolio_attached && <Tag color="orange">已联动实时持仓</Tag>}
                <span className="num-mono" style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                  {askResult.latency_ms} ms
                </span>
              </div>

              {askResult.warnings.length > 0 && (
                <Alert type="warning" showIcon message={askResult.warnings.join(' ')} />
              )}

              <div
                style={{
                  padding: '14px 16px',
                  borderRadius: 10,
                  background: 'var(--bg-elevated)',
                  border: '1px solid var(--border-subtle)',
                  whiteSpace: 'pre-wrap',
                  lineHeight: 1.7,
                  fontSize: 13.5,
                }}
              >
                {askResult.answer}
              </div>

              {askResult.citations.length > 0 && (
                <div>
                  <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--text-secondary)', marginBottom: 8 }}>
                    引用原文出处（{askResult.citations.length} 条）
                  </div>
                  <Space direction="vertical" size={8} style={{ width: '100%' }}>
                    {askResult.citations.map((c) => (
                      <div
                        key={`${c.id}-${c.document_id}-${c.start_line}`}
                        style={{
                          padding: '10px 12px',
                          borderRadius: 8,
                          border: '1px solid var(--border-subtle)',
                          background: 'var(--bg-surface)',
                        }}
                      >
                        <Space size={6} wrap style={{ marginBottom: 4 }}>
                          <Tag color="blue" style={{ margin: 0 }}>[{c.id}]</Tag>
                          <FileTextOutlined style={{ color: 'var(--text-muted)' }} />
                          <span style={{ fontWeight: 600, fontSize: 12.5 }}>{c.title}</span>
                          {c.heading && <Tag style={{ margin: 0, fontSize: 11 }}>{c.heading}</Tag>}
                          <span className="num-mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                            L{c.start_line}–L{c.end_line}
                          </span>
                        </Space>
                        <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', whiteSpace: 'pre-wrap', lineHeight: 1.55 }}>
                          {c.excerpt}
                        </div>
                      </div>
                    ))}
                  </Space>
                </div>
              )}
            </Space>
          )}

          {/* Tab 2: 混合检索调试结果 */}
          {panelMode === 'search' && searchResult && (
            <Space direction="vertical" size={10} style={{ width: '100%' }}>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <Tag color="blue">
                  策略：{searchResult.strategy === 'hybrid_bm25_vector' ? 'BM25 + 向量 RRF' : 'BM25 + 金融词典'}
                </Tag>
                <span className="num-mono" style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                  扫描 {searchResult.total_chunks} 分块 · 命中 {searchResult.hits.length} 条 · {searchResult.latency_ms} ms
                </span>
              </div>
              {searchResult.warnings.length > 0 && (
                <Alert type="warning" showIcon message={searchResult.warnings.join(' ')} />
              )}
              {searchResult.hits.length === 0 ? (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="未命中匹配分块，可尝试更换关键词或开启向量语义检索" />
              ) : (
                searchResult.hits.map((hit) => (
                  <div
                    key={hit.chunk_id}
                    style={{
                      padding: '12px 14px',
                      borderRadius: 10,
                      border: '1px solid var(--border-subtle)',
                      background: 'var(--bg-elevated)',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <Space size={6} wrap>
                        <Tag color="blue" style={{ margin: 0 }}>#{hit.id}</Tag>
                        <span style={{ fontWeight: 600, fontSize: 13 }}>{hit.title}</span>
                        {hit.heading && <Tag style={{ margin: 0, fontSize: 11 }}>{hit.heading}</Tag>}
                        <span className="num-mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                          L{hit.start_line}–L{hit.end_line}
                        </span>
                      </Space>
                      <Space size={10}>
                        <span className="num-mono" style={{ fontSize: 11.5, color: 'var(--text-secondary)' }}>
                          BM25 {(hit.lexical_score * 100).toFixed(0)}%
                        </span>
                        {hit.semantic_score != null && (
                          <span className="num-mono" style={{ fontSize: 11.5, color: '#059669' }}>
                            语义 {(hit.semantic_score * 100).toFixed(0)}%
                          </span>
                        )}
                      </Space>
                    </div>
                    <Progress
                      percent={Math.round(hit.combined_score * 100)}
                      size="small"
                      showInfo={false}
                      strokeColor="var(--brand-primary)"
                      style={{ margin: '6px 0' }}
                    />
                    {hit.matched_terms.length > 0 && (
                      <div style={{ marginBottom: 6 }}>
                        {hit.matched_terms.map((t) => (
                          <Tag key={t} style={{ fontSize: 11, marginBottom: 4 }}>{t}</Tag>
                        ))}
                      </div>
                    )}
                    <div style={{ fontSize: 12.5, color: 'var(--text-primary)', whiteSpace: 'pre-wrap', lineHeight: 1.55 }}>
                      {hit.excerpt}
                    </div>
                  </div>
                ))
              )}
            </Space>
          )}
        </div>
      </div>

      {/* 新建 / 编辑文档弹窗 */}
      <Modal
        open={editorOpen}
        onCancel={() => setEditorOpen(false)}
        onOk={() => void handleSaveDoc()}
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
                onChange={(e) => setDocForm({ ...docForm, title: e.target.value })}
              />
            </div>
            <div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>文件名（.md / .txt）</div>
              <Input
                maxLength={160}
                placeholder="策略笔记.md"
                value={docForm.filename}
                onChange={(e) => setDocForm({ ...docForm, filename: e.target.value })}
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
              onChange={(e) => setDocForm({ ...docForm, content: e.target.value })}
            />
          </div>
        </Space>
      </Modal>

      {/* 分块明细查看抽屉 */}
      <Drawer
        open={Boolean(chunkDoc)}
        onClose={() => setChunkDoc(null)}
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
        onCancel={() => setSettingsOpen(false)}
        footer={
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            {hasModelKey ? (
              <Button danger type="link" onClick={clearModelCfg}>清除本地 Key</Button>
            ) : <span />}
            <Button type="primary" onClick={() => setSettingsOpen(false)}>完成</Button>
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
            {Object.entries(MODEL_PRESETS).map(([key, item]) => (
              <Button
                key={key}
                size="small"
                onClick={() => saveModelCfg({ ...modelCfg, ...item.cfg })}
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
                onChange={(val) => saveModelCfg({ ...modelCfg, provider: val })}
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
                onChange={(e) => saveModelCfg({ ...modelCfg, api_key: e.target.value })}
              />
            </div>
            <div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>问答模型（Chat Model）</div>
              <Input
                placeholder={modelCfg.provider === 'gemini' ? 'gemini-2.5-flash' : 'qwen-plus / deepseek-chat / gpt-4o-mini'}
                value={modelCfg.chat_model}
                onChange={(e) => saveModelCfg({ ...modelCfg, chat_model: e.target.value })}
              />
            </div>
            <div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>向量模型（Embedding Model）</div>
              <Input
                disabled={!modelCfg.enable_embeddings}
                placeholder={modelCfg.provider === 'gemini' ? 'text-embedding-004' : 'text-embedding-v3 / text-embedding-3-small'}
                value={modelCfg.embedding_model}
                onChange={(e) => saveModelCfg({ ...modelCfg, embedding_model: e.target.value })}
              />
            </div>
          </div>

          {modelCfg.provider === 'openai_compatible' && (
            <div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>Chat Completions HTTPS 地址</div>
              <Input
                placeholder="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
                value={modelCfg.base_url}
                onChange={(e) => saveModelCfg({ ...modelCfg, base_url: e.target.value })}
              />
            </div>
          )}

          <Space size={8}>
            <Switch
              size="small"
              checked={modelCfg.enable_embeddings}
              onChange={(checked) => saveModelCfg({ ...modelCfg, enable_embeddings: checked })}
            />
            <span style={{ fontSize: 12.5 }}>启用向量语义混合检索（若所用服务商不支持 `/embeddings` 可关闭，自动保留 BM25）</span>
          </Space>
        </Space>
      </Modal>
    </Space>
  )
}
