import type { RagModelConfig, VisionModelConfig, VisionProvider } from '../api/types'

export const RAG_MODEL_STORAGE_KEY = 'qf_rag_model_v1'
export const VISION_STORAGE_KEY = 'qf_vision_config_v1'

export interface StoredRagModel {
  provider: VisionProvider
  api_key: string
  chat_model: string
  embedding_model: string
  base_url: string
  enable_embeddings: boolean
}

export interface StoredVision {
  provider: VisionProvider
  api_key: string
  model: string
  base_url: string
}

export const DEFAULT_RAG_MODEL: StoredRagModel = {
  provider: 'gemini',
  api_key: '',
  chat_model: 'gemini-2.5-flash',
  embedding_model: 'text-embedding-004',
  base_url: '',
  enable_embeddings: true,
}

export const DEFAULT_VISION_MODEL: StoredVision = {
  provider: 'gemini',
  api_key: '',
  model: 'gemini-2.5-flash',
  base_url: '',
}

export const RAG_MODEL_PRESETS: Record<string, { label: string; cfg: Omit<StoredRagModel, 'api_key'> }> = {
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

export const VISION_PRESETS: Record<string, { label: string; provider: VisionProvider; model: string; base_url: string }> = {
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

function normalizeProvider(value: unknown): VisionProvider {
  return value === 'openai_compatible' ? 'openai_compatible' : 'gemini'
}

export function loadStoredVision(): StoredVision {
  try {
    const raw = localStorage.getItem(VISION_STORAGE_KEY)
    if (!raw) return { ...DEFAULT_VISION_MODEL }
    const parsed = JSON.parse(raw) as Partial<StoredVision>
    return {
      provider: normalizeProvider(parsed.provider),
      api_key: typeof parsed.api_key === 'string' ? parsed.api_key : '',
      model: typeof parsed.model === 'string' ? parsed.model : DEFAULT_VISION_MODEL.model,
      base_url: typeof parsed.base_url === 'string' ? parsed.base_url : '',
    }
  } catch {
    return { ...DEFAULT_VISION_MODEL }
  }
}

export function saveStoredVision(next: StoredVision): void {
  try {
    localStorage.setItem(VISION_STORAGE_KEY, JSON.stringify(next))
  } catch {
    // ignore storage quota errors
  }
}

export function clearStoredVision(): StoredVision {
  try {
    localStorage.removeItem(VISION_STORAGE_KEY)
  } catch {
    // ignore storage errors
  }
  return { ...DEFAULT_VISION_MODEL }
}

export function buildVisionPayload(vision: StoredVision): VisionModelConfig | null {
  const apiKey = vision.api_key.trim()
  if (apiKey.length < 6) return null
  return {
    provider: vision.provider,
    api_key: apiKey,
    model: vision.model.trim() || undefined,
    base_url: vision.provider === 'openai_compatible' ? vision.base_url.trim() || undefined : undefined,
  }
}

export function loadStoredRagModel(): StoredRagModel {
  try {
    const raw = localStorage.getItem(RAG_MODEL_STORAGE_KEY)
    if (raw) {
      const p = JSON.parse(raw) as Partial<StoredRagModel>
      return {
        provider: normalizeProvider(p.provider),
        api_key: typeof p.api_key === 'string' ? p.api_key : '',
        chat_model: typeof p.chat_model === 'string' ? p.chat_model : DEFAULT_RAG_MODEL.chat_model,
        embedding_model: typeof p.embedding_model === 'string' ? p.embedding_model : DEFAULT_RAG_MODEL.embedding_model,
        base_url: typeof p.base_url === 'string' ? p.base_url : '',
        enable_embeddings: p.enable_embeddings !== false,
      }
    }
    // Reuse BYOK key from SmartSyncModal if user already saved one
    const fallback = loadStoredVision()
    if (fallback.api_key) {
      return {
        provider: fallback.provider,
        api_key: fallback.api_key,
        chat_model: fallback.model || (fallback.provider === 'openai_compatible' ? 'gpt-4o-mini' : 'gemini-2.5-flash'),
        embedding_model: fallback.provider === 'openai_compatible' ? 'text-embedding-3-small' : 'text-embedding-004',
        base_url: fallback.base_url,
        enable_embeddings: true,
      }
    }
  } catch {
    // ignore storage errors
  }
  return { ...DEFAULT_RAG_MODEL }
}

export function saveStoredRagModel(next: StoredRagModel): void {
  try {
    localStorage.setItem(RAG_MODEL_STORAGE_KEY, JSON.stringify(next))
  } catch {
    // ignore storage errors
  }
}

export function clearStoredRagModel(): StoredRagModel {
  try {
    localStorage.removeItem(RAG_MODEL_STORAGE_KEY)
  } catch {
    // ignore storage errors
  }
  return { ...DEFAULT_RAG_MODEL }
}

export function buildRagModelPayload(modelCfg: StoredRagModel): RagModelConfig | null {
  const apiKey = modelCfg.api_key.trim()
  if (apiKey.length < 6) return null
  return {
    provider: modelCfg.provider,
    api_key: apiKey,
    chat_model: modelCfg.chat_model.trim() || undefined,
    embedding_model: modelCfg.embedding_model.trim() || undefined,
    base_url: modelCfg.provider === 'openai_compatible' ? modelCfg.base_url.trim() || undefined : undefined,
    enable_embeddings:
      modelCfg.enable_embeddings && Boolean(modelCfg.embedding_model.trim() || modelCfg.provider === 'gemini'),
  }
}
