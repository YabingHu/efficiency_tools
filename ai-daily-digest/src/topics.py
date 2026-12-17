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
# A bare RSI is ambiguous (finance, ergonomics). Require an AI cue for the acronym.
FOCUS_TOPICS = {
    "递归自我改进": (
        r"(?<![a-z])recursive(?:ly)?[- ]self[- ]improv(?:ement|ements|ing)(?![a-z])"
        r"|递归式?自我?(?:改进|提升|优化)"
        r"|^(?=.*(?:(?<![a-z])(?:llms?|agi|asi|self[- ]improving|ai agents?)(?![a-z])"
        r"|大模型|智能体))"
        r"(?!.*(?:relative strength|repetitive strain|trading|oversold|overbought|"
        r"\bmacd\b|相对强弱|超买|超卖|炒股)).*(?<![a-z0-9_])RSI(?![a-z0-9_])"
    ),
    "个人智能体": (
        r"(?<![a-z])personal[- ](?:ai[- ](?:agents?|assistants?)|agents?)(?![a-z])"
        r"|个人(?:专属)?\s*(?:AI\s*)?智能体|个人\s*AI\s*(?:助手|agents?)"
    ),
    "桌面与浏览器操作": (
        r"(?<![a-z])(?:browser|gui|desktop|computer[- ]use)[- ]agents?(?![a-z])"
        r"|桌面智能体|浏览器智能体|桌面\s*AI\s*代理"
        r"|^(?=.*(?:(?<![a-z])(?:ai|vla|llms?|agents?|openai|chatgpt|claude)(?![a-z])"
        r"|智能体|大模型))"
        r".*(?:\bcomputer[- ]use\b|(?<![a-z])skydive(?![a-z])|操作电脑)"
    ),
    "智能体协作": (
        r"(?<![a-z])agent teams?(?![a-z])|多智能体协作|智能体团队|多代理协作"
        r"|^(?=.*(?:\b(?:ai|llms?|language models?|agentic|claude|codex)\b|大模型))"
        r".*(?:\bmulti[- ]?agents?\b|多智能体)"
    ),
    "智能体技能": (
        r"(?<![a-z])(?:agent|claude|codex)[- ]skills?(?![a-z])|\bskill\.md\b|智能体技能"
    ),
    "MCP Apps": r"(?<![a-z])mcp[- ]apps?(?![a-z])|MCP\s*交互式应用",
}
FOCUS_PATTERNS = {name: re.compile(expr, re.I) for name, expr in FOCUS_TOPICS.items()}


def focus_topics(text: str) -> list[str]:
    content = " ".join(text.split())
    return [name for name, pattern in FOCUS_PATTERNS.items() if pattern.search(content)]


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
    content = f"{title}\n{abstract}"
    return bool(PAPER_MODEL_FOCUS.search(content) or focus_topics(content))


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
            if any(keyword in title for keyword in keywords) or (
                section == "agent" and focus_topics(title)
            ):
                item.section = section
                counts[section] = counts.get(section, 0) + 1
                break
    for section, count in counts.items():
        log.info("论文专题分流：%d 篇归入 [%s]", count, section)
