"""加载并校验 config.yaml 与 .env。"""
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _positive_int(value, path: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{path} 必须是正整数")
    if maximum is not None and value > maximum:
        raise ValueError(f"{path} 不能大于 {maximum}")
    return value


def _score_threshold(value, path: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
        raise ValueError(f"{path} 必须是 0~100 的数字")


def _http_url(value, path: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{path} 必须是 URL 字符串")
    parsed = urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{path} 只允许有效的 http/https URL")
    return value.strip()


def validate_config(cfg: dict) -> None:
    """尽早拒绝会导致静默丢数据或危险输出路径的配置。"""
    if not isinstance(cfg, dict):
        raise ValueError("config.yaml 顶层必须是对象")
    if "site_url" in cfg:
        _http_url(cfg["site_url"], "site_url")
        parsed_site = urlsplit(cfg["site_url"])
        if parsed_site.query or parsed_site.fragment or parsed_site.username:
            raise ValueError("site_url 必须是不含查询、片段及凭据的站点地址")

    try:
        ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"timezone 无效: {cfg.get('timezone')}") from exc

    output_dir = cfg.get("output_dir", "output")
    output_path = Path(output_dir)
    if not isinstance(output_dir, str) or output_path.is_absolute() or ".." in output_path.parts:
        raise ValueError("output_dir 必须是项目目录内的相对路径")

    _positive_int(
        cfg.get("initial_visible_items", 4),
        "initial_visible_items",
        maximum=20,
    )

    dedup = cfg.get("dedup", {})
    if not isinstance(dedup, dict):
        raise ValueError("dedup 必须是对象")
    if not isinstance(dedup.get("enabled", True), bool):
        raise ValueError("dedup.enabled 必须是布尔值")
    _positive_int(dedup.get("window_days", 7), "dedup.window_days", maximum=90)
    cross_source = dedup.get("cross_source", {})
    if not isinstance(cross_source, dict):
        raise ValueError("dedup.cross_source 必须是对象")
    if not isinstance(cross_source.get("enabled", True), bool):
        raise ValueError("dedup.cross_source.enabled 必须是布尔值")
    similarity = cross_source.get("similarity", 0.6)
    if isinstance(similarity, bool) or not isinstance(similarity, (int, float)):
        raise ValueError("dedup.cross_source.similarity 必须是数字")
    if not 0 < similarity <= 1:
        raise ValueError("dedup.cross_source.similarity 必须大于 0 且不超过 1")

    sections = cfg.get("sections")
    if not isinstance(sections, dict) or not sections:
        raise ValueError("sections 必须是非空对象")
    for key, section in sections.items():
        if not isinstance(section, dict):
            raise ValueError(f"sections.{key} 必须是对象")
        if not isinstance(section.get("enabled", True), bool):
            raise ValueError(f"sections.{key}.enabled 必须是布尔值")
        if not isinstance(section.get("title"), str) or not section["title"].strip():
            raise ValueError(f"sections.{key}.title 不能为空")
        _positive_int(section.get("limit", 8), f"sections.{key}.limit", maximum=100)
        if "max_per_source" in section:
            _positive_int(
                section["max_per_source"],
                f"sections.{key}.max_per_source",
                maximum=100,
            )

    quality = cfg.get("quality", {})
    if not isinstance(quality, dict):
        raise ValueError("quality 必须是对象")
    if not isinstance(quality.get("enabled", True), bool):
        raise ValueError("quality.enabled 必须是布尔值")
    _positive_int(
        quality.get("min_items_per_section", 1),
        "quality.min_items_per_section",
        maximum=100,
    )
    min_score = quality.get("min_score", {})
    min_source_chars = quality.get("min_source_chars", {})
    if not isinstance(min_source_chars, dict):
        raise ValueError("quality.min_source_chars 必须是对象")
    for section, minimum in min_source_chars.items():
        if section not in {"github", "community", "community_cn"}:
            raise ValueError(f"quality.min_source_chars 包含不支持的板块: {section}")
        _positive_int(minimum, f"quality.min_source_chars.{section}", maximum=5000)
    if not isinstance(min_score, dict):
        raise ValueError("quality.min_score 必须是对象")
    valid_threshold_keys = set(sections) | {"default"}
    if any(stage in min_score for stage in ("pre_llm", "post_llm")):
        threshold_sets = {
            stage: min_score.get(stage, {})
            for stage in ("pre_llm", "post_llm")
        }
    else:
        threshold_sets = {"兼容旧配置": min_score}
    for stage, thresholds in threshold_sets.items():
        if not isinstance(thresholds, dict):
            raise ValueError(f"quality.min_score.{stage} 必须是对象")
        unknown = set(thresholds) - valid_threshold_keys
        if unknown:
            raise ValueError(
                f"quality.min_score.{stage} 包含未知板块: {', '.join(sorted(unknown))}"
            )
        for section, threshold in thresholds.items():
            _score_threshold(threshold, f"quality.min_score.{stage}.{section}")

    must_read = cfg.get("must_read", {})
    if not isinstance(must_read, dict):
        raise ValueError("must_read 必须是对象")
    _score_threshold(must_read.get("min_quality_score", 65), "must_read.min_quality_score")
    _positive_int(
        must_read.get("min_source_chars", 160), "must_read.min_source_chars", maximum=5000,
    )

    paper_topics = cfg.get("paper_topics", [])
    if not isinstance(paper_topics, list):
        raise ValueError("paper_topics 必须是数组")
    for index, rule in enumerate(paper_topics):
        path = f"paper_topics[{index}]"
        if not isinstance(rule, dict):
            raise ValueError(f"{path} 必须是对象")
        if rule.get("section") not in sections:
            raise ValueError(f"{path}.section 引用了不存在的板块: {rule.get('section')}")
        keywords = rule.get("keywords")
        if not isinstance(keywords, list) or not keywords:
            raise ValueError(f"{path}.keywords 必须是非空数组")
        if not all(isinstance(keyword, str) and keyword.strip() for keyword in keywords):
            raise ValueError(f"{path}.keywords 只能包含非空字符串")

    llm = cfg.get("llm")
    if not isinstance(llm, dict):
        raise ValueError("llm 必须是对象")
    _http_url(llm.get("base_url"), "llm.base_url")
    if not isinstance(llm.get("model"), str) or not llm["model"].strip():
        raise ValueError("llm.model 不能为空")
    if "enable_thinking" in llm and not isinstance(llm["enable_thinking"], bool):
        raise ValueError("llm.enable_thinking 必须是布尔值")
    _positive_int(llm.get("batch_size", 12), "llm.batch_size", maximum=50)
    _positive_int(llm.get("timeout_seconds", 60), "llm.timeout_seconds", maximum=600)
    _positive_int(
        llm.get("total_timeout_seconds", 900), "llm.total_timeout_seconds", maximum=1200,
    )
    _positive_int(llm.get("max_output_tokens", 4096), "llm.max_output_tokens", maximum=32768)
    _positive_int(
        llm.get("max_input_chars_per_item", 2400),
        "llm.max_input_chars_per_item",
        maximum=20000,
    )
    _positive_int(
        llm.get("cache_retention_days", 30),
        "llm.cache_retention_days",
        maximum=365,
    )
    retries = llm.get("max_retries", 2)
    if isinstance(retries, bool) or not isinstance(retries, int) or not 0 <= retries <= 10:
        raise ValueError("llm.max_retries 必须是 0~10 的整数")

    sources = cfg.get("sources")
    if not isinstance(sources, dict):
        raise ValueError("sources 必须是对象")
    github = sources.get("github", {})
    if not isinstance(github, dict):
        raise ValueError("sources.github 必须是对象")
    for key, default, maximum in (
        ("content_fetch_limit", 12, 50), ("content_workers", 3, 8),
        ("content_timeout_seconds", 10, 60),
    ):
        _positive_int(github.get(key, default), f"sources.github.{key}", maximum=maximum)
    rss = sources.get("rss", {})
    if not isinstance(rss, dict):
        raise ValueError("sources.rss 必须是对象")
    _positive_int(rss.get("content_fetch_limit", 6), "sources.rss.content_fetch_limit", maximum=20)
    _positive_int(rss.get("content_workers", 3), "sources.rss.content_workers", maximum=6)
    feeds = rss.get("feeds", []) if isinstance(rss, dict) else []
    if not isinstance(feeds, list):
        raise ValueError("sources.rss.feeds 必须是数组")
    for index, feed in enumerate(feeds):
        path = f"sources.rss.feeds[{index}]"
        if not isinstance(feed, dict) or not str(feed.get("name", "")).strip():
            raise ValueError(f"{path}.name 不能为空")
        _http_url(feed.get("url"), f"{path}.url")
        for key in ("fetch_content", "first_party", "ai_only"):
            if not isinstance(feed.get(key, False), bool):
                raise ValueError(f"{path}.{key} 必须是布尔值")
        if "max_staleness_hours" in feed:
            _positive_int(feed["max_staleness_hours"], f"{path}.max_staleness_hours", maximum=720)
        if "content_selector" in feed and (
            not isinstance(feed["content_selector"], str) or not feed["content_selector"].strip()
        ):
            raise ValueError(f"{path}.content_selector 必须是非空字符串")
        section = feed.get("section", "industry")
        if section not in sections:
            raise ValueError(f"{path}.section 引用了不存在的板块: {section}")

    discovery = sources.get("discovery", {})
    if not isinstance(discovery, dict) or not isinstance(discovery.get("enabled", False), bool):
        raise ValueError("sources.discovery 必须是对象，且 enabled 必须是布尔值")
    _positive_int(
        discovery.get("lookback_hours", 48), "sources.discovery.lookback_hours", maximum=168,
    )
    for key in ("dev_limit", "product_hunt_limit", "hf_model_limit", "release_limit"):
        _positive_int(discovery.get(key, 5), f"sources.discovery.{key}", maximum=12)
    for key, pattern, cap in (
        ("dev_tags", r"[a-z0-9_-]{1,32}", 5),
        ("release_repos", r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", 12),
    ):
        values = discovery.get(key, [])
        if not isinstance(values, list) or len(values) > cap or any(
            not isinstance(value, str) or not re.fullmatch(pattern, value) for value in values
        ) or len({value.casefold() for value in values}) != len(values):
            raise ValueError(f"sources.discovery.{key} 包含无效或重复的条目，最多 {cap} 个")

    hackernews = sources.get("hackernews", {})
    if isinstance(hackernews, dict):
        _positive_int(
            hackernews.get("content_fetch_limit", 8),
            "sources.hackernews.content_fetch_limit",
            maximum=50,
        )
        _positive_int(
            hackernews.get("min_content_chars", 160),
            "sources.hackernews.min_content_chars",
            maximum=5000,
        )
        if not isinstance(hackernews.get("require_content", True), bool):
            raise ValueError("sources.hackernews.require_content 必须是布尔值")

    x_source = sources.get("x_twscrape", {})
    if not isinstance(x_source, dict):
        raise ValueError("sources.x_twscrape 必须是对象")
    if not isinstance(x_source.get("enabled", False), bool):
        raise ValueError("sources.x_twscrape.enabled 必须是布尔值")
    if x_source.get("enabled", False):
        accounts = x_source.get("accounts", [])
        queries = x_source.get("queries", [])
        if not isinstance(accounts, list) or not all(
            isinstance(handle, str) and re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle)
            for handle in accounts
        ):
            raise ValueError("sources.x_twscrape.accounts 必须是账号名数组（不带 @）")
        if not isinstance(queries, list) or not all(
            isinstance(query, str) and query.strip() and len(query) <= 300
            for query in queries
        ):
            raise ValueError("sources.x_twscrape.queries 必须是非空字符串数组，每条不超过 300 字符")
        if not 1 <= len(accounts) + len(queries) <= 30:
            raise ValueError("sources.x_twscrape 必须配置 1~30 个账号或查询")
        for key, default, maximum in (
            ("lookback_hours", 48, 168), ("max_per_query", 5, 20),
            ("max_fetch", 40, 100), ("timeout_seconds", 120, 300),
            ("request_timeout_seconds", 15, 60), ("request_delay_seconds", 2, 30),
        ):
            _positive_int(x_source.get(key, default), f"sources.x_twscrape.{key}", maximum=maximum)

    authors = sources.get("cn_authors", {})
    if not isinstance(authors, dict):
        raise ValueError("sources.cn_authors 必须是对象")
    for key, default in (("enabled", False), ("practice_only", True), ("toutiao_content", True)):
        if not isinstance(authors.get(key, default), bool):
            raise ValueError(f"sources.cn_authors.{key} 必须是布尔值")
    for key, default, maximum in (
        ("lookback_hours", 48, 48), ("max_per_author", 5, 5), ("timeout_seconds", 100, 120),
    ):
        _positive_int(authors.get(key, default), f"sources.cn_authors.{key}", maximum=maximum)
    accounts = authors.get("authors", [])
    if not isinstance(accounts, list) or len(accounts) > 10:
        raise ValueError("sources.cn_authors.authors 最多允许 10 个账号")
    for index, account in enumerate(accounts):
        path = f"sources.cn_authors.authors[{index}]"
        if not isinstance(account, dict) or account.get("platform") not in {"weibo", "zhihu"}:
            raise ValueError(f"{path}.platform 必须为 weibo 或 zhihu")
        pattern = r"\d{5,20}" if account["platform"] == "weibo" else r"[A-Za-z0-9_-]{1,100}"
        if not isinstance(account.get("id"), str) or not re.fullmatch(pattern, account["id"]):
            raise ValueError(f"{path}.id 无效")
        if not isinstance(account.get("name"), str) or not 1 <= len(account["name"].strip()) <= 50:
            raise ValueError(f"{path}.name 必须为非空名称，最多 50 字符")

    last30days = sources.get("last30days")
    if last30days is None:
        last30days = {"enabled": False}
    if not isinstance(last30days, dict):
        raise ValueError("sources.last30days 必须是对象")
    if not isinstance(last30days.get("enabled", True), bool):
        raise ValueError("sources.last30days.enabled 必须是布尔值")
    allowed_sources = {
        "english": {"reddit", "x", "youtube", "bluesky"},
        "chinese": {
            "weibo", "xiaohongshu", "bilibili", "zhihu", "douyin",
            "wechat", "baidu", "toutiao",
        },
    } if last30days.get("enabled", True) else {}
    for language, allowed in allowed_sources.items():
        language_cfg = last30days.get(language, {})
        path = f"sources.last30days.{language}"
        if not isinstance(language_cfg, dict):
            raise ValueError(f"{path} 必须是对象")
        if not isinstance(language_cfg.get("enabled", True), bool):
            raise ValueError(f"{path}.enabled 必须是布尔值")
        topic = language_cfg.get("topic", "")
        if not isinstance(topic, str) or not topic.strip():
            raise ValueError(f"{path}.topic 不能为空")
        selected_sources = language_cfg.get("sources", [])
        if not isinstance(selected_sources, list) or not selected_sources:
            raise ValueError(f"{path}.sources 必须是非空数组")
        unknown = {str(value).lower() for value in selected_sources} - allowed
        if unknown:
            raise ValueError(f"{path}.sources 包含不支持的来源: {', '.join(sorted(unknown))}")
        _positive_int(language_cfg.get("lookback_days", 2), f"{path}.lookback_days", maximum=30)
        _positive_int(
            language_cfg.get("timeout_seconds", 150),
            f"{path}.timeout_seconds",
            maximum=600,
        )
        queries = language_cfg.get("queries", [])
        # The English plan has five slots including its primary topic.
        query_limit = 4 if language == "english" else 3
        if (not isinstance(queries, list) or len(queries) > query_limit
                or not all(isinstance(q, str) and q.strip() and len(q) <= 120 for q in queries)):
            raise ValueError(
                f"{path}.queries 必须是最多 {query_limit} 条非空查询的数组，每条不超过 120 字符"
            )
        if language == "english":
            _positive_int(language_cfg.get("max_results", 16), f"{path}.max_results", maximum=100)
            _positive_int(
                language_cfg.get("max_per_source", 8),
                f"{path}.max_per_source",
                maximum=50,
            )
        else:
            if not isinstance(language_cfg.get("practice_only", True), bool):
                raise ValueError(f"{path}.practice_only 必须是布尔值")
            _positive_int(
                language_cfg.get("content_fetch_limit", 4),
                f"{path}.content_fetch_limit", maximum=12,
            )

    official_updates = sources.get("official_updates", {})
    if not isinstance(official_updates, dict):
        raise ValueError("sources.official_updates 必须是对象")
    if not isinstance(official_updates.get("enabled", True), bool):
        raise ValueError("sources.official_updates.enabled 必须是布尔值")
    _positive_int(
        official_updates.get("lookback_hours", 72),
        "sources.official_updates.lookback_hours",
        maximum=720,
    )
    _positive_int(
        official_updates.get("max_staleness_hours", 120),
        "sources.official_updates.max_staleness_hours",
        maximum=2160,
    )
    _positive_int(
        official_updates.get("content_fetch_limit", 4),
        "sources.official_updates.content_fetch_limit",
        maximum=20,
    )
    sites = official_updates.get("sites", [])
    if not isinstance(sites, list):
        raise ValueError("sources.official_updates.sites 必须是数组")
    for index, site in enumerate(sites):
        path = f"sources.official_updates.sites[{index}]"
        if not isinstance(site, dict) or not str(site.get("name", "")).strip():
            raise ValueError(f"{path}.name 不能为空")
        if site.get("parser") not in {"anthropic", "kimi", "qwen", "deepseek"}:
            raise ValueError(f"{path}.parser 不受支持")
        _http_url(site.get("url"), f"{path}.url")
        if not isinstance(site.get("fetch_content", False), bool):
            raise ValueError(f"{path}.fetch_content 必须是布尔值")
        _positive_int(site.get("max_items", 8), f"{path}.max_items", maximum=30)
        _positive_int(site.get("min_parsed_items", 1), f"{path}.min_parsed_items", maximum=100)

    collection_workers = cfg.get("collection_workers", 5)
    _positive_int(collection_workers, "collection_workers", maximum=20)

    http = cfg.get("http", {})
    if not isinstance(http, dict):
        raise ValueError("http 必须是对象")
    _positive_int(
        http.get("connect_timeout_seconds", 5),
        "http.connect_timeout_seconds",
        maximum=120,
    )
    _positive_int(
        http.get("read_timeout_seconds", 30),
        "http.read_timeout_seconds",
        maximum=300,
    )
    http_retries = http.get("retries", 2)
    if (
        isinstance(http_retries, bool)
        or not isinstance(http_retries, int)
        or not 0 <= http_retries <= 5
    ):
        raise ValueError("http.retries 必须是 0~5 的整数")


def load_config() -> dict:
    load_dotenv(PROJECT_ROOT / ".env")
    with open(PROJECT_ROOT / "config.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    validate_config(cfg)
    cfg["_root"] = str(PROJECT_ROOT)
    return cfg


def get_api_key() -> str:
    key = os.environ.get("LLM_API_KEY", "").strip()
    if not key or key.startswith("sk-xxxx"):
        raise RuntimeError(
            "未配置 API key：请复制 .env.example 为 .env 并填入 LLM_API_KEY"
        )
    return key
