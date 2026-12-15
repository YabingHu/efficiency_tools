"""Match named launches and versioned releases while preserving source attribution."""
import re

from .models import NewsItem
from .utils import canonical_url, safe_http_url

MODEL_FAMILIES = r"(?:gpt|claude|gemini|deepseek|qwen|kimi|llama|mistral|grok|glm)"
MODEL = re.compile(
    rf"(?<![a-z0-9]){MODEL_FAMILIES}"
    r"[ -]?(?:(?:opus|sonnet|haiku|flash|pro|turbo|air)[ -]+)?"
    r"(?:v|r|k)?\d+(?:\.\d+)*(?:[- ](?:opus|sonnet|haiku|flash(?:[- ]lite)?|"
    r"pro|max|turbo|air|mini|nano|plus|thinking|instruct|coder|preview|astra|sol|\d+b))?"
    r"(?![a-z0-9]|\.\d)",
    re.I,
)
TOOL = re.compile(
    r"(?<![a-z0-9])(?:claude code|codex(?: cli)?|vllm|ollama|litellm|langgraph|cursor)"
    r"[ :–-]+v?\d+(?:\.\d+)+(?:[-.](?:rc|beta|alpha|preview)\d*)?(?![a-z0-9]|\.\d)",
    re.I,
)
GPT_VARIANT_PAIR = re.compile(
    r"(?<![a-z0-9])(?P<version>gpt[ -]?\d+(?:\.\d+)*)[ -]+(?P<first>astra|sol)"
    r"\s*(?:and\b|和|与|及|[、/＆&])\s*(?:(?P=version)[ -]+)?(?P<second>astra|sol)(?![a-z0-9])",
    re.I,
)
RELEASE = re.compile(
    r"\b(?:releas(?:e[sd]?|ing)|launch(?:es|ed)?|introduc(?:e[sd]?|ing)|"
    r"announc(?:e[sd]?|ing)|ship(?:s|ped)?)\b|\b(?:is|are) now available\b"
    r"|\bstarting today\b.{0,120}\b(?:is|are) available\b|发布|推出|上线|双发", re.I,
)
MILESTONES = {
    "weights": (
        "开放模型权重",
        re.compile(
            r"\b(?:(?:model )?weights (?:are )?(?:now )?"
            r"(?:available|released)|releas(?:e[sd]?|ing) (?:the |model )?weights)\b"
            r"|(?:已|正式|现已)(?:开放|公开|开源)(?:模型)?权重|(?:模型)?权重(?:现已|已)(?:开放|公开|开源)",
            re.I,
        ),
    ),
    "api": (
        "开放 API 访问",
        re.compile(
            r"\b(?:now available (?:via|through|in|on) (?:the |our )?api|"
            r"api (?:access )?(?:is )?now (?:available|live))\b"
            r"|(?:API(?:访问)?(?:现已|已|正式)(?:开放|上线|可用)|(?:现已|已|正式)开放 API)",
            re.I,
        ),
    ),
    "stable": (
        "进入正式可用阶段",
        re.compile(r"\b(?:now generally available|(?:is )?now in general availability)\b"
                   r"|(?:现已|已)正式可用|正式商用", re.I),
    ),
}
UNCERTAIN = re.compile(
    r"\b(?:not|no|never|will|plan(?:s|ned)?|rumou?r(?:ed)?|could|might|whether)\b"
    r"|尚未|未开放|没有|预计|计划|即将|将会|传闻|是否|还未|将于", re.I,
)
OPEN_WEIGHT = re.compile(r"\bopen[- ]weights?\b", re.I)
NAMED_LAUNCH = re.compile(
    r"(?:(?i:\bmeet|\bintroducing|\blaunches|\bunveils|\bannounces|\breleases)"
    r"|发布|推出|上线)\s*[:：]?\s*[「“\"]?"
    r"([A-Z][a-zA-Z0-9-]{4,40})(?=[」”\"：:，,。！!？?—]|\.?$|[\u4e00-\u9fff])"
)
GENERIC_NAMES = {
    "openai", "anthropic", "claude", "chatgpt", "google", "gemini", "codex", "deepseek",
    "microsoft", "apple", "nvidia", "model", "models", "agent", "agents", "github",
    "copilot", "windows", "android", "research", "tools", "studio", "enterprise",
}


def _named_launch(item: NewsItem) -> str | None:
    if item.section not in {"industry", "media", "community", "community_cn", "reading"}:
        return None
    matches = NAMED_LAUNCH.findall(item.title.strip())
    if len(matches) != 1 or UNCERTAIN.search(item.title) or "?" in item.title or "？" in item.title:
        return None
    name = matches[0]
    if name.casefold() in GENERIC_NAMES or name.isupper() or name.endswith("-"):
        return None
    return name


def _entities(text: str) -> set[str]:
    entities = set()
    variants = [
        f"{pair['version']} {pair[side]}"
        for pair in GPT_VARIANT_PAIR.finditer(text) for side in ("first", "second")
    ]
    for match in (*TOOL.findall(text), *MODEL.findall(text), *variants):
        match = re.sub(rf"^({MODEL_FAMILIES})(?=[vrk]?\d)", r"\1 ", match.lower())
        words = re.sub(r"[ :–-]+", " ", match.lower()).split()
        words = [word for word in words if word != "cli"]
        words = [
            word.removeprefix("v") if re.match(r"v\d", word) else word for word in words
        ]
        # Claude Sonnet 4.5 and Claude 4.5 Sonnet describe the same version.
        family, *version = words
        entities.add(" ".join((family, *sorted(version))))
    return entities


def annotate_event(item: NewsItem) -> None:
    if "event_key" in item.meta or item.id.startswith("gh-activity:"):
        return
    entities = _entities(item.title)
    if not entities and (name := _named_launch(item)):
        item.meta.update(event_key="launch:" + name.casefold(), event_subject=name,
                         event_milestones={})
        return
    pair = GPT_VARIANT_PAIR.search(item.title)
    joint_release = pair and pair["first"].casefold() != pair["second"].casefold()
    if not (len(entities) == 1 or (len(entities) == 2 and joint_release)):
        return
    source = {
        "source": item.source, "url": item.url,
        "first_party": bool(item.meta.get("first_party")),
    }
    milestones = {}
    passages = [item.title]
    if item.meta.get("first_party"):
        passages.extend(re.split(r"(?<=[.!?。！？])\s+|[。！？\n]", item.text))
    for passage in passages:
        mentions = _entities(passage)
        if (mentions and not mentions <= entities) or UNCERTAIN.search(passage):
            continue
        for key, (_, pattern) in MILESTONES.items():
            if pattern.search(passage):
                milestones[key] = source
    explicit_release = RELEASE.search(item.title) and not UNCERTAIN.search(item.title)
    if explicit_release and OPEN_WEIGHT.search(item.title):
        milestones["weights"] = source
    if not (milestones or explicit_release):
        return
    item.meta["event_key"] = " + ".join(sorted(entities))
    subject = pair or TOOL.search(item.title) or MODEL.search(item.title)
    if subject:
        item.meta["event_subject"] = subject[0]
    item.meta["event_milestones"] = milestones


def _additional_detail(lead: NewsItem, other: NewsItem) -> str:
    """Quote only a complete, attributable passage, never mix it into the primary source."""
    original = " ".join(lead.text.split()).casefold()
    passages = re.split(r"(?<=[。！？])|(?<=[.!?])\s+|\n+", other.text)
    for passage in passages:
        sentence = " ".join(passage.split())
        if (22 <= len(sentence) <= 180 and sentence.casefold() not in original
                and sentence.endswith(("。", "！", ".", "!"))
                and re.search(r"仅限|限制|暂不|额度|实测|价格|订阅|支持|available|limit|cost|"
                              r"subscription|tested|pricing|requires", sentence, re.I)):
            return sentence
    return ""


def merge_event_sources(lead: NewsItem, other: NewsItem) -> None:
    """Keep provenance when two independently linked items describe one event."""
    lead.meta["event_milestones"] = {
        **other.meta.get("event_milestones", {}),
        **lead.meta.get("event_milestones", {}),
    }
    links = lead.meta.setdefault("related_sources", [])
    candidates = list(other.meta.get("related_sources", []))
    if ((len(other.text.strip()) >= 60 or other.meta.get("first_party"))
            and other.meta.get("link_status") != "rss_only"
            and (other.source != "X" or other.meta.get("public_post") is True)
            and other.source != lead.source):
        related = {"source": other.source, "url": other.url}
        if detail := _additional_detail(lead, other):
            related["detail"] = detail
        candidates.insert(0, related)
    known = {canonical_url(lead.url), *(canonical_url(link["url"]) for link in links)}
    for link in candidates:
        if not safe_http_url(link.get("url")):
            continue
        url = canonical_url(link["url"])
        if url not in known:
            known.add(url)
            links.append(link)
