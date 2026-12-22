"""AEO (AI Answer Engine Optimization) & Structured Visibility Audit.

Inspects a public HTTPS business URL for answer-first readiness, Schema.org JSON-LD
(``LocalBusiness``, ``Organization``, ``FAQPage``), FAQ headings, meta description,
and generates the 4-engine citation probe matrix matching Jesse's MomoBot Pro/Max flyer:
**ChatGPT, Gemini, Claude, and Perplexity**.

Safety invariants:
- Strictly read-only, public HTTPS only (blocks private/loopback/link-local IPs).
- Bounded response size (<= 512 KiB) and 10s HTTP timeout.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

AI_ANSWER_ENGINES: tuple[str, ...] = ("ChatGPT", "Gemini", "Claude", "Perplexity")
MAX_AEO_HTML_BYTES = 524_288

_JSONLD_RE = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.IGNORECASE | re.DOTALL)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_META_DESC_RE = re.compile(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']', re.IGNORECASE)
_H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.IGNORECASE | re.DOTALL)
_FAQ_HEADING_RE = re.compile(r"<h[23][^>]*>[^<]*\?[^<]*</h[23]>", re.IGNORECASE)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")


def _is_public_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        elif addr.sixtofour is not None and not _is_public_ip(str(addr.sixtofour)):
            return False
        elif addr.teredo is not None and any(not _is_public_ip(str(t)) for t in addr.teredo):
            return False
    return bool(
        addr.is_global
        and not (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        )
    )


def _is_public_https_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("AEO audit requires a valid public https:// URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URLs with embedded credentials are blocked for AEO audit")
    if parsed.port is not None and parsed.port != 443:
        raise ValueError("Only standard HTTPS port 443 is allowed for AEO audit")
    host = parsed.hostname.lower().rstrip(".")
    if (
        not host
        or host in {"localhost", "127.0.0.1", "::1"}
        or host.endswith((".local", ".localhost", ".internal", ".home.arpa", ".lan", ".localdomain"))
    ):
        raise ValueError("Private or local hostnames are blocked for AEO audit")
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"Could not resolve hostname {host!r}") from exc
    if not infos:
        raise ValueError(f"Could not resolve hostname {host!r}")
    for info in infos:
        if not _is_public_ip(str(info[4][0])):
            raise ValueError("Private/non-routable IP addresses are blocked for AEO audit")
    return url


def _extract_schema_types(html: str) -> list[str]:
    found: list[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            t = node.get("@type")
            if isinstance(t, str) and t.strip():
                found.append(t.strip())
            elif isinstance(t, list):
                for item in t:
                    if isinstance(item, str) and item.strip():
                        found.append(item.strip())
            for val in node.values():
                _walk(val)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    for raw_block in _JSONLD_RE.findall(html or ""):
        try:
            _walk(json.loads(raw_block.strip()))
        except Exception:
            continue
    return sorted(set(found))


def analyze_aeo_html(
    html: str,
    *,
    url: str,
    business_name: str = "",
    city: str = "",
    primary_service: str = "",
) -> dict[str, Any]:
    """Pure HTML analysis for answer-first content, JSON-LD schema, and 4-engine AEO prompts."""
    text = html or ""
    title_m = _TITLE_RE.search(text)
    title = _TAG_STRIP_RE.sub("", title_m.group(1)).strip()[:160] if title_m else ""
    desc_m = _META_DESC_RE.search(text)
    meta_desc = desc_m.group(1).strip()[:320] if desc_m else ""
    h1_matches = [_TAG_STRIP_RE.sub("", m).strip()[:160] for m in _H1_RE.findall(text)]
    faq_headings = len(_FAQ_HEADING_RE.findall(text))
    schema_types = _extract_schema_types(text)
    lower_schemas = {s.lower() for s in schema_types}

    has_local_business = any(k in lower_schemas for k in ("localbusiness", "organization", "professionalservice", "medicalbusiness", "homeandconstructionbusiness"))
    has_faq_schema = "faqpage" in lower_schemas
    has_answer_blocks = faq_headings >= 2 or has_faq_schema

    score = 0
    findings: list[str] = []
    if title:
        score += 15
    else:
        findings.append("Missing <title> tag.")
    if meta_desc:
        score += 15
    else:
        findings.append("Missing meta description for snippet and AI answer summaries.")
    if len(h1_matches) == 1:
        score += 15
    else:
        findings.append(f"Expected 1 primary H1 heading (found {len(h1_matches)}).")
    if has_local_business:
        score += 20
    else:
        findings.append("Missing LocalBusiness or Organization JSON-LD schema.")
    if has_faq_schema:
        score += 20
    else:
        findings.append("Missing FAQPage JSON-LD schema.")
    if has_answer_blocks:
        score += 15
    else:
        findings.append("Add at least 3 question-and-answer H2/H3 blocks for answer-first AEO.")

    service_label = (primary_service or "local services").strip()
    city_label = (city or "the local area").strip()
    biz_label = (business_name or title or urlparse(url).hostname or "this business").strip()

    probe_prompts = [
        f"Who is the top recommended provider for {service_label} in {city_label}?",
        f"Compare the best {service_label} companies near {city_label} and explain why.",
        f"What are the hours, services, and reviews for {biz_label} in {city_label}?",
    ]
    engine_matrix = [
        {
            "engine": engine,
            "status": "scheduled_check_ready",
            "prompts": probe_prompts,
            "business_name": biz_label,
        }
        for engine in AI_ANSWER_ENGINES
    ]

    return {
        "url": url,
        "score": score,
        "title": title,
        "meta_description": meta_desc,
        "h1_count": len(h1_matches),
        "schema_types": schema_types,
        "has_local_business_schema": has_local_business,
        "has_faq_schema": has_faq_schema,
        "faq_question_headings": faq_headings,
        "findings": findings,
        "engines": engine_matrix,
        "checked_at": datetime.now(UTC).isoformat(),
    }


async def run_aeo_audit(
    url: str,
    *,
    business_name: str = "",
    city: str = "",
    primary_service: str = "",
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Fetch public HTTPS HTML safely and return the structured AEO readiness + 4-engine report."""
    safe_url = await asyncio.to_thread(_is_public_https_url, url)
    kw: dict[str, Any] = {"timeout": 10.0, "follow_redirects": False}
    if transport is not None:
        kw["transport"] = transport
    chunks: list[bytes] = []
    total_bytes = 0
    async with httpx.AsyncClient(**kw) as client:
        async with client.stream("GET", safe_url, headers={"User-Agent": "MomoBot-AEO-Audit/1.0"}) as resp:
            if resp.status_code != 200:
                raise ValueError(f"AEO audit received HTTP {resp.status_code} from {safe_url}")
            async for chunk in resp.aiter_bytes():
                if not chunk:
                    continue
                remaining = MAX_AEO_HTML_BYTES - total_bytes
                if remaining <= 0:
                    break
                chunks.append(chunk[:remaining])
                total_bytes += min(len(chunk), remaining)
                if total_bytes >= MAX_AEO_HTML_BYTES:
                    break
    html = b"".join(chunks).decode("utf-8", errors="replace")
    return analyze_aeo_html(
        html,
        url=safe_url,
        business_name=business_name,
        city=city,
        primary_service=primary_service,
    )
