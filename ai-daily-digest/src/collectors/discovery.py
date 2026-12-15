"""Public APIs for developer posts, AI products, model cards and project releases."""
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from time import perf_counter
from urllib.parse import urlsplit

import feedparser
from bs4 import BeautifulSoup

from ..content_extractor import extract_text_from_url
from ..editorial import has_community_ai_context, has_sufficient_source
from ..http_client import get as http_get
from ..models import NewsItem
from ..utils import canonical_url, report_end_utc, safe_http_url

log = logging.getLogger(__name__)
HEADERS = {"User-Agent": "ai-daily-digest/1.0"}
MODEL_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*")


def _get(cfg, url, **params):
    response = http_get(url, cfg=cfg, headers=HEADERS, params=params, timeout=(5, 10), retries=0)
    response.raise_for_status()
    return response


def _json_list(cfg, url, **params):
    rows = _get(cfg, url, **params).json()
    if not isinstance(rows, list):
        raise ValueError("expected a list")
    return [row for row in rows if isinstance(row, dict)]


def _stamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp.astimezone(UTC) if stamp.tzinfo is not None else None


def _is_recent(stamp, window):
    return stamp is not None and window[0] <= stamp <= window[1]


def _plain(html):
    return BeautifulSoup(html or "", "html.parser").get_text(" ", strip=True)


def _dev(cfg, settings, window, limit):
    rows = []
    failed = 0
    tags = settings.get("dev_tags", ["llm"])
    for tag in tags:
        try:
            rows.extend(_json_list(cfg, "https://dev.to/api/articles", tag=tag, per_page=12))
        except Exception as exc:
            failed += 1
            log.warning("DEV 标签 [%s] 拉取失败: %s", tag, type(exc).__name__)
    unique = {row["id"]: row for row in rows if type(row.get("id")) is int}
    items = []
    for row in unique.values():
        stamp = _stamp(row.get("published_at"))
        url = safe_http_url(row.get("url"))
        title = str(row.get("title") or "").strip()
        if (not _is_recent(stamp, window) or not url or not title
                or urlsplit(url).hostname != "dev.to"):
            continue
        reactions = row.get("positive_reactions_count") or 0
        comments = row.get("comments_count") or 0
        items.append(NewsItem(
            f"devto:{row['id']}", "community", title, url, "DEV Community",
            text=_plain(row.get("description"))[:2400], score=reactions + comments,
            meta={"published_at": stamp.isoformat(), "points": reactions, "comments": comments,
                  "discussion_url": url},
        ))
    ranked = sorted(items, key=lambda item: (item.score, item.meta["published_at"]), reverse=True)
    picks = []
    for item in ranked[:limit * 2]:
        try:
            article = _get(cfg, f"https://dev.to/api/articles/{item.id.split(':')[1]}").json()
            body = _plain(article.get("body_html")) or article.get("body_markdown", "")
            if body:
                item.text = body[:5000]
        except Exception as exc:
            log.info("DEV 正文未取得 [%s]: %s", item.id, type(exc).__name__)
        if has_community_ai_context(item.title, item.text) and has_sufficient_source(item, 60):
            picks.append(item)
        if len(picks) >= limit:
            break
    state = "failed" if failed and failed == len(tags) else "partial" if failed else None
    return picks, len(unique), state


def _content_cfg(cfg):
    return {**cfg, "http": {**cfg.get("http", {}), "read_timeout_seconds": 8}}


def _product_hunt(cfg, settings, window, limit):
    feed = feedparser.parse(_get(cfg, "https://www.producthunt.com/feed").content)
    if not feed.entries and (not feed.version or feed.bozo):
        return [], 0, "parse_error"
    items = []
    homepages = {}
    for entry in feed.entries:
        updated = entry.get("updated_parsed") or entry.get("published_parsed")
        stamp = datetime(*updated[:6], tzinfo=UTC) if updated else None
        url = safe_http_url(entry.get("link"))
        title = entry.get("title", "").strip()
        summary = BeautifulSoup(entry.get("summary", ""), "html.parser")
        body = re.split(r"\bDiscussion\s*\|\s*Link\b",
                        summary.get_text(" ", strip=True), maxsplit=1)[0].strip()
        if (not _is_recent(stamp, window) or not url or not title
                or urlsplit(url).hostname not in {"www.producthunt.com", "producthunt.com"}
                or not has_community_ai_context(title, body)):
            continue
        meta = {"activity_at": stamp.isoformat(), "discussion_url": url}
        if published := entry.get("published_parsed"):
            meta["published_at"] = datetime(*published[:6], tzinfo=UTC).isoformat()
        item = NewsItem(
            f"producthunt:{canonical_url(url)}", "community", title, url, "Product Hunt",
            text=body[:2400], meta=meta,
        )
        items.append(item)
        for anchor in summary.select("a[href]"):
            if anchor.get_text(strip=True).casefold() == "link":
                homepages[item.id] = anchor["href"]
                break
    items.sort(key=lambda item: item.meta["activity_at"], reverse=True)
    picks = []
    for item in items[:limit * 2]:
        homepage = homepages.get(item.id)
        if homepage and (body := extract_text_from_url(
            homepage, _content_cfg(cfg), min_chars=100,
        )):
            item.text += "\n\n" + body[:2200]
        if has_sufficient_source(item, 60):
            picks.append(item)
        if len(picks) >= limit:
            break
    return picks, len(feed.entries), None


def _hf_models(cfg, settings, window, limit):
    rows = _json_list(cfg, "https://huggingface.co/api/models", pipeline_tag="text-generation",
                      sort="trendingScore", limit=40)
    items = []
    attempts = 0
    for row in rows:
        model_id = row.get("id")
        stamp = _stamp(row.get("createdAt"))
        tags = {tag.casefold() for tag in row.get("tags") or [] if isinstance(tag, str)}
        if (not isinstance(model_id, str) or not MODEL_ID.fullmatch(model_id)
                or not _is_recent(stamp, window)
                or tags & {"gguf", "gptq", "awq", "adapter", "merge", "lora"}
                or any(tag.startswith("base_model:quantized:") for tag in tags)):
            continue
        url = "https://huggingface.co/" + model_id
        if attempts >= limit * 2:
            break
        attempts += 1
        try:
            card = _get(cfg, url + "/raw/main/README.md").text
            card = re.sub(r"\A---\s*\n.*?\n---\s*", "", card, count=1, flags=re.DOTALL)
            if len(card.strip()) < 100:
                continue
        except Exception as exc:
            log.info("模型卡未取得 [%s]: %s", model_id, type(exc).__name__)
            continue
        items.append(NewsItem(
            f"hf-model:{model_id}", "industry", f"{model_id} 模型仓库上新",
            url, "Hugging Face Hub", text=card[:5000], score=row.get("likes") or 0,
            meta={"published_at": stamp.isoformat()},
        ))
        if len(items) >= limit:
            break
    return items, len(rows), None


def _release_source(cfg, repo, window):
    rows = _json_list(cfg, f"https://api.github.com/repos/{repo}/releases", per_page=8)
    items = []
    for row in rows:
        stamp = _stamp(row.get("published_at"))
        url = safe_http_url(row.get("html_url"))
        tag = str(row.get("tag_name") or "").strip()
        body = str(row.get("body") or "").strip()
        release_path = f"/{repo.casefold()}/releases/tag/"
        if (not _is_recent(stamp, window) or not url or not tag or not body
                or row.get("draft") or row.get("prerelease")
                or urlsplit(url).hostname != "github.com"
                or not urlsplit(url).path.casefold().startswith(release_path)):
            continue
        project = {"claude-code": "Claude Code", "gemini-cli": "Gemini CLI"}.get(
            repo.split("/")[-1], repo.split("/")[-1],
        )
        version = tag.removeprefix("rust-") if project == "codex" else tag
        title = f"{project} {version} released"
        items.append(NewsItem(
            f"gh-release:{repo}:{tag}", "github", title, url, f"GitHub Releases · {repo}",
            text=f"{repo} 的 LLM 工具版本更新。\n\n{body[:5000]}",
            meta={"published_at": stamp.isoformat(), "first_party": True,
                  "repo": repo, "activity_kind": "正式发布"},
        ))
    return items, len(rows), None


def _activity_source(cfg, repo, window):
    """GitHub's issues list includes PRs. A closed PR alone is not evidence of a merge."""
    rows = _json_list(
        cfg, f"https://api.github.com/repos/{repo}/issues", state="all",
        sort="updated", direction="desc", since=window[0].isoformat(), per_page=100,
    )
    best = {}
    for row in rows:
        stamp = _stamp(row.get("updated_at"))
        number = row.get("number")
        author = row.get("user") or {}
        title = " ".join(str(row.get("title") or "").split())
        body = re.sub(r"<!--.*?-->", "", str(row.get("body") or ""), flags=re.S).strip()
        if (not _is_recent(stamp, window) or type(number) is not int or number <= 0
                or not title or len(body) < 80 or author.get("type") == "Bot"
                or row.get("draft") or re.match(r"^(?:chore|docs|ci|deps)(?:\(|:)", title, re.I)):
            continue
        comments = row.get("comments") or 0
        votes = (row.get("reactions") or {}).get("+1", 0)
        if type(comments) is not int or type(votes) is not int:
            continue
        score = comments + votes
        is_pr = "pull_request" in row
        merged = _stamp((row.get("pull_request") or {}).get("merged_at"))
        if is_pr and _is_recent(merged, window):
            kind, stamp = "PR 已合并", merged
        elif row.get("state") == "open" and not merged:
            if score < (1 if is_pr else 3):
                continue
            kind = "PR 待合并" if is_pr else "Issue 反馈"
        else:
            continue
        path = "pull" if is_pr else "issues"
        url = f"https://github.com/{repo}/{path}/{number}"
        if row.get("html_url", "").casefold() != url.casefold():
            continue
        rank = score, stamp
        if kind in best and best[kind][0] >= rank:
            continue
        best[kind] = rank, NewsItem(
            f"gh-activity:{repo}:{number}", "tools", f"{repo} #{number} · {title}",
            url, f"GitHub 动态 · {repo}", text=f"{kind} · {repo} #{number}\n{body[:3000]}",
            score=score, meta={"repo": repo, "activity_kind": kind, "comments": comments,
                               "activity_at": stamp.isoformat()},
        )
    return [item for _, item in best.values()], len(rows), None


def collect(cfg, today):
    settings = cfg["sources"].get("discovery", {})
    if not settings.get("enabled", False):
        return []
    end = min(datetime.now(UTC), report_end_utc(today, cfg.get("timezone", "Asia/Shanghai")))
    window = end - timedelta(hours=settings.get("lookback_hours", 48)), end
    sources = [
        ("DEV Community", "community", _dev, (cfg, settings, window, settings.get("dev_limit", 5))),
        ("Product Hunt", "community", _product_hunt,
         (cfg, settings, window, settings.get("product_hunt_limit", 3))),
        ("Hugging Face Hub", "industry", _hf_models,
         (cfg, settings, window, settings.get("hf_model_limit", 4))),
    ]
    enabled = cfg["sections"]
    track = "tools" in enabled and enabled["tools"].get("enabled", True)
    for repo in settings.get("release_repos", []):
        sources.append((f"GitHub Releases · {repo}", "tools" if track else "github",
                        _release_source, (cfg, repo, window)))
        if track:
            sources.append((f"GitHub 动态 · {repo}", "tools", _activity_source,
                            (cfg, repo, window)))

    def run(source):
        name, section, fetch, args = source
        if section not in enabled or not enabled[section].get("enabled", True):
            return name, [], {"status": "disabled", "section": section}
        started = perf_counter()
        try:
            found, received, state = fetch(*args)
            for item in found:
                item.section = section
            return name, found, {
                "status": state or ("ok" if found else "empty"), "section": section,
                "received_items": received, "duration_ms": round((perf_counter() - started) * 1000),
            }
        except Exception as exc:
            log.warning("来源 [%s] 拉取失败: %s", name, type(exc).__name__)
            return name, [], {
                "status": "failed", "section": section, "error_type": type(exc).__name__,
                "duration_ms": round((perf_counter() - started) * 1000),
            }

    sites, items, releases = {}, [], []
    with ThreadPoolExecutor(max_workers=5, thread_name_prefix="discovery") as pool:
        for name, found, status in pool.map(run, sources):
            sites[name] = status
            (releases if name.startswith("GitHub Releases · ") else items).extend(found)
    releases.sort(key=lambda item: item.meta["published_at"], reverse=True)
    items.extend(releases[:settings.get("release_limit", 6)])
    cfg.setdefault("_collector_status", {})["discovery"] = {"sites": sites}
    return items
