"""大模型每日早报生成器 — 流水线入口。

用法:
    python -m src.main             # 完整流程（需要 .env 中的 LLM_API_KEY）
    python -m src.main --no-llm    # 跳过大模型摘要，仅测试抓取和渲染
    python -m src.main --date 2026-07-10
"""
import argparse
import logging
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from time import perf_counter
from zoneinfo import ZoneInfo

from .collectors import (
    arxiv_papers,
    cn_authors,
    community_sources,
    discovery,
    github_trending,
    hackernews,
    hf_papers,
    last30days_sources,
    official_updates,
    rss_news,
    x_twscrape,
)
from .config import get_api_key, load_config
from .editorial import (
    apply_quality_scores,
    collapse_near_duplicates,
    collapse_translated_reports,
    filter_noise_items,
    normalize_engagement,
    prioritize_tools,
    quality_sort_key,
)
from .events import annotate_event, merge_event_sources
from .renderer import (
    check_template,
    must_read_items,
    render,
    selected_items,
    write_json,
    write_status,
)
from .run_diagnostics import mark_dropped, rejected_candidates, write_editorial_log
from .seen_ledger import SeenLedger
from .selection_replay import snapshot
from .summarizer import Summarizer
from .topics import paper_topic_sections, route_paper_topics
from .utils import canonical_url, safe_http_url, take_with_source_limit

COLLECTORS = {
    "hf_papers": (hf_papers.collect, {"papers"}),
    "arxiv": (arxiv_papers.collect, {"arxiv"}),
    "github": (github_trending.collect, {"github"}),
    "official_updates": (official_updates.collect, {"industry"}),
    "rss": (rss_news.collect, {"industry", "media", "reading"}),
    "hackernews": (hackernews.collect, {"community"}),
    "community_sources": (community_sources.collect, {"community"}),
    "discovery": (discovery.collect, {"community", "industry", "github", "tools"}),
    "last30days": (last30days_sources.collect, {"community", "community_cn"}),
    "cn_authors": (cn_authors.collect, {"community_cn"}),
    "x_twscrape": (x_twscrape.collect, {"community"}),
}


def setup_logging(root: Path):
    # Windows 控制台默认 GBK，中文日志会乱码
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    log_dir = root / "logs"
    log_dir.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            RotatingFileHandler(
                log_dir / "run.log", maxBytes=5 * 1024 * 1024,
                backupCount=5, encoding="utf-8",
            ),
        ],
        force=True,
    )


def collect_all(cfg: dict, report_date) -> tuple[list, dict]:
    """并发执行独立数据源，按注册顺序稳定合并结果，并返回每个采集器的产出诊断。

    诊断信息会写进 run-status.json：采集器静默返回 0 条（例如 arXiv 被限流）
    和「板块本来就没内容」在最终结果里无法区分，只看板块数会让故障烂很久。
    """
    log = logging.getLogger("main")
    enabled = {
        key for key, section in cfg["sections"].items()
        if section.get("enabled", True)
    }
    # 仅启用论文专题时，两个论文采集器也要运行。
    topic_sections = paper_topic_sections(cfg)
    selected = {
        name: collect
        for name, (collect, sections) in COLLECTORS.items()
        if ((sections | topic_sections) if name in {"arxiv", "hf_papers"} else sections) & enabled
    }
    results = {}
    cfg["_collector_status"] = {}
    failed, durations = [], {}
    workers = min(cfg.get("collection_workers", 5), max(1, len(selected)))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="collector") as pool:
        futures = {
            pool.submit(collect, cfg, report_date): (name, perf_counter())
            for name, collect in selected.items()
        }
        for future in as_completed(futures):
            name, started = futures[future]
            try:
                got = future.result()
                results[name] = got
                log.info("[%s] 采集到 %d 条", name, len(got))
            except Exception:
                results[name] = []
                failed.append(name)
                log.exception("[%s] 采集器异常，跳过", name)
            finally:
                elapsed = perf_counter() - started
                durations[name] = round(elapsed * 1000)
                log.info("[%s] 采集耗时 %.2fs", name, elapsed)

    empty = sorted(name for name in selected if not results.get(name))
    if empty:
        log.warning("以下采集器本次没有产出：%s", "、".join(empty))
    diagnostics = {
        "source_status": dict(cfg["_collector_status"]),
        "collector_counts": {name: len(results.get(name, [])) for name in selected},
        "collector_duration_ms": durations,
        "failed_collectors": sorted(failed),
        "empty_collectors": empty,
    }
    return [item for name in selected for item in results.get(name, [])], diagnostics


def section_collection_notes(cfg: dict, items: list, diagnostics: dict) -> dict[str, str]:
    """Summarize known collection outcomes for sections with no published entries."""
    counts = Counter(item.section for item in items)
    failures = set(diagnostics.get("failed_collectors", []))
    status = diagnostics.get("source_status", {})
    attempted = diagnostics.get("collector_counts", {})
    topics = paper_topic_sections(cfg)
    notes = {}
    for section in cfg["sections"]:
        if counts[section]:
            notes[section] = f"采集到 {counts[section]} 条，选稿后无入选内容"
            continue
        sources = [
            name for name, (_, sections) in COLLECTORS.items()
            if name in attempted and (
                section in sections or (section in topics and name in {"arxiv", "hf_papers"})
            )
        ]
        if not sources:
            continue
        states = [status.get(name, {}).get("status") for name in sources]
        if "rss" in sources:
            feeds = status.get("rss", {}).get("feeds", {})
            states.extend(
                feeds.get(feed["name"], {}).get("status")
                for feed in cfg.get("sources", {}).get("rss", {}).get("feeds", [])
                if feed.get("section", "industry") == section
            )
        if "official_updates" in sources:
            sites = status.get("official_updates", {}).get("sites", {})
            states.extend(site.get("status") for site in sites.values())
        for collector in ("community_sources", "discovery", "last30days"):
            if collector in sources:
                sites = status.get(collector, {}).get("sites", {})
                states.extend(site.get("status") for site in sites.values()
                              if site.get("section", "community") == section)
        if any(name in failures for name in sources) or set(states) & {
            "failed", "partial", "parse_error",
        }:
            notes[section] = "有来源采集异常，本期未取得候选"
        elif all(state == "historical_unsupported" for state in states):
            notes[section] = "来源不支持历史日期回补"
        else:
            notes[section] = "本期采集未取得候选"
    return notes


def deduplicate(items: list, enabled_sections: set[str], *, match_events: bool = False) -> list:
    """过滤禁用板块/危险 URL，并按 ID 与规范化 URL 去重。"""
    ids, urls, deduped, valid = {}, {}, [], []
    for item in items:
        if item.section not in enabled_sections:
            item.meta["selection_stage"] = "section_disabled"
            continue
        safe_url = safe_http_url(item.url)
        if safe_url is None:
            logging.getLogger("main").warning("跳过非 HTTP(S) 链接: %s", item.url)
            item.meta["selection_stage"] = "invalid_url"
            continue
        item.url = safe_url
        if match_events:
            annotate_event(item)
        valid.append(item)
    ordered = sorted(valid, key=lambda value: (
        value.section != "papers" and value.source != "HF Papers",
        not (value.meta.get("event_key") and value.meta.get("first_party")),
    ))
    for item in ordered:
        url_key = canonical_url(item.url)
        if lead := ids.get(item.id) or urls.get(url_key):
            item.meta.update(selection_stage="merged_id_or_url", merged_into=id(lead))
            if item.meta.get("event_key") and item.meta["event_key"] == lead.meta.get("event_key"):
                merge_event_sources(lead, item)
            continue
        ids[item.id] = item
        urls[url_key] = item
        deduped.append(item)
    return deduped


def collapse_cross_source(cfg: dict, items: list) -> list:
    """按配置折叠跨板块近似条目；关闭开关时保持原列表不变。"""
    cross_source = cfg.get("dedup", {}).get("cross_source", {})
    if not cross_source.get("enabled", True):
        return items
    return collapse_near_duplicates(
        items,
        similarity=cross_source.get("similarity", 0.6),
    )


def trim_items(cfg: dict, items: list) -> list:
    """按板块限制进入 LLM 的条目数，禁用板块不产生调用成本。"""
    trimmed = []
    for key, sec_cfg in cfg["sections"].items():
        if not sec_cfg.get("enabled", True):
            continue
        section_items = [item for item in items if item.section == key]
        cap = sec_cfg.get("limit", 8) * 2
        if section_items and "engagement_percentile" in section_items[0].meta:
            section_items.sort(
                key=lambda item: (quality_sort_key(item), item.meta.get("relevance_score", 0)),
                reverse=True,
            )
        elif any(item.score for item in section_items):
            section_items.sort(key=lambda item: item.score, reverse=True)
        if key == "tools":
            section_items = prioritize_tools(section_items)
        max_per_source = sec_cfg.get("max_per_source")
        if max_per_source:
            section_items = take_with_source_limit(
                section_items, cap, max_per_source * 2,
            )
        trimmed.extend(section_items[:cap])
    return trimmed


def apply_no_llm_fallback(items: list) -> None:
    for item in items:
        item.meta["summary_status"] = "raw"
        text = " ".join(item.text.split())
        item.summary_zh = text if len(text) <= 360 else text[:359].rstrip() + "…"
        item.importance = 3


def run_checks(cfg: dict, require_api_key: bool) -> None:
    """验证配置、模板和可选的 LLM 凭据，不执行网络请求。"""
    check_template()
    if require_api_key:
        get_api_key()
    root = Path(cfg["_root"])
    if not root.is_dir():
        raise RuntimeError(f"项目目录不存在: {root}")


def main():
    parser = argparse.ArgumentParser(description="LLM 每日早报生成器")
    parser.add_argument("--no-llm", action="store_true",
                        help="跳过大模型摘要（测试抓取和渲染用）")
    parser.add_argument("--date", help="指定报告日期 YYYY-MM-DD，默认今天")
    parser.add_argument("--check", action="store_true",
                        help="只检查配置、模板与凭据，不访问网络")
    args = parser.parse_args()

    cfg = load_config()
    root = Path(cfg["_root"])
    setup_logging(root)
    log = logging.getLogger("main")

    if args.check:
        run_checks(cfg, require_api_key=not args.no_llm)
        print("健康检查通过")
        return

    tz = ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))
    if args.date:
        try:
            report_date = datetime.strptime(args.date, "%Y-%m-%d").replace(tzinfo=tz)
        except ValueError as exc:
            parser.error(f"--date 必须是有效的 YYYY-MM-DD: {exc}")
    else:
        report_date = datetime.now(tz)
    # 跨天去重与 latest.html 一样只对当天报告生效：历史回补不得污染实时台账。
    is_current = report_date.date() == datetime.now(tz).date()
    live_diagnostics = is_current and not args.no_llm
    log.info("===== 开始生成 %s 早报 =====", report_date.strftime("%Y-%m-%d"))

    # 1. 抓取（单源失败不影响整体）
    pipeline_started = perf_counter()
    items, diagnostics = collect_all(cfg, report_date.date())

    if not items:
        log.error("所有来源均无数据，退出")
        diagnostics["source_health"] = write_editorial_log(
            cfg, report_date.date(), diagnostics, [], [], [], live=live_diagnostics, success=False,
        )
        write_status(
            cfg,
            {
                "status": "failed",
                "report_date": report_date.strftime("%Y-%m-%d"),
                "reason": "所有来源均无数据",
                **diagnostics,
                "duration_seconds": round(perf_counter() - pipeline_started, 2),
            },
        )
        sys.exit(1)

    # 1.5 论文专题分流：标题命中关键词的论文改归专属板。
    route_paper_topics(cfg, items)

    # 2. 跨板块去重（HF Papers 与 arXiv 共享 arxiv:<id>，优先保留 papers 板块）
    enabled_sections = {
        key for key, section in cfg["sections"].items()
        if section.get("enabled", True)
    }
    match_events = cfg.get("dedup", {}).get("cross_source", {}).get("enabled", True)
    deduped = deduplicate(items, enabled_sections, match_events=match_events)
    normalize_engagement(deduped)
    apply_quality_scores(deduped)
    log.info("去重后共 %d 条（原 %d 条）", len(deduped), len(items))

    # 2.1 跨来源近似去重：在预裁剪前及时移除同一事件的重复卡片。
    before_cross_source = len(deduped)
    deduped = collapse_cross_source(cfg, deduped)
    log.info("跨来源近似去重后 %d 条（原 %d 条）", len(deduped), before_cross_source)

    # 2.5 跨天去重：滤掉近一周已在早报中展示过的条目（仅当天报告）
    dedup_cfg = cfg.get("dedup", {})
    ledger = None
    if is_current and dedup_cfg.get("enabled", True):
        ledger = SeenLedger(
            Path(cfg["_root"]) / "history" / "seen-items.json",
            dedup_cfg.get("window_days", 7),
        )
        before = len(deduped)
        unseen = ledger.filter_unseen(deduped, report_date.date())
        mark_dropped(deduped, unseen, "seen_in_previous_issue")
        deduped = unseen
        log.info("跨天去重后 %d 条（原 %d 条）", len(deduped), before)

    # 3. 先排除弱相关与缺少素材的内容，避免高热度噪声占掉预裁剪名额。
    before_quality = len(deduped)
    filtered = filter_noise_items(cfg, deduped, stage="pre_llm")
    replay = {"pre_llm": snapshot(deduped, filtered)} if live_diagnostics else {}
    mark_dropped(deduped, filtered, "pre_summary_quality")
    deduped = filtered
    pre_quality_dropped = before_quality - len(deduped)
    log.info("质量过滤后送入摘要 %d 条（原 %d 条）", len(deduped), before_quality)
    # 每板块最多保留 limit*2 条，控制 token 消耗。
    candidates = trim_items(cfg, deduped)
    mark_dropped(deduped, candidates, "summary_candidate_limit")
    deduped = candidates
    log.info("预裁剪后送入摘要 %d 条", len(deduped))

    # 4. 生成单条摘要；必读从质量过滤后的最终展示条目选取，不再额外调用模型。
    if args.no_llm:
        log.info("--no-llm：跳过摘要，条目以原文展示")
        apply_no_llm_fallback(deduped)
    else:
        source_only = [item for item in deduped if item.meta.get("short_source")]
        apply_no_llm_fallback(source_only)
        summarizer = Summarizer(cfg)
        summarizer.summarize_items([item for item in deduped if not item.meta.get("short_source")])
        diagnostics["summary_status"] = {
            "generated_items": sum(
                item.meta.get("summary_status") == "generated" for item in deduped
            ),
            "fallback_items": sum(
                item.meta.get("summary_status") == "fallback" for item in deduped
            ),
            "budget_exhausted": summarizer.budget_exhausted,
        }
    apply_quality_scores(deduped)
    before_post_quality = len(deduped)
    filtered = filter_noise_items(cfg, deduped, stage="post_llm")
    if live_diagnostics:
        replay["post_llm"] = snapshot(deduped, filtered)
    mark_dropped(deduped, filtered, "post_summary_quality")
    deduped = filtered
    post_quality_dropped = before_post_quality - len(deduped)
    log.info("摘要后质量过滤 %d 条（原 %d 条）", len(deduped), before_post_quality)
    if match_events and not args.no_llm:
        deduped = collapse_translated_reports(deduped)

    # 5. 渲染输出
    published = selected_items(cfg, deduped)
    must_reads = must_read_items(cfg, deduped)
    diagnostics["editorial_checks"] = {
        "with_related_sources": sum(bool(i.meta.get("related_sources")) for i in published),
        "follow_ups": sum(bool(i.meta.get("follow_up_date")) for i in published),
        "must_read_claim_warnings": sum(bool(i.meta.get("claim_warning")) for i in published),
    }
    mark_dropped(deduped, published, "section_limit")
    out_path = render(
        cfg, deduped, [], report_date,
        update_latest=is_current,
        section_notes=section_collection_notes(cfg, items, diagnostics),
        rejected=rejected_candidates(cfg, items, published),
    )
    diagnostics["source_health"] = write_editorial_log(
        cfg, report_date.date(), diagnostics, items, published, must_reads,
        live=live_diagnostics, success=True, eligible=deduped,
    )
    if replay:
        write_json(root / "history" / "selection-replay" / f"{report_date:%Y-%m-%d}.json", replay)

    # 6. 把本期真正展示的条目登记进跨天去重台账，供后续几天抑制重复
    if ledger is not None:
        ledger.record(published, report_date.date())
        ledger.prune(report_date.date())
        ledger.save_safely()

    duration = round(perf_counter() - pipeline_started, 2)
    write_status(
        cfg,
        {
            "status": "success",
            "report_date": report_date.strftime("%Y-%m-%d"),
            "output": str(out_path),
            "latest_updated": is_current,
            "no_llm": args.no_llm,
            "collected_items": len(items),
            "render_candidates": len(deduped),
            "quality_filtered_items": {
                "pre_llm": pre_quality_dropped,
                "post_llm": post_quality_dropped,
            },
            "published_items": len(published),
            "supplemental_items": sum(bool(item.meta.get("coverage_note")) for item in published),
            "must_reads": len(must_reads),
            **diagnostics,
            "section_counts": {
                key: sum(item.section == key for item in deduped)
                for key in cfg["sections"]
            },
            "duration_seconds": duration,
        },
    )
    log.info("===== 完成: %s =====", out_path)
    log.info("流水线总耗时 %.2fs", duration)
    print(f"\n早报已生成: {out_path}")


if __name__ == "__main__":
    main()
