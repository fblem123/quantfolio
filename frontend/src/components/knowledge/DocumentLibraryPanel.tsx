import { Button, Empty, Input, Popconfirm, Space, Tag, Tooltip, Upload } from 'antd'
import {
  CloudUploadOutlined,
  DeleteOutlined,
  EditOutlined,
  NodeIndexOutlined,
  SearchOutlined,
} from '@ant-design/icons'
import type { RagDocumentItem } from '../../api/types'
import { STARTER_TEMPLATES, type StarterTemplate } from './constants'

interface DocumentLibraryPanelProps {
  documents: RagDocumentItem[]
  filteredDocs: RagDocumentItem[]
  loading: boolean
  uploading: boolean
  filterText: string
  onFilterChange: (value: string) => void
  onUploadFile: (file: File) => void
  onOpenNewEditor: (template?: StarterTemplate) => void
  onInspectChunks: (doc: RagDocumentItem) => void
  onEditDoc: (doc: RagDocumentItem) => void
  onDeleteDoc: (doc: RagDocumentItem) => void
}

function fileBadge(filename: string) {
  const lower = filename.toLowerCase()
  if (lower.includes('.pdf')) return <Tag color="red">PDF</Tag>
  if (lower.includes('.docx')) return <Tag color="blue">Word</Tag>
  if (lower.includes('.csv')) return <Tag color="green">CSV</Tag>
  if (lower.includes('.json')) return <Tag color="purple">JSON</Tag>
  return <Tag color="default">MD/TXT</Tag>
}

export default function DocumentLibraryPanel({
  documents,
  filteredDocs,
  loading,
  uploading,
  filterText,
  onFilterChange,
  onUploadFile,
  onOpenNewEditor,
  onInspectChunks,
  onEditDoc,
  onDeleteDoc,
}: DocumentLibraryPanelProps) {
  return (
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
          onChange={(e) => onFilterChange(e.target.value)}
        />
      </div>

      <Upload.Dragger
        accept=".pdf,.docx,.md,.markdown,.txt,.csv,.json"
        multiple={false}
        showUploadList={false}
        disabled={uploading}
        beforeUpload={(file) => {
          onUploadFile(file)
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

      {documents.length === 0 && !loading && (
        <div style={{ marginBottom: 12 }}>
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="知识库还是空的，上传文档或选用下方模板快速体验" />
          <Space wrap style={{ width: '100%', justifyContent: 'center', marginTop: 8 }}>
            {STARTER_TEMPLATES.map((tpl) => (
              <Button key={tpl.label} size="small" type="dashed" onClick={() => onOpenNewEditor(tpl)}>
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
                  <Button size="small" type="text" icon={<NodeIndexOutlined />} onClick={() => onInspectChunks(doc)} />
                </Tooltip>
                <Tooltip title="查看或编辑原文">
                  <Button size="small" type="text" icon={<EditOutlined />} onClick={() => onEditDoc(doc)} />
                </Tooltip>
                <Popconfirm
                  title={`删除「${doc.title}」？`}
                  description="删除后其所有索引分块也会一并移除。"
                  okText="删除"
                  cancelText="取消"
                  onConfirm={() => onDeleteDoc(doc)}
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

      {documents.length > 0 && (
        <div style={{ marginTop: 12, display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
          <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>内置模板：</span>
          {STARTER_TEMPLATES.map((tpl) => (
            <Button key={tpl.label} size="small" type="dashed" onClick={() => onOpenNewEditor(tpl)}>
              + {tpl.label}
            </Button>
          ))}
        </div>
      )}
    </div>
  )
}
