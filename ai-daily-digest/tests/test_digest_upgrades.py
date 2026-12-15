import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from src.claims import unsupported_claim
from src.collectors import discovery, rss_news
from src.editorial import collapse_translated_reports
from src.insights import PATTERNS, article_id, build_insights
from src.main import collapse_cross_source
from src.models import NewsItem
from src.renderer import must_read_items, render, selected_items, write_json
from src.seen_ledger import SeenLedger

DAY = date(2026, 12, 15)


def story(uid, title, **meta):
    return NewsItem(uid, "industry", title, f"https://example.com/{uid}", uid,
                    text="A detailed description of this developer tool for AI engineers. " * 4,
                    meta=meta)


def test_named_launch_keeps_official_and_attributed_detail(cfg, tmp_path):
    original = story("official", "Meet Skydive", first_party=True)
    media = story("media", "ChatGPT 推出 Skydive：说句话就替你操作 Mac")
    media.section = "community_cn"
    media.text = "该产品支持实时操作电脑，目前仅限部分订阅用户使用，具体范围见公告。" + media.text
    rumor = story("rumor", "预计明年推出 Skydive")
    other = story("other", "Introducing Skydive Pro")
    items = collapse_cross_source(cfg, [media, original, rumor, other])
    assert items == [original, rumor, other]
    assert "仅限" not in original.text
    assert "仅限" in original.meta["related_sources"][0]["detail"]
    path = render(cfg, items, [], datetime(2026, 12, 15))
    soup = BeautifulSoup(path.read_text(encoding="utf8"), "html.parser")
    assert soup.select_one(".source-detail a")["href"] == media.url
    ledger = SeenLedger(tmp_path / "ledger.json", 7)
    ledger.record([original], DAY)
    assert ledger.filter_unseen([media], DAY + timedelta(days=1)) == []


def test_translated_merge_requires_original_subject_version_and_evidence(tmp_path):
    def covered(uid, title):
        item = story(uid, title, summary_status="generated", grounding_status="verified")
        item.summary_zh = "厂商降低了长期订阅的接口调用费用，按缓存命中率计价，仅影响企业用户。"
        return item
    first = covered("official", "CodeBird 2 pricing changes")
    first.meta["first_party"] = True
    second = covered("news", "CodeBird 2 调整企业定价")
    other = covered("other", "CodeBird 3 调整企业定价")
    third = covered("third", "BlueSky 2 调整企业定价")
    unverified = covered("fourth", "CodeBird 2 新定价")
    unverified.meta["grounding_status"] = "unverified"
    items = [second, first, other, third, unverified]
    assert collapse_translated_reports(items) == items[1:]
    assert first.meta["related_sources"][0]["url"] == second.url
    ledger = SeenLedger(tmp_path / "ledger.json", 7)
    ledger.record([first], DAY)
    assert not ledger.filter_unseen([second], DAY + timedelta(days=1))


def test_tracking_handles_closed_draft_and_stale_pr(cfg, monkeypatch):
    stamp = datetime(2026, 12, 15, 3, tzinfo=UTC)
    repo = "openai/codex"

    def row(n, pr=True, **extra):
        return {
            "number": n, "state": "open", "updated_at": stamp.isoformat(),
            "title": "Improve session persistence", "body": "Support long sessions. " * 6,
            "comments": 5,
            "html_url": f"https://github.com/{repo}/{'pull' if pr else 'issues'}/{n}",
            **({"pull_request": {}} if pr else {}), **extra,
        }
    rows = [row(1), row(2, state="closed"), row(3, draft=True, comments=100),
            row(4, state="closed", pull_request={"merged_at": stamp.isoformat()}),
            row(5, False), row(6, False, comments=1), row(7, user={"type": "Bot"}),
            row(8, state="closed", comments=50, pull_request={"merged_at": "2026-11-10T00:00:00Z"}),
            row(9, comments=90, html_url="https://other.example.com")]
    monkeypatch.setattr(discovery, "_json_list", lambda *args, **kwargs: rows)
    found, received, _ = discovery._activity_source(cfg, repo, (stamp, stamp + timedelta(hours=1)))
    assert received == 9
    assert {i.meta["activity_kind"]: i.id.split(":")[-1] for i in found} == {
        "PR 待合并": "1", "PR 已合并": "4", "Issue 反馈": "5",
    }
    assert selected_items(cfg, found)[0].meta["activity_kind"] == "PR 已合并"


def test_pr_follow_up_once_per_transition(cfg, tmp_path):
    ledger = SeenLedger(tmp_path / "ledger.json", 7)
    pending = story("pr", "Codex PR 12", activity_kind="PR 待合并")
    merged = story("pr", "Codex PR 12", activity_kind="PR 已合并")
    merged.section = "tools"
    ledger.record([pending], DAY)
    tomorrow = DAY + timedelta(days=1)
    assert ledger.filter_unseen([pending, merged], tomorrow) == [merged]
    ledger.record([merged], tomorrow)
    assert ledger.filter_unseen([merged], tomorrow) == [merged]
    assert ledger.filter_unseen([merged], tomorrow + timedelta(days=1)) == []
    page = render(cfg, [merged], [], datetime(2026, 12, 16)).read_text(encoding="utf8")
    assert "重点事件追踪" in page and "PR 已合并" in page and "2026-12-15.html" in page


def test_trends_disambiguate_repo_names_from_topics():
    assert not PATTERNS["编程助手"].search("CopilotKit/OpenBot")
    assert PATTERNS["编程助手"].search("anthropics/claude-code #12")
    assert PATTERNS["编程助手"].search("Codex更新")
    assert not PATTERNS["推理优化"].search("vllm-project/vllm #12 · update dependencies")
    assert PATTERNS["推理优化"].search("vLLM prefix cache")


def test_trends_only_use_published_distinct_events_and_complete_comparison(cfg, tmp_path):
    history = tmp_path / "history"
    history.mkdir()
    items = [story("today", "Codex for teams"), story("second", "Claude Code update")]
    assert not build_insights(history, DAY, items)
    for offset in range(1, 14):
        d = DAY - timedelta(days=offset)
        (history / f"{d}.html").touch()
        candidate = {"id": f"old{offset}", "section": "community", "source": "HN",
                     "published": True, "title": "Copilot release" if offset <= 2 else "Other",
                     "event_key": "release"}
        write_json(history / "editorial" / f"{d}.json", {
            "report_date": str(d), "success": True, "candidates": [
                candidate, dict(candidate, id="reject", event_key=None, published=False),
            ],
        })
    trend, = build_insights(history, DAY, items)
    assert (trend["days"], trend["count"], trend["change"]) == (2, 3, 3)
    assert trend["evidence"][1]["href"] == f"2026-12-14.html#{article_id('old1')}"
    broken = history / "editorial" / "2026-12-05.json"
    broken.write_text(json.dumps({"report_date": 1}))
    assert build_insights(history, DAY, items)[0]["change"] is None
    paper = story("paper", "Research")
    paper.section = "papers"
    page = render(cfg, [paper, *items], [], datetime(2026, 12, 15))
    soup = BeautifulSoup(page.read_text(encoding="utf8"), "html.parser")
    assert soup.select_one(".insight a")["href"] == f"#{article_id('today')}"
    assert [s["id"] for s in soup.select("section")] == ["section-industry", "section-papers-group"]


@pytest.mark.parametrize("brief", ["效率提升 50%。", "费用为 20 美元。", "作者称“效果完美”。",
                                   "已正式上线。"])
def test_front_page_skips_unsupported_claims(cfg, brief):
    item = story("official", "Announcing a preview", first_party=True, quality_score=90,
                 grounding_status="verified", summary_status="generated", brief_zh=brief)
    item.text += "Planning a 20% reduction, coming soon."
    item.summary_zh = "项目方公布了初步实验结果。"
    assert not must_read_items(cfg, [item])
    assert item.meta.get("claim_warning")


def test_numbers_preserve_units_and_direct_quotes():
    item = story("paper", "Model v2.1")
    item.text = "We observed a 2x improvement, $20 for 3 hours. The authors said “initial results”."
    assert not unsupported_claim(item, "作者称“initial results”，提升 2 倍，3 小时 20 美元。")


def test_reading_uses_full_feed_content_and_requires_substance(cfg, monkeypatch):
    feed = {"name": "Essay", "section": "reading", "url": "https://example.com", "ai_only": True}
    cfg["sources"]["rss"]["feeds"] = [feed]
    body = "Developers evaluate LLM inference speed using independent experiments. " * 8
    entry = SimpleNamespace(title="Measurements", summary="Short teaser",
                            content=[{"value": body}], link="https://example.com/blog",
                            published_parsed=(2026, 12, 15, 1, 0, 0))
    monkeypatch.setattr(rss_news, "http_get", lambda *a, **k: SimpleNamespace(
        content=b"", raise_for_status=lambda: None))
    monkeypatch.setattr(rss_news.feedparser, "parse", lambda _: SimpleNamespace(entries=[entry]))
    assert rss_news.collect(cfg, DAY)[0].text == body.strip()
    entry.content = []
    assert not rss_news.collect(cfg, DAY)
