"""DeepSeek 联网检索（Search）与网页抓取（Fetch）。

接口约定（参考 https://api-docs.deepseek.com/zh-cn/guides/search/ 及项目 IAISWDaily 的实现）：
  POST {DEEPSEEK_BASE_URL}/v1/tools/search   {"query","count","need_content"?,"ori_question"?} → {"results":[...]}
  POST {DEEPSEEK_BASE_URL}/v1/tools/fetch    {"url"}                                          → {"title","content"}
  鉴权：Authorization: Bearer <DEEPSEEK_API_KEY>

安全边界：
  - 只允许 http/https 且不得指向内网/本机地址（防 SSRF；URL 来自检索结果或用户输入）
  - 联网结果一律标注为“联网参考”，不进入辨证打分；仅作为补充材料展示给学习者
  - 失败（超时/429/5xx/无密钥）静默降级为空结果，不影响主流程
"""
from __future__ import annotations

import ipaddress
import logging
import re
import socket
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from ..config import get_settings
from ..models import Evidence

log = logging.getLogger("tcmagent.web")

MAX_QUERY_CHARS = 128
MAX_URL_CHARS = 8192
MAX_CONTENT_CHARS = 3000
# 中医学习相关的权威站点提示（写进 query 以提升结果质量；site: 语法由 DeepSeek 搜索支持）
_TRUSTED_HINT = ""


def _base() -> str:
    return get_settings().llm_base_url.rstrip("/")


def _headers() -> dict[str, str]:
    return {"Content-Type": "application/json", "Authorization": f"Bearer {get_settings().llm_api_key}"}


def _post(path: str, payload: dict[str, Any], timeout: float, retries: int) -> dict[str, Any]:
    url = _base() + path
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            r = httpx.post(url, json=payload, headers=_headers(), timeout=timeout)
            if r.status_code in (408, 429) or r.status_code >= 500:
                raise httpx.HTTPStatusError(f"{r.status_code}", request=r.request, response=r)
            r.raise_for_status()
            return r.json() if r.content else {}
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last = e
        except httpx.HTTPStatusError as e:
            last = e
            if e.response.status_code not in (408, 429) and e.response.status_code < 500:
                break           # 其它 4xx 不重试
        if attempt < retries:
            time.sleep(0.6 * (attempt + 1))
    raise RuntimeError(f"DeepSeek {path} 失败：{last}")


# ---------------------------------------------------------------- SSRF 防护
def is_safe_url(url: str) -> bool:
    if not url or len(url) > MAX_URL_CHARS or not re.match(r"^https?://[^/\s]+", url, re.I):
        return False
    host = urlparse(url).hostname or ""
    if not host or host.lower() in {"localhost"} or host.endswith((".local", ".internal")):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False
    return True


# ---------------------------------------------------------------- Search / Fetch
def web_search(query: str, count: int | None = None, ori_question: str = "") -> list[dict[str, Any]]:
    s = get_settings()
    if not s.web_search_active:
        return []
    q = " ".join(query.split())
    q = "".join(list(q)[:MAX_QUERY_CHARS])
    if not q:
        return []
    body: dict[str, Any] = {"query": q, "count": max(1, min(int(count or s.web_search_count), 50))}
    if s.web_search_need_content:
        body["need_content"] = True
    if ori_question:
        oq = ori_question.strip()
        if 0 < len(oq) <= MAX_QUERY_CHARS:
            body["ori_question"] = oq
    try:
        data = _post("/v1/tools/search", body, s.web_search_timeout, s.web_search_retries)
    except Exception as e:  # noqa: BLE001
        log.warning("web_search 降级为空：%s", e)
        return []
    res = data.get("results")
    return res if isinstance(res, list) else []


def web_fetch(url: str) -> dict[str, str]:
    s = get_settings()
    if not s.web_fetch_active:
        return {"title": "", "content": ""}
    if not is_safe_url(url):
        log.warning("web_fetch 拒绝不安全 URL：%s", url[:120])
        return {"title": "", "content": ""}
    try:
        data = _post("/v1/tools/fetch", {"url": url}, s.web_fetch_timeout, s.web_fetch_retries)
    except Exception as e:  # noqa: BLE001
        log.warning("web_fetch 降级为空：%s", e)
        return {"title": "", "content": ""}
    return {"title": str(data.get("title") or ""), "content": str(data.get("content") or "")}


def _pick(d: dict[str, Any], *keys: str) -> str:
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _clean(text: str) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)          # 图片
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)      # 链接保留文字
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", text).strip()


def search_evidence(query: str, ori_question: str = "") -> list[Evidence]:
    """联网检索 → Evidence 列表。摘要过短的前 N 条再用 Fetch 抓正文补充。"""
    s = get_settings()
    results = web_search(query, ori_question=ori_question)
    items: list[dict[str, str]] = []
    for r in results:
        url = _pick(r, "url", "link")
        if not url or not is_safe_url(url):
            continue
        items.append({
            "title": _clean(_pick(r, "title", "name")),
            "url": url,
            "snippet": _clean(_pick(r, "content", "snippet", "summary", "description", "text")),
            "site": _pick(r, "site_name", "source", "siteName") or (urlparse(url).hostname or ""),
        })
    fetched = 0
    for it in items:
        if fetched >= s.web_fetch_limit or not s.web_fetch_active:
            break
        if len(it["snippet"]) >= s.web_fetch_min_snippet:
            continue
        page = web_fetch(it["url"])
        if page["content"]:
            it["snippet"] = _clean(page["content"])[:MAX_CONTENT_CHARS]
            it["title"] = it["title"] or _clean(page["title"])
            fetched += 1
    out: list[Evidence] = []
    for it in items:
        if not it["snippet"]:
            continue
        out.append(Evidence(kind="web", source=it["site"] or "联网", title=it["title"], ref=it["url"],
                            text=f"【联网参考·{it['site']}】{it['snippet'][:600]}", score=0.0))
    return out
