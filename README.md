# QuantFolio

前后端分离的个人股票与公募基金智能投研与资产组合工作台，支持实时行情估值、组合归因、前复权蜡烛 K 线与量价诊断、多因子量化选股、交易台账联动、AI 投研问答（含本地 RAG 资料库）以及只读 MCP 工具接入。

## 核心功能

- **持仓总览**：实时计算组合净资产、当日盈亏与累计收益率，内置重仓结构环形图与个股/基金盈亏贡献分布图，支持 UTF-8 / GBK CSV 导入导出，以及股票/基金收益依据登记。
- **自选观察与深度诊断**：支持 6 位代码或拼音简称检索沪深北股票、ETF 与场外基金；内置前复权蜡烛日 K 线 + MA5/10/20 + 成交量副图及多维量化评分诊断。
- **量化选股**：支持综合评分（`quality`）、估值优先（`value`）、动量优先（`momentum`）多算法切换，集成东方财富实时因子与腾讯核心股票池高可用降级，支持自定义策略预设持久化。
- **交易流水**：记录买入、卖出、现金分红台账，支持幂等防重、撤销回滚事件审计，以及一键同步佣金税费与分红摊薄至持仓成本。
- **AI 小助手 & RAG 资料问答**：支持 OpenAI Chat Completions / Responses API 与 DeepSeek 官方接口，SSE 流式输出；支持导入 Markdown/纯文本资料（每份最多 64,000 字符），关键词 + 本地中文向量混合召回并附带行号原文引用快照。
- **独立行情采集微服务（可选）**：基于 FastAPI + Celery + RedBeat + Redis + PostgreSQL，将外部行情抓取与主业务解耦，支持 `legacy` / `shadow` / `service` 灰度切换与故障降级。
- **只读 MCP 集成**：支持为当前工作台签发只读 MCP 令牌，供桌面/IDE Agent 查询仓位排行、缺失行情与行业汇总。

## 目录结构

```text
├── backend/              # FastAPI 核心业务后端（features / integrations / services / shared）
├── frontend/             # React 18 + TypeScript + Vite + Ant Design + ECharts 前端
├── collector/            # 独立行情采集与缓存微服务（FastAPI + Celery + RedBeat）
├── integrations/mcp/     # stdio MCP 只读服务端
├── deploy/               # 生产发布、Caddy 网关、静态资源校验与工作台鉴权脚本
├── scripts/              # 账本审计（audit_ledger.py）与备份校验（verify_backup.py）
├── tests/regression/     # 后端回归、RAG 评测、行情契约与 v30 回滚兼容性测试
├── docker-compose.yml    # 本地 / 单机前后端编排
└── compose.market.yml    # 独立行情微服务编排（含 Redis Cache / Queue 与 Celery）
```

## 本地开发

需要 Python 3.11+、Node.js 20+ 和 npm。

### 1. 启动后端（端口 8000）

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000 --no-access-log
```

Windows PowerShell：

```powershell
python -m venv .venv
.venv\Scripts\pip install -r backend/requirements.txt
.venv\Scripts\uvicorn main:app --app-dir backend --reload --reload-dir backend --host 127.0.0.1 --port 8000 --no-access-log
```

### 2. 启动前端（端口 5173）

```bash
npm --prefix frontend ci
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173
```

访问 `http://127.0.0.1:5173/`（Swagger API 文档：`http://127.0.0.1:8000/docs`）。

## Docker 一键运行

```bash
docker compose config --quiet
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/ready
```

部署后访问 `http://127.0.0.1:3000`。

## 关键环境变量

完整配置项见 [.env.example](.env.example) 与 [.env.observability.example](.env.observability.example)：

- **数据库与工作台隔离**：`DATABASE_URL`（默认 SQLite；生产推荐 PostgreSQL 16）、`WORKSPACE_ISOLATION`、`AI_SESSION_SECURE`
- **AI 模型**：`AI_MODEL_PROVIDER`、`AI_MODEL_URL`、`AI_MODEL_NAME`、`AI_MODEL_API_KEY`、`AI_MODEL_TIMEOUT`、`AI_MODEL_CONCURRENCY`
- **邮箱验证码（SMTP）**：`WORKSPACE_SMTP_HOST`、`WORKSPACE_SMTP_PORT`、`WORKSPACE_SMTP_USER`、`WORKSPACE_SMTP_PASSWORD`、`WORKSPACE_SMTP_FROM`、`WORKSPACE_SMTP_SECURITY`（`ssl` / `starttls`）
- **行情微服务切换**：`MARKET_READ_MODE`（`legacy` / `shadow` / `service`）、`MARKET_SERVICE_URL`、`MARKET_INTERNAL_TOKEN_FILE`
- **预算与可观测性**：`OBS_DATABASE_URL`、`OBS_METRICS_TOKEN`、`MODEL_DAILY_LIMIT_MICRO_USD`、`LANGFUSE_*`

> 注：为保持线上生产环境兼容，部分内部部署环境变量与容器前缀继续沿用原有 `TZAGENT_*` 命名。

## MCP 工具接入

1. 登录后在「AI 小助手」签发当前工作台的只读 MCP 令牌。
2. 安装依赖：
   ```bash
   python3 -m venv .venv-mcp
   .venv-mcp/bin/pip install -r integrations/mcp/requirements.txt
   ```
3. 在客户端配置 stdio MCP 服务，启动命令为 `.venv-mcp` 下的 Python 绝对路径，参数为 `integrations/mcp/server.py`，并通过环境变量传入 `TZAGENT_MCP_TOKEN`（自部署时同时配置 `TZAGENT_URL`）。

## 回归测试与校验

```bash
# 前端类型检查与生产构建
npm --prefix frontend run typecheck
npm --prefix frontend run build

# 后端核心回归套件（需 Docker 启动临时 PostgreSQL 16）
bash tests/regression/run.sh

# 行情微服务单测、批处理契约与 v30 回滚兼容性校验
PYTHONPATH=collector:collector/backend:backend:. python -m unittest collector.market_service.test_market_data -v
PYTHONPATH=backend:. python tests/regression/market_batch_contract.py
python tests/regression/v30_compat.py
```
