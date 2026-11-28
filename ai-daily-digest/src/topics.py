"""论文专题分流：把命中主题关键词的论文归入专属板块。

通用机制，不硬编码具体主题——主题在 config.yaml 的 paper_topics 里声明，
加新主题（agent / RAG / 多模态…）只改配置。分流作用于 arxiv 和 HF papers
板的论文，让同一类论文在展示层进入同一个专题。

一篇论文只属于一个板块（NewsItem.section 是单值，也是跨板去重的依据），所以
命中专题的论文是「移入」专题板，而不是同时出现在两个板，与现有去重逻辑一致。

关键词只匹配**标题**，不匹配摘要：几乎每篇 arXiv 摘要都会写「在 XX benchmark 上
评测」，按摘要匹配会把半数论文误判成测评论文；而真正以测评为贡献的论文，标题里
基本都会点明（"XBench: A Benchmark for..."）。标题匹配精度远高于摘要匹配。
"""
from __future__ import annotations

import logging
import re

from .models import NewsItem

log = logging.getLogger(__name__)

# 只对论文板做专题分流，非论文资讯不参与。
ROUTABLE_SECTIONS = {"arxiv", "papers"}
PAPER_MODEL_FOCUS = re.compile(
    r"\b(?:llms?|vlms?|mllms?|language models?|foundation models?|"
    r"large[- ](?:multimodal|reasoning|vision|audio|speech) models?|"
    r"vision[- ]language|(?:diffusion|flow matching)[- ](?:models?|transformers?)|"
    r"(?:image|video|audio|speech)[- ]generation models?|"
    r"mixture[- ]of[- ]experts|moe|rag|retrieval[- ]augmented generation|"
    r"kv[- ]cache|speculative decoding|instruction (?:fine[- ]?)?tuning|rlhf|"
    r"coding agents?|(?:ai|llm|language model)[- ](?:agents?|assistants?)|"
    r"agentic|agent harness(?:es)?|autoresearch harness(?:es)?|"
    r"gpt|chatgpt|claude|gemini|qwen|deepseek|llama|grok|"
    r"stable diffusion|ollama|vllm|sglang)\b|大模型|语言模型|基础模型|扩散模型",
    re.IGNORECASE,
)


def has_paper_model_focus(title: str, abstract: str) -> bool:
    """Require clear model or agent context beyond generic task terminology."""
    return bool(PAPER_MODEL_FOCUS.search(f"{title}\n{abstract}"))


def is_paper(item: NewsItem) -> bool:
    return item.section in (ROUTABLE_SECTIONS | {"eval", "agent"}) or item.id.startswith("arxiv:")


def paper_topic_rules(cfg: dict) -> list[tuple[str, list[str]]]:
    """返回 [(板块 key, 小写关键词列表), ...]，保持配置顺序（首个命中胜出）。"""
    rules = []
    for rule in cfg.get("paper_topics", []) or []:
        section = rule.get("section")
        keywords = [k.lower() for k in rule.get("keywords", []) if isinstance(k, str)]
        if section and keywords:
            rules.append((section, keywords))
    return rules


def paper_topic_sections(cfg: dict) -> set[str]:
    return {section for section, _ in paper_topic_rules(cfg)}


def merge_collection_keywords(base_keywords: list[str], cfg: dict) -> list[str]:
    """采集端放宽到 全局关键词 ∪ 所有专题关键词，否则只含专题词的论文进不来。"""
    merged, seen = [], set()
    for keyword in [k.lower() for k in base_keywords] + [
        keyword for _, keywords in paper_topic_rules(cfg) for keyword in keywords
    ]:
        if keyword not in seen:
            merged.append(keyword)
            seen.add(keyword)
    return merged


def route_paper_topics(cfg: dict, items: list[NewsItem]) -> None:
    """就地把命中专题的论文改归专题板；仅路由到已启用的专题板。"""
    rules = paper_topic_rules(cfg)
    if not rules:
        return
    enabled = {
        key for key, section in cfg["sections"].items()
        if section.get("enabled", True)
    }
    active = [(section, keywords) for section, keywords in rules if section in enabled]
    if not active:
        return

    counts: dict[str, int] = {}
    for item in items:
        if item.section not in ROUTABLE_SECTIONS:
            continue
        title = item.title.lower()
        for section, keywords in active:
            if any(keyword in title for keyword in keywords):
                item.section = section
                counts[section] = counts.get(section, 0) + 1
                break
    for section, count in counts.items():
        log.info("论文专题分流：%d 篇归入 [%s]", count, section)
