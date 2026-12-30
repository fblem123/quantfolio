import { useCallback, useEffect, useMemo, useState } from 'react'
import { Button, Space, Tag, message } from 'antd'
import { BookOutlined, FileAddOutlined, PieChartOutlined, SettingOutlined } from '@ant-design/icons'
import { apiErrorMessage, knowledgeApi, ragApi } from '../api/client'
import type {
  RagAskResponse,
  RagChunkItem,
  RagDocumentItem,
  RagDocumentsResponse,
  RagSearchResponse,
} from '../api/types'
import { type StarterTemplate } from '../components/knowledge/constants'
import DocumentLibraryPanel from '../components/knowledge/DocumentLibraryPanel'
import KnowledgeModals, { type DocFormState } from '../components/knowledge/KnowledgeModals'
import RagQueryPanel from '../components/knowledge/RagQueryPanel'
import {
  buildRagModelPayload,
  clearStoredRagModel,
  loadStoredRagModel,
  saveStoredRagModel,
  type StoredRagModel,
} from '../utils/byokModelStorage'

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
  const [docForm, setDocForm] = useState<DocFormState>({ title: '', filename: '', content: '' })
  const [savingDoc, setSavingDoc] = useState(false)

  // Chunk Inspector Drawer
  const [chunkDoc, setChunkDoc] = useState<RagDocumentItem | null>(null)
  const [chunks, setChunks] = useState<RagChunkItem[]>([])
  const [loadingChunks, setLoadingChunks] = useState(false)

  // BYOK Model Settings Modal
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [modelCfg, setModelCfg] = useState<StoredRagModel>(() => loadStoredRagModel())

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

  const handleSaveModelCfg = (next: StoredRagModel) => {
    setModelCfg(next)
    saveStoredRagModel(next)
  }

  const handleClearModelCfg = () => {
    setModelCfg(clearStoredRagModel())
    message.info('已清除本地保存的模型 Key')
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

  const openNewEditor = (template?: StarterTemplate) => {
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
      const payloadModel = buildRagModelPayload(modelCfg)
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
        <DocumentLibraryPanel
          documents={kb.documents}
          filteredDocs={filteredDocs}
          loading={loading}
          uploading={uploading}
          filterText={filterText}
          onFilterChange={setFilterText}
          onUploadFile={(file) => void handleUploadFile(file)}
          onOpenNewEditor={openNewEditor}
          onInspectChunks={(doc) => void openChunkInspector(doc)}
          onEditDoc={(doc) => void openEditDoc(doc)}
          onDeleteDoc={(doc) => void handleDeleteDoc(doc)}
        />

        <RagQueryPanel
          documents={kb.documents}
          panelMode={panelMode}
          onPanelModeChange={setPanelMode}
          scopeDocId={scopeDocId}
          onScopeDocIdChange={setScopeDocId}
          topK={topK}
          onTopKChange={setTopK}
          includePortfolio={includePortfolio}
          onIncludePortfolioChange={setIncludePortfolio}
          question={question}
          onQuestionChange={setQuestion}
          querying={querying}
          queryError={queryError}
          askResult={askResult}
          searchResult={searchResult}
          onExecuteQuery={(q) => void handleExecuteQuery(q)}
        />
      </div>

      <KnowledgeModals
        editorOpen={editorOpen}
        editingId={editingId}
        docForm={docForm}
        savingDoc={savingDoc}
        onEditorClose={() => setEditorOpen(false)}
        onDocFormChange={setDocForm}
        onSaveDoc={() => void handleSaveDoc()}
        chunkDoc={chunkDoc}
        chunks={chunks}
        loadingChunks={loadingChunks}
        onChunkDrawerClose={() => setChunkDoc(null)}
        settingsOpen={settingsOpen}
        modelCfg={modelCfg}
        hasModelKey={hasModelKey}
        onSettingsClose={() => setSettingsOpen(false)}
        onSaveModelCfg={handleSaveModelCfg}
        onClearModelCfg={handleClearModelCfg}
      />
    </Space>
  )
}
