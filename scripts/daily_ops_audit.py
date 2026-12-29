#!/usr/bin/env python3
"""Daily semi-automated engineering & market ops audit for QuantFolio.

Runs:
1. Live HTTPS health, latency, and TLS certificate checks for Cloud Run & agentzc.online.
2. Live upstream market quote freshness check (A-share indices + sample stock/fund).
3. Automated backend syntax & regression test suites (in quantfolio-backend:latest if available).
4. Frontend TypeScript check & production bundle size audit.
5. Codebase static bug/optimization scan (bare excepts, TODO/FIXME, large files, git status).
6. Writes a daily Markdown + JSON report into reports/daily-audit-YYYY-MM-DD.md for human review.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
CN_TZ = timezone(timedelta(hours=8))

CLOUD_URL = os.environ.get("QF_CLOUD_URL", "https://quantfolio-desk.cloud.run").rstrip("/")
SERVER_URL = os.environ.get("QF_SERVER_URL", "https://agentzc.online").rstrip("/")
CLOUD_RUN_SERVICE = os.environ.get("QF_CLOUD_RUN_SERVICE", "quantfolio")
CLOUD_RUN_REGION = os.environ.get("QF_GCP_REGION", "us-west2")


def check_tls_days(host: str, port: int = 443) -> dict[str, Any]:
    ctx = ssl.create_default_context()
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=10) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                cert = ssock.getpeercert()
        not_after = cert.get("notAfter")
        exp = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        days_left = (exp - datetime.now(timezone.utc)).days
        return {"ok": days_left > 14, "days_left": days_left, "expires_utc": exp.isoformat(), "ms": int((time.perf_counter() - t0) * 1000)}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "ms": int((time.perf_counter() - t0) * 1000)}


def probe_http(url: str, expected_statuses: tuple[int, ...] = (200,)) -> dict[str, Any]:
    t0 = time.perf_counter()
    req = urllib.request.Request(url, headers={"User-Agent": "QuantFolio-DailyAudit/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read(2048).decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read(512).decode("utf-8", errors="replace")
    except Exception as exc:
        return {"ok": False, "url": url, "error": f"{type(exc).__name__}: {exc}", "ms": int((time.perf_counter() - t0) * 1000)}
    return {
        "ok": status in expected_statuses,
        "url": url,
        "status": status,
        "ms": int((time.perf_counter() - t0) * 1000),
        "snippet": body[:160].replace("\n", " "),
    }


def probe_live_market_sources() -> dict[str, Any]:
    """Check Tencent equity/index API and Eastmoney fund NAV API directly."""
    results: dict[str, Any] = {"ok": True, "details": {}}

    # 1. Tencent stock/index feed (sh000001, sz399001, sh600036)
    t0 = time.perf_counter()
    try:
        req = urllib.request.Request(
            "https://qt.gtimg.cn/q=sh000001,sz399001,sz399006,sh000300,sh600036",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            text = resp.read().decode("gbk", errors="replace")
        quotes = {}
        for line in text.splitlines():
            m = re.match(r'^v_([a-z]{2}\d{6})="(.*)";$', line.strip())
            if not m:
                continue
            parts = m.group(2).split("~")
            if len(parts) > 30:
                quotes[m.group(1)] = {"name": parts[1], "price": parts[3], "time": parts[30]}
        results["details"]["tencent_stocks"] = {
            "ok": len(quotes) >= 5,
            "count": len(quotes),
            "sample_time": next((q["time"] for q in quotes.values() if q.get("time")), None),
            "ms": int((time.perf_counter() - t0) * 1000),
        }
        if len(quotes) < 5:
            results["ok"] = False
    except Exception as exc:
        results["ok"] = False
        results["details"]["tencent_stocks"] = {"ok": False, "error": str(exc)}

    # 2. Tencent fund NAV feed (same upstream used by integrations/market/funds.py)
    t1 = time.perf_counter()
    try:
        req = urllib.request.Request(
            "https://qt.gtimg.cn/q=jj011144",
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.qq.com/"},
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            text = resp.read().decode("gbk", errors="replace")
        m = re.search(r'v_jj\w+="([^"]*)"', text)
        parts = m.group(1).split("~") if m else []
        nav = parts[5].strip() if len(parts) > 8 else None
        nav_date = parts[8].strip() if len(parts) > 8 else None
        results["details"]["tencent_fund"] = {
            "ok": bool(nav and nav_date),
            "code": "011144",
            "name": parts[1].strip() if len(parts) > 1 else None,
            "nav_date": nav_date,
            "nav": nav,
            "ms": int((time.perf_counter() - t1) * 1000),
        }
        if not (nav and nav_date):
            results["ok"] = False
    except Exception as exc:
        results["ok"] = False
        results["details"]["tencent_fund"] = {"ok": False, "error": str(exc)}

    return results


def run_backend_tests() -> dict[str, Any]:
    """Run backend AST syntax check and key regression suites via quantfolio-backend:latest."""
    img_check = subprocess.run(
        ["docker", "image", "inspect", "quantfolio-backend:latest"],
        capture_output=True, text=True, check=False,
    )
    if img_check.returncode != 0:
        return {"ok": False, "skipped": True, "detail": "quantfolio-backend:latest image not found locally"}

    ast_script = (
        "import ast, pathlib, sys\n"
        "bad = []\n"
        "for p in sorted(pathlib.Path('/repo/backend').rglob('*.py')):\n"
        "    try: ast.parse(p.read_text(encoding='utf-8'), filename=str(p))\n"
        "    except SyntaxError as e: bad.append(f'{p}: {e}')\n"
        "if bad: print('\\n'.join(bad)); sys.exit(1)\n"
        "print('AST_OK')\n"
    )
    suites = [
        ("ast_syntax", ["python3", "-c", ast_script]),
        ("automation_reconcile", ["python3", "/repo/tests/regression/automation_reconcile.py"]),
        ("rag_knowledge_v2", ["python3", "/repo/tests/regression/rag_knowledge_v2.py"]),
        ("core", ["python3", "/repo/tests/regression/core.py"]),
        ("asset_audit", ["python3", "/repo/tests/regression/asset_audit.py"]),
        ("model_providers", ["python3", "/repo/tests/regression/model_providers.py"]),
    ]
    out: dict[str, Any] = {"ok": True, "suites": []}
    for name, cmd in suites:
        t0 = time.perf_counter()
        full_cmd = [
            "docker", "run", "--rm", "-w", "/repo/backend",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", "PYTHONPATH=/repo/backend",
            "-v", f"{REPO_ROOT}:/repo:ro",
            "quantfolio-backend:latest",
            *cmd,
        ]
        proc = subprocess.run(full_cmd, capture_output=True, text=True, timeout=120, check=False)
        passed = proc.returncode == 0
        if not passed:
            out["ok"] = False
        tail = "\n".join((proc.stdout + "\n" + proc.stderr).strip().splitlines()[-6:])
        out["suites"].append({
            "name": name,
            "ok": passed,
            "ms": int((time.perf_counter() - t0) * 1000),
            "tail": tail,
        })
    return out


def run_frontend_audit() -> dict[str, Any]:
    fe_dir = REPO_ROOT / "frontend"
    t0 = time.perf_counter()
    tsc = subprocess.run(
        ["npx", "--no-install", "tsc", "--noEmit"],
        cwd=str(fe_dir), capture_output=True, text=True, timeout=120, check=False,
    )
    large_assets = []
    dist_assets = fe_dir / "dist" / "assets"
    if dist_assets.is_dir():
        for f in sorted(dist_assets.iterdir()):
            if f.is_file() and f.stat().st_size > 800 * 1024:
                large_assets.append({"file": f.name, "kb": round(f.stat().st_size / 1024, 1)})
    return {
        "ok": tsc.returncode == 0,
        "tsc_ms": int((time.perf_counter() - t0) * 1000),
        "tsc_errors": (tsc.stdout + tsc.stderr).strip()[:600] if tsc.returncode != 0 else "",
        "large_assets": large_assets,
    }


def scan_codebase_opportunities() -> dict[str, Any]:
    todos = []
    bare_excepts = []
    large_files = []

    for root in (REPO_ROOT / "backend", REPO_ROOT / "frontend" / "src"):
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            if not p.is_file() or p.suffix not in {".py", ".ts", ".tsx"}:
                continue
            rel = str(p.relative_to(REPO_ROOT))
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            if len(lines) > 550:
                large_files.append({"file": rel, "lines": len(lines)})
            for i, line in enumerate(lines, start=1):
                if re.search(r"\b(TODO|FIXME|HACK|XXX)\b", line):
                    todos.append(f"{rel}:{i}: {line.strip()[:100]}")
                if p.suffix == ".py" and re.match(r"^\s*except\s*:", line):
                    bare_excepts.append(f"{rel}:{i}")

    git_status = subprocess.run(
        ["git", "status", "--short"], cwd=str(REPO_ROOT), capture_output=True, text=True, check=False
    ).stdout.strip()

    return {
        "todos": todos[:20],
        "bare_excepts": bare_excepts[:20],
        "large_files": large_files[:15],
        "git_dirty_count": len(git_status.splitlines()) if git_status else 0,
    }


_DNS_ERROR_MARKERS = (
    "temporary failure in name resolution",
    "errno -3",
    "name or service not known",
    "nodename nor servname",
    "gaierror",
)


def _is_dns_resolution_error(error: Any) -> bool:
    if not error:
        return False
    lower = str(error).lower()
    return any(marker in lower for marker in _DNS_ERROR_MARKERS)


def detect_egress_block(
    endpoints: dict[str, dict[str, Any]],
    tls: dict[str, dict[str, Any]],
    market: dict[str, Any],
) -> dict[str, Any]:
    """Detect when all external probes fail simultaneously with local DNS resolution errors."""
    probes = [
        *endpoints.values(),
        *tls.values(),
        *market.get("details", {}).values(),
    ]
    blocked = bool(probes) and all(
        (not p.get("ok")) and _is_dns_resolution_error(p.get("error"))
        for p in probes
    )
    hosts: list[str] = []
    for candidate in (urlsplit(CLOUD_URL).hostname, urlsplit(SERVER_URL).hostname, "qt.gtimg.cn"):
        if candidate and candidate not in hosts:
            hosts.append(candidate)
    return {
        "blocked": blocked,
        "blocked_hosts": hosts if blocked else [],
        "reason": "All external probes failed with local DNS resolution error (Errno -3)" if blocked else "",
    }


def _detect_gcloud_project(env: dict[str, str]) -> str:
    explicit = os.environ.get("QF_GCP_PROJECT", "").strip()
    if explicit:
        return explicit
    try:
        proc = subprocess.run(
            ["gcloud", "config", "get-value", "project", "--quiet"],
            capture_output=True, text=True, timeout=10, check=False, env=env,
        )
    except Exception:
        return ""
    value = proc.stdout.strip()
    return "" if not value or value == "(unset)" else value


def probe_cloud_run_control_plane() -> dict[str, Any]:
    """Read-only Cloud Run health check via gcloud when direct HTTPS egress is blocked."""
    if not shutil.which("gcloud"):
        return {"checked": False, "ok": None, "reason": "gcloud CLI not found"}
    env = os.environ.copy()
    env["CLOUDSDK_CORE_INTERACTIVE_UX_STYLE"] = "OFF"
    project = _detect_gcloud_project(env)
    if not project:
        return {"checked": False, "ok": None, "reason": "gcloud project not configured"}

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [
                "gcloud", "run", "services", "describe", CLOUD_RUN_SERVICE,
                f"--project={project}",
                f"--billing-project={project}",
                f"--region={CLOUD_RUN_REGION}",
                "--format=json",
                "--quiet",
            ],
            capture_output=True, text=True, timeout=25, check=False, env=env,
        )
        ms = int((time.perf_counter() - t0) * 1000)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["gcloud describe failed"]
            return {"checked": True, "ok": False, "service": CLOUD_RUN_SERVICE, "region": CLOUD_RUN_REGION, "error": err[0][:240], "ms": ms}
        payload = json.loads(proc.stdout)
        status = payload.get("status", {})
        conditions = {
            c.get("type"): c.get("status")
            for c in status.get("conditions", [])
            if c.get("type")
        }
        ready = conditions.get("Ready") == "True"
        return {
            "checked": True,
            "ok": ready,
            "service": CLOUD_RUN_SERVICE,
            "region": CLOUD_RUN_REGION,
            "revision": status.get("latestReadyRevisionName"),
            "conditions": {
                k: conditions[k]
                for k in ("Ready", "ConfigurationsReady", "RoutesReady")
                if k in conditions
            },
            "ms": ms,
        }
    except Exception as exc:
        return {
            "checked": True,
            "ok": False,
            "service": CLOUD_RUN_SERVICE,
            "region": CLOUD_RUN_REGION,
            "error": f"{type(exc).__name__}: {exc}",
            "ms": int((time.perf_counter() - t0) * 1000),
        }


def build_recommendations(report: dict[str, Any]) -> list[dict[str, str]]:
    recs: list[dict[str, str]] = []
    egress = report.get("egress_block", {})
    if egress.get("blocked"):
        hosts = "、".join(egress.get("blocked_hosts", []))
        cp = report.get("cloud_run_control_plane", {})
        cp_note = (
            f"已自动降级通过 gcloud 控制面核验 Cloud Run（{cp.get('revision') or cp.get('service')}，Ready={cp.get('ok')}）。"
            if cp.get("checked")
            else "未能运行 gcloud 控制面核验。"
        )
        recs.append({
            "severity": "MEDIUM",
            "area": "沙箱出网受限 (NETWORK_EGRESS_BLOCKED)",
            "issue": f"当前运行环境无法解析外网 DNS（{hosts} 均返回 Errno -3），外网 HTTPS/TLS 与实时行情探测被跳过，非业务宕机。{cp_note}",
            "proposal": f"如需在定时任务中直接探测外网 HTTPS/TLS 与实时行情，请将 {hosts} 加入运行环境的 allowed_hosts（或在原服务器配置轻量外网探针）。",
        })
        if cp.get("checked") and not cp.get("ok"):
            recs.append({
                "severity": "HIGH",
                "area": "Cloud Run 控制面",
                "issue": f"Cloud Run 服务 {cp.get('service')} 控制面状态异常（{cp.get('error') or cp.get('conditions')}）",
                "proposal": "立即排查 Cloud Run 修订状态与配置变更。",
            })
    else:
        # Check endpoints
        for label, probe in report["endpoints"].items():
            if not probe.get("ok"):
                recs.append({
                    "severity": "HIGH",
                    "area": "线上可用性",
                    "issue": f"{label} 检测异常（status={probe.get('status')}, err={probe.get('error', '')}）",
                    "proposal": "优先排查对应服务状态与最近变更，确认恢复后再做其他迭代。",
                })
            elif probe.get("ms", 0) > 3000:
                recs.append({
                    "severity": "MEDIUM",
                    "area": "响应延迟",
                    "issue": f"{label} 响应耗时 {probe['ms']} ms（冷启动或上游慢查询）",
                    "proposal": "观察是否由 Cloud Run 缩容冷启动引起，或优化接口缓存。",
                })
        for host, tls in report["tls"].items():
            if not tls.get("ok"):
                recs.append({
                    "severity": "HIGH",
                    "area": "TLS 证书",
                    "issue": f"{host} 证书异常或即将过期（{tls}）",
                    "proposal": "检查 Caddy / Cloud Run 托管证书自动续期状态。",
                })
        if not report["market"].get("ok"):
            recs.append({
                "severity": "HIGH",
                "area": "行情源",
                "issue": f"上游行情探针异常：{json.dumps(report['market']['details'], ensure_ascii=False)}",
                "proposal": "检查腾讯/天天基金接口字段是否变化，必要时更新解析适配器。",
            })
    for suite in report["backend_tests"].get("suites", []):
        if not suite["ok"]:
            recs.append({
                "severity": "HIGH",
                "area": "回归测试失败",
                "issue": f"测试套件 {suite['name']} 未通过",
                "proposal": f"定位失败原因并修复后再发布：\n{suite['tail']}",
            })
    if not report["frontend"].get("ok"):
        recs.append({
            "severity": "HIGH",
            "area": "前端类型检查",
            "issue": "frontend TypeScript `tsc --noEmit` 存在编译错误",
            "proposal": "修复类型报错并重新打包 `frontend/dist`。",
        })
    if report["frontend"].get("large_assets"):
        files = ", ".join(f"{a['file']}({a['kb']}KB)" for a in report["frontend"]["large_assets"])
        recs.append({
            "severity": "LOW",
            "area": "前端体积优化",
            "issue": f"存在超过 800KB 的静态分包：{files}",
            "proposal": "可考虑对 ECharts/AntD 图表模块做进一步按需拆包，加快首屏加载。",
        })
    if report["code_scan"].get("bare_excepts"):
        recs.append({
            "severity": "LOW",
            "area": "代码健壮性",
            "issue": f"发现 {len(report['code_scan']['bare_excepts'])} 处裸 `except:`",
            "proposal": "替换为精确异常类型（如 `except Exception:` 或具体异常），避免吞掉系统信号。",
        })
    if report["code_scan"].get("large_files"):
        top = ", ".join(f"{f['file']}({f['lines']}行)" for f in report["code_scan"]["large_files"][:3])
        recs.append({
            "severity": "LOW",
            "area": "代码可维护性",
            "issue": f"以下文件超过 550 行：{top}",
            "proposal": "可按业务子模块拆分，降低单文件复杂度。",
        })
    return recs


def render_markdown(report: dict[str, Any]) -> str:
    egress_blocked = bool(report.get("egress_block", {}).get("blocked"))
    lines = [
        f"# QuantFolio 每日半自动化巡检报告（{report['date_cn']}）",
        "",
        f"- 巡检时间（北京时间）：`{report['generated_at_cn']}`",
        f"- 总体状态：**{report['overall_status']}**",
        "",
        "## 1. 线上服务与 TLS 证书",
        "| 目标 | 状态 | HTTP / 详情 | 耗时 |",
        "| --- | --- | --- | --- |",
    ]
    for name, p in report["endpoints"].items():
        if p["ok"]:
            st = "PASS"
        elif egress_blocked and _is_dns_resolution_error(p.get("error")):
            st = "BLOCKED (DNS)"
        else:
            st = "FAIL"
        info = f"HTTP {p.get('status')}" if "status" in p else p.get("error", "")
        lines.append(f"| {name} | {st} | {info} | {p.get('ms', '-')} ms |")
    for host, tls in report["tls"].items():
        if tls["ok"]:
            st = "PASS"
        elif egress_blocked and _is_dns_resolution_error(tls.get("error")):
            st = "BLOCKED (DNS)"
        else:
            st = "FAIL"
        info = f"剩余 {tls['days_left']} 天" if "days_left" in tls else tls.get("error", "")
        lines.append(f"| TLS `{host}` | {st} | {info} | {tls.get('ms', '-')} ms |")

    cp = report.get("cloud_run_control_plane", {})
    if cp.get("checked"):
        st = "PASS" if cp.get("ok") else "FAIL"
        if cp.get("ok"):
            conds = ", ".join(f"{k}={v}" for k, v in cp.get("conditions", {}).items())
            info = f"revision `{cp.get('revision')}` ({conds})"
        else:
            info = str(cp.get("error") or cp.get("conditions") or "unhealthy")
        lines.append(f"| Cloud Run 控制面 (`gcloud`) | {st} | {info} | {cp.get('ms', '-')} ms |")

    lines.extend(["", "## 2. 行情源实时新鲜度"])
    for k, v in report["market"]["details"].items():
        if v.get("ok"):
            st = "PASS"
        elif egress_blocked and _is_dns_resolution_error(v.get("error")):
            st = "BLOCKED (DNS)"
        else:
            st = "FAIL"
        lines.append(f"- `{k}`: `{st}` — `{json.dumps(v, ensure_ascii=False)}`")

    lines.extend(["", "## 3. 自动化回归测试与前端类型检查"])
    for s in report["backend_tests"].get("suites", []):
        lines.append(f"- 后端 `{s['name']}`: **{'PASS' if s['ok'] else 'FAIL'}** ({s['ms']} ms)")
    fe = report["frontend"]
    lines.append(f"- 前端 `tsc --noEmit`: **{'PASS' if fe['ok'] else 'FAIL'}** ({fe['tsc_ms']} ms)")

    lines.extend(["", "## 4. 发现的问题与半自动迭代建议（等你确认后再改动）"])
    if not report["recommendations"]:
        lines.append("- 本次巡检未发现故障或高优待修复项，系统运行健康。")
    else:
        for idx, rec in enumerate(report["recommendations"], start=1):
            lines.append(f"{idx}. **[{rec['severity']}] {rec['area']}** — {rec['issue']}")
            lines.append(f"   - 建议方案：{rec['proposal']}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run QuantFolio daily ops & engineering audit")
    parser.add_argument("--skip-tests", action="store_true", help="Skip Docker backend tests and tsc")
    parser.add_argument("--output-dir", default=str(REPO_ROOT / "reports"))
    args = parser.parse_args()

    now_cn = datetime.now(CN_TZ)
    date_cn = now_cn.strftime("%Y-%m-%d")

    endpoints = {
        "Cloud Run /health": probe_http(f"{CLOUD_URL}/health", (200,)),
        "Cloud Run /ready": probe_http(f"{CLOUD_URL}/ready", (200,)),
        "Cloud Run / (首页)": probe_http(f"{CLOUD_URL}/", (200,)),
        "Cloud Run /api/workspace/sync/export (鉴权保护)": probe_http(f"{CLOUD_URL}/api/workspace/sync/export", (401,)),
        "原服务器 agentzc.online /": probe_http(f"{SERVER_URL}/", (200, 301, 302, 401, 403)),
        "原服务器 agentzc.online /health (网关保护)": probe_http(f"{SERVER_URL}/health", (200, 401, 403)),
    }
    cloud_host = urlsplit(CLOUD_URL).hostname or "quantfolio-desk.cloud.run"
    server_host = urlsplit(SERVER_URL).hostname or "agentzc.online"
    tls = {
        cloud_host: check_tls_days(cloud_host),
        server_host: check_tls_days(server_host),
    }
    market = probe_live_market_sources()
    egress_block = detect_egress_block(endpoints, tls, market)
    cloud_run_cp = probe_cloud_run_control_plane() if egress_block["blocked"] else {"checked": False, "ok": None}
    backend_tests = {"ok": True, "suites": []} if args.skip_tests else run_backend_tests()
    frontend = {"ok": True, "tsc_ms": 0, "tsc_errors": "", "large_assets": []} if args.skip_tests else run_frontend_audit()
    code_scan = scan_codebase_opportunities()

    report: dict[str, Any] = {
        "date_cn": date_cn,
        "generated_at_cn": now_cn.isoformat(timespec="seconds"),
        "endpoints": endpoints,
        "tls": tls,
        "market": market,
        "egress_block": egress_block,
        "cloud_run_control_plane": cloud_run_cp,
        "backend_tests": backend_tests,
        "frontend": frontend,
        "code_scan": code_scan,
    }
    recs = build_recommendations(report)
    report["recommendations"] = recs
    has_high = any(r["severity"] == "HIGH" for r in recs)
    has_med = any(r["severity"] == "MEDIUM" for r in recs)
    report["overall_status"] = "需要处理 (HIGH)" if has_high else ("存在关注项 (MEDIUM)" if has_med else "健康 (HEALTHY)")

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_text = render_markdown(report)
    md_path = out_dir / f"daily-audit-{date_cn}.md"
    json_path = out_dir / f"daily-audit-{date_cn}.json"
    md_path.write_text(md_text, encoding="utf-8")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(md_text)
    print(f"[REPORT] Saved to {md_path}")
    return 1 if has_high else 0


if __name__ == "__main__":
    sys.exit(main())
