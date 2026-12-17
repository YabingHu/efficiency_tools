"""Derive topic coverage from published headlines. Never count rejected candidates."""
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from .models import NewsItem
from .topics import FOCUS_TOPICS

TOPICS = {
    **FOCUS_TOPICS,
    # Trend counts only see published titles. Keep the broader headline aliases here.
    "桌面与浏览器操作": FOCUS_TOPICS["桌面与浏览器操作"] + r"|\bcomputer[- ]use\b|操作电脑",
    "智能体协作": FOCUS_TOPICS["智能体协作"] + r"|\bmulti[- ]?agents?\b|多智能体",
    "编程助手": (r"(?<![a-z0-9])(?:claude[- ]code|codex|gemini[- ]cli|copilot|coding agents?)"
                 r"(?![a-z0-9])|编程助手|编程智能体"),
    "推理优化": (r"kv[- ]cache|speculative decoding|quantization|推理加速|投机解码"
                 r"|(?:模型|权重|低比特|[248]\s*bit)\s*量化(?!金融|交易|投资|策略|选股|投研|基金)"
                 r"|量化(?:模型|推理|部署)"
                 r"|prefix cache"),
    "推理框架": r"(?<![a-z0-9])(?:vllm|sglang)(?![a-z0-9])",
    "上下文与记忆": r"long[- ]context|context window|agent memory|长上下文|上下文窗口|智能体记忆",
    "视觉生成": (r"video (?:generation|diffusion)|image (?:generation|editing)"
                 r"|文生图|图像生成|视频生成"),
    "语音交互": r"text[- ]to[- ]speech|speech (?:recognition|generation)|voice agent|语音|声学模型",
    "端侧部署": r"on[- ]device|local llm|edge inference|本地部署|端侧|本地大模型",
    "模型安全": r"prompt injection|jailbreak|ai safety|llm safety|提示注入|越狱|模型安全",
    "机器人学习": r"robot learning|robotic manipulation|embodied ai|机器人学习|具身智能",
}
PATTERNS = {topic: re.compile(pattern, re.I) for topic, pattern in TOPICS.items()}

LANES = {
    "community": "社区讨论", "community_cn": "社区讨论", "industry": "业界动态",
    "media": "媒体报道", "tools": "项目动态", "github": "项目动态", "reading": "技术博客",
}


def article_id(uid: str) -> str:
    return "article-" + hashlib.sha256(uid.encode()).hexdigest()[:16]


def _previous(history: Path, day: date) -> list[dict] | None:
    if not (history / f"{day}.html").is_file():
        return None
    try:
        data = json.loads((history / "editorial" / f"{day}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (not isinstance(data, dict) or data.get("report_date") != str(day)
            or not data.get("success") or not isinstance(data.get("candidates"), list)):
        return None
    return [
        row for row in data["candidates"]
        if isinstance(row, dict) and row.get("published") is True
        and all(isinstance(row.get(k), str) and row[k] for k in ("id", "source", "title"))
    ]


def build_insights(history: Path, day: date, published: list[NewsItem]) -> list[dict]:
    """Require today's coverage, multiple days and at least two distinct sources."""
    current, prior = defaultdict(list), defaultdict(list)
    editions = 0
    today = [{"id": i.id, "title": i.title, "source": i.source, "section": i.section,
              "event_key": i.meta.get("event_key"), "quality_score": i.meta.get("quality_score"),
              "headline": None if i.meta.get("claim_warning") else i.meta.get("headline_zh")}
             for i in published]
    for offset in range(14):
        when = day - timedelta(days=offset)
        rows = today if not offset else _previous(history, when)
        if not rows:
            continue
        editions += 1
        bucket = current if offset < 7 else prior
        for row in rows:
            for topic, pattern in PATTERNS.items():
                if not pattern.search(row["title"]):
                    continue
                key = row.get("event_key") or row["id"]
                if any(match["key"] == key for match in bucket[topic]):
                    continue
                path = f"{when}.html" if offset else ""
                headline = row.get("headline")
                score = row.get("quality_score")
                bucket[topic].append({
                    "date": when, "source": row["source"], "key": key,
                    "title": headline if isinstance(headline, str) and headline else row["title"],
                    "quality": score if isinstance(score, (float, int)) else 0,
                    "href": f"{path}#{article_id(row['id'])}",
                    "lane": LANES.get(str(row.get("section")), "论文"),
                })
                break

    insights = []
    for topic, matches in current.items():
        days = {m["date"] for m in matches}
        sources = {m["source"] for m in matches}
        if len(matches) < 3 or day not in days or len(days) < 2 or len(sources) < 2:
            continue
        first = max((m for m in matches if m["date"] == day), key=lambda m: m["quality"])
        older = [m for m in matches if m["date"] != day]
        previous = max(older, key=lambda m: (m["source"] != first["source"],
                                             m["lane"] != first["lane"], m["quality"]))
        lanes = Counter(m["lane"] for m in matches)
        insights.append({
            "topic": topic, "days": len(days), "count": len(matches), "sources": len(sources),
            "change": len(matches) - len(prior[topic]) if editions == 14 else None,
            "breakdown": "、".join(f"{lane} {n} 条" for lane, n in lanes.most_common()),
            "evidence": [first, previous],
        })
    return sorted(insights, key=lambda x: (x["days"], x["sources"], x["count"]), reverse=True)[:3]
