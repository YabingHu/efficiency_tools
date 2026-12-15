"""Private per-edition selection logs and source-health summaries."""
import json
import logging
import os
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from .editorial import has_sufficient_source, source_content
from .models import NewsItem
from .renderer import write_json
from .utils import safe_http_url

log = logging.getLogger(__name__)
HEALTHY = {"ok", "empty", "stale"}
FAILED = {"failed", "partial", "undated", "invalid_credentials", "parse_error", "missing_runtime"}
COLLECTOR_NAMES = {
    "hackernews": "Hacker News", "x_twscrape": "X", "github": "GitHub Trending",
    "arxiv": "arXiv", "hf_papers": "HF Papers",
}
SELECTION_STAGES = {
    "section_disabled": "所属板块未启用",
    "invalid_url": "没有可用的原文链接",
    "merged_id_or_url": "与另一条稿件重复",
    "merged_event": "合并到同一事件的其他稿件",
    "seen_in_previous_issue": "近期已刊出",
    "pre_summary_quality": "摘要前筛选未通过",
    "summary_candidate_limit": "未进入摘要候选配额",
    "post_summary_quality": "摘要后筛选未通过",
    "section_limit": "未进入板块展示配额",
}
SUMMARY_STATES = {"generated": "已生成", "fallback": "已降级", "raw": "跳过生成"}


def mark_dropped(before: list[NewsItem], after: list[NewsItem], reason: str) -> None:
    kept = {id(item) for item in after}
    for item in before:
        if id(item) not in kept:
            item.meta.setdefault("selection_stage", reason)


def _health_statuses(diagnostics: dict) -> dict[str, str]:
    statuses = {name: "failed" for name in diagnostics.get("failed_collectors", [])}
    statuses.update({
        name: "ok" for name, count in diagnostics.get("collector_counts", {}).items() if count
    })
    for collector, details in diagnostics.get("source_status", {}).items():
        if details.get("status"):
            statuses[collector] = details["status"]
        for group in ("feeds", "sites"):
            for name, entry in details.get(group, {}).items():
                statuses[f"{collector} / {name}"] = entry["status"]
    return {name: state for name, state in statuses.items() if state in HEALTHY | FAILED}


def source_funnel(diagnostics, items, eligible, selected):
    """Count distinct collection and editorial stages by the displayed source name."""
    leaves = {}
    for collector, details in diagnostics.get("source_status", {}).items():
        for group in ("feeds", "sites"):
            leaves.update(details.get(group, {}))
        if collector in COLLECTOR_NAMES:
            leaves[COLLECTOR_NAMES[collector]] = details
        if collector == "cn_authors":
            platforms = defaultdict(list)
            for author in details.get("authors", []):
                platforms[author["platform"]].append(author)
            for platform, authors in platforms.items():
                name = {"weibo": "微博", "zhihu": "知乎"}.get(platform, platform)
                counts = [entry.get("received_items") for entry in authors]
                leaves[name] = {
                    "status": "partial" if any(entry["status"] in FAILED for entry in authors)
                    else "ok" if any(entry.get("accepted") for entry in authors) else "empty",
                    "received_items": sum(value for value in counts if type(value) is int)
                    if any(type(value) is int for value in counts) else None,
                }
    failures = set(diagnostics.get("failed_collectors", []))
    for collector, count in diagnostics.get("collector_counts", {}).items():
        if collector in COLLECTOR_NAMES:
            name = COLLECTOR_NAMES[collector]
            default = {
                "status": "failed" if collector in failures else "ok" if count else "empty",
            }
            elapsed = diagnostics.get("collector_duration_ms", {}).get(collector)
            leaves[name] = {"duration_ms": elapsed, **leaves.get(name, default)}

    collected = Counter(item.source for item in items)
    with_body = Counter(item.source for item in items if has_sufficient_source(item, 1))
    qualified = Counter(item.source for item in eligible)
    published = Counter(item.source for item in selected)
    losses = defaultdict(Counter)
    for item in items:
        if stage := item.meta.get("selection_stage"):
            losses[item.source][stage] += 1
    return {
        name: {
            "status": leaves.get(name, {}).get("status", "ok"),
            "received": leaves.get(name, {}).get("received_items"),
            "duration_ms": leaves.get(name, {}).get("duration_ms"),
            "error_type": leaves.get(name, {}).get("error_type"),
            "candidates": collected[name], "with_body": with_body[name],
            "qualified": qualified[name], "published": published[name],
            "dropped": dict(sorted(losses[name].items())),
        }
        for name in sorted(leaves.keys() | collected.keys())
    }


def _source_health(directory: Path, today: date, statuses: dict[str, str], funnel: dict) -> dict:
    """Use prior edition logs so reruns on the same date never double-count."""
    earlier = []
    for offset in range(1, 31):
        day = today - timedelta(days=offset)
        path = directory / f"{day}.json"
        if path.is_file():
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
                outcomes = document["source_outcomes"]
                if isinstance(outcomes, dict):
                    old_funnel = document.get("source_funnel")
                    if not isinstance(old_funnel, dict):
                        old_funnel = {name: {"candidates": count} for name, count in Counter(
                            row["source"] for row in document.get("candidates", [])
                            if isinstance(row, dict) and isinstance(row.get("source"), str)
                        ).items()}
                    earlier.append((day, outcomes, old_funnel))
            except (OSError, ValueError, TypeError, KeyError):
                log.warning("无法读取来源记录 %s", path.name)
    health = {}
    for name, state in sorted(statuses.items()):
        streak = int(state in FAILED)
        if streak:
            for _, previous, _ in earlier:
                if previous.get(name) not in FAILED:
                    break
                streak += 1
        last_success = today if state in HEALTHY else next(
            (day for day, previous, _ in earlier if previous.get(name) in HEALTHY), None,
        )
        health[name] = {
            "status": state,
            "consecutive_failures": streak,
            "last_success": last_success.isoformat() if last_success else None,
        }
    _add_funnel_history(funnel, today, earlier)
    return health


def _add_funnel_history(funnel, today, earlier):
    for name, row in funnel.items():
        last_fetch = today if row["status"] in HEALTHY else next(
            (day for day, _, previous in earlier
             if previous.get(name, {}).get("status") in HEALTHY),
            None,
        )
        last_nonempty = today if row["candidates"] else next(
            (day for day, _, previous in earlier if previous.get(name, {}).get("candidates")),
            None,
        )
        row["last_successful_fetch"] = last_fetch.isoformat() if last_fetch else None
        row["last_nonempty"] = last_nonempty.isoformat() if last_nonempty else None
        streak = int(row["status"] == "empty" and row["received"] == 0)
        if streak:
            for _, _, previous in earlier:
                prior = previous.get(name, {})
                if prior.get("status") != "empty" or prior.get("received") != 0:
                    break
                streak += 1
        row["consecutive_zero_results"] = streak


def _candidate_rows(items: list[NewsItem], selected: list[NewsItem], must_reads: list[NewsItem]):
    keys = {id(item): index for index, item in enumerate(items, 1)}
    shown = {id(item) for item in selected}
    featured = {id(item) for item in must_reads}
    for item in items:
        meta = item.meta
        merged = meta.get("merged_into")
        while merged in keys:
            target = items[keys[merged] - 1]
            next_target = target.meta.get("merged_into")
            if next_target not in keys:
                break
            merged = next_target
        yield {
            "candidate": keys[id(item)],
            "id": item.id,
            "title": item.title,
            "headline": None if meta.get("claim_warning") else meta.get("headline_zh"),
            "url": safe_http_url(item.url),
            "source": item.source,
            "section": item.section,
            "event_key": meta.get("event_key"),
            "merged_into": keys.get(merged),
            "raw_score": item.score,
            "engagement_percentile": meta.get("engagement_percentile"),
            "quality_score": meta.get("quality_score"),
            "quality_reasons": meta.get("quality_reasons", []),
            "importance": item.importance or None,
            "summary_status": meta.get("summary_status"),
            "grounding_status": meta.get("grounding_status"),
            "claim_warning": meta.get("claim_warning"),
            "follow_up_date": meta.get("follow_up_date"),
            "outcome": meta.get("selection_stage", "published" if id(item) in shown else "omitted"),
            "selection_reason": meta.get("selection_reason"),
            "coverage_note": meta.get("coverage_note") if id(item) in shown else None,
            "published": id(item) in shown,
            "must_read": id(item) in featured,
        }


def rejected_candidates(cfg: dict, items: list[NewsItem], selected: list[NewsItem]) -> list[dict]:
    """Build the public selection view from candidate decisions and displayable source material."""
    rows = list(_candidate_rows(items, selected, []))
    groups = defaultdict(list)
    public = [item.source != "X" or item.meta.get("public_post") is True for item in items]
    source_limit = cfg.get("llm", {}).get("max_input_chars_per_item", 2400)
    for row, item, visible in zip(rows, items, public, strict=True):
        if row["published"] or not visible:
            continue
        stage = row["outcome"]
        section = cfg["sections"].get(item.section, {})
        limit = section.get("limit", 8)
        reason = row["selection_reason"]
        if stage == "section_limit":
            reason = f"该板块最多刊出 {limit} 条"
            if section.get("max_per_source"):
                reason += f"，优先兼顾每个来源最多 {section['max_per_source']} 条"
        if stage == "summary_candidate_limit":
            reason = f"该板块最多送 {limit * 2} 条生成摘要"
        merged_title = ""
        if (target := row["merged_into"]) and public[target - 1]:
            merged_title = rows[target - 1]["title"]
        url = row["url"]
        if url and (item.meta.get("link_status") == "rss_only" or "@" in urlsplit(url).netloc):
            url = None
        body = source_content(item)
        published_at = item.meta.get("published_at") or item.meta.get("published") or ""
        groups[item.section].append({
            "title": item.title, "source": item.source, "url": url,
            "date": str(published_at)[:10],
            "stage": SELECTION_STAGES.get(stage, "本期未入选"), "reason": reason,
            "merged_title": merged_title, "previous_date": item.meta.get("previous_report_date"),
            "quality": row["quality_score"], "quality_reasons": row["quality_reasons"],
            "percentile": row["engagement_percentile"],
            "importance": row["importance"], "raw_score": f"{item.score:g}",
            "summary_status": SUMMARY_STATES.get(row["summary_status"], "未生成"),
            "summary": item.summary_zh if row["summary_status"] == "generated" else "",
            "comment": item.comment, "body": body[:source_limit],
            "truncated": len(body) > source_limit,
        })
    return [
        {
            "key": key, "title": cfg["sections"].get(key, {}).get("title", key),
            "entries": groups[key],
        }
        for key in dict.fromkeys((*cfg["sections"], *groups)) if key in groups
    ]


def write_editorial_log(cfg: dict, today: date, diagnostics: dict, items: list[NewsItem],
                        selected: list[NewsItem], must_reads: list[NewsItem], *,
                        live: bool, success: bool, eligible: list[NewsItem] | None = None) -> dict:
    root = Path(cfg["_root"])
    health_dir = root / "history" / "editorial"
    directory = health_dir if live else root / "logs" / "editorial"
    statuses = _health_statuses(diagnostics)
    funnel = source_funnel(
        diagnostics, items, eligible if eligible is not None else selected, selected,
    )
    health = _source_health(health_dir, today, statuses, funnel) if live else {}
    diagnostics["source_funnel"] = funnel
    try:
        write_json(directory / f"{today}.json", {
            "report_date": today.isoformat(),
            "success": success,
            "source_outcomes": statuses,
            "source_health": health,
            "source_funnel": funnel,
            "candidates": list(_candidate_rows(items, selected, must_reads)),
        })
    except OSError as exc:
        log.warning("无法写入选稿日志: %s", exc)
    warnings = [name for name, row in health.items() if row["consecutive_failures"] >= 3]
    empty_warnings = [name for name, row in funnel.items()
                      if row.get("consecutive_zero_results", 0) >= 3]
    if warnings:
        log.warning("连续至少 3 次采集异常：%s", "、".join(warnings))
    if empty_warnings:
        log.warning("连续至少 3 期返回零条：%s", "、".join(empty_warnings))
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path and (warnings or empty_warnings):
        try:
            with Path(summary_path).open("a", encoding="utf-8") as handle:
                handle.write("### 早报来源诊断\n\n")
                for name in warnings:
                    label = name.replace("\n", " ").replace("\r", " ")
                    count = health[name]["consecutive_failures"]
                    handle.write(f"- {label} · 连续 {count} 期异常\n")
                for name in empty_warnings:
                    label = name.replace("\n", " ").replace("\r", " ")
                    count = funnel[name]["consecutive_zero_results"]
                    handle.write(f"- {label} · 连续 {count} 期返回零条\n")
        except OSError as exc:
            log.warning("无法写入 Actions 摘要: %s", exc)
    return health
