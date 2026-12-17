from datetime import datetime
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from src.models import NewsItem
from src.renderer import must_read_items, render, write_status


def test_render_escapes_content_and_does_not_overwrite_latest_for_history(cfg):
    for key, section in cfg["sections"].items():
        section["enabled"] = key == "industry"
    news = NewsItem(
        id="x", section="industry", title="<script>alert(1)</script>",
        url="https://example.com", source="source", summary_zh="safe",
        importance=3,
    )
    report_date = datetime(2026, 7, 10, tzinfo=ZoneInfo("Asia/Shanghai"))
    path = render(cfg, [news], [], report_date, update_latest=False)
    html = path.read_text(encoding="utf-8")
    assert "&lt;script&gt;" in html
    assert "<script>alert(1)</script>" not in html
    assert 'href="archive.html"' in html
    assert not (path.parent / "latest.html").exists()


def test_render_updates_latest_atomically(cfg):
    report_date = datetime(2026, 7, 17, tzinfo=ZoneInfo("Asia/Shanghai"))
    path = render(cfg, [], [], report_date, update_latest=True)
    latest = path.parent / "latest.html"
    index = path.parent / "index.html"
    assert latest.read_text(encoding="utf-8") == path.read_text(encoding="utf-8")
    assert index.read_text(encoding="utf-8") == path.read_text(encoding="utf-8")
    assert not list(path.parent.glob("*.tmp"))


def test_status_file_is_machine_readable(cfg):
    path = write_status(cfg, {"status": "success", "collected_items": 3})
    assert '"collected_items": 3' in path.read_text(encoding="utf-8")


def test_rss_only_story_opens_escaped_feed_text_instead_of_search_page(cfg):
    news = NewsItem(
        "rss-only", "media", "AI 实验记录", "https://weixin.sogou.com/weixin?type=2&query=AI",
        "机器之心", text="AI 实验配置与复现步骤。" * 30,
        summary_zh="这份实验记录提供了具体配置与实验结果。", importance=5,
        meta={"link_status": "rss_only", "rss_full_text": "第一段\n\n<script>untrusted</script>",
              "quality_score": 90, "grounding_status": "verified"},
    )
    path = render(cfg, [news], [], datetime(2026, 10, 25, tzinfo=ZoneInfo("Asia/Shanghai")),
                  update_latest=False)
    html = path.read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")
    card = soup.select_one("#section-media article")
    detail = card.select_one("details.rss-fulltext")
    assert card.select_one(".title a")["href"] == "#" + detail["id"]
    assert detail.summary.get_text(strip=True) == "展开全文（RSS 未提供原文直链）"
    assert "&lt;script&gt;untrusted&lt;/script&gt;" in html
    assert "<script>untrusted</script>" not in html
    assert not soup.select('a[href*="weixin.sogou.com"]')
    assert not soup.select(".must-read-title")
    assert "target.open = true" in html


def test_render_limits_single_community_source(cfg):
    for key, section in cfg["sections"].items():
        section["enabled"] = key == "community"
    cfg["sections"]["community"]["limit"] = 2
    cfg["sections"]["community"]["max_per_source"] = 1
    items = [
        NewsItem("hn-1", "community", "HN first", "https://example.com/1", "HN", score=100),
        NewsItem("hn-2", "community", "HN second", "https://example.com/2", "HN", score=90),
        NewsItem(
            "lob-1", "community", "Lobsters first", "https://example.com/3",
            "Lobsters", score=10,
        ),
    ]
    path = render(
        cfg, items, [], datetime(2026, 7, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
        update_latest=False,
    )
    html = path.read_text(encoding="utf-8")
    assert "HN first" in html
    assert "Lobsters first" in html
    assert "HN second" not in html


def test_render_collapses_entries_after_configured_initial_count(cfg):
    for key, section in cfg["sections"].items():
        section["enabled"] = key == "industry"
    cfg["sections"]["industry"]["limit"] = 6
    cfg["initial_visible_items"] = 4
    items = [
        NewsItem(
            f"item-{index}", "industry", f"Item {index}",
            f"https://example.com/{index}", "source", importance=3,
        )
        for index in range(6)
    ]

    path = render(
        cfg, items, [], datetime(2026, 7, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
        update_latest=False,
    )
    html = path.read_text(encoding="utf-8")

    assert html.count('class="card is-extra"') == 2
    assert "展开其余 2 条" in html
    assert 'aria-controls="entries-industry"' in html


def test_section_nav_wraps_on_desktop_and_scrolls_on_mobile(cfg):
    path = render(
        cfg, [], [], datetime(2026, 7, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
        update_latest=False,
    )
    html = path.read_text(encoding="utf-8")

    assert ".section-nav {\n    display: flex; flex-wrap: wrap;" in html
    assert "flex-wrap: nowrap; overflow-x: auto; padding-bottom: 16px;" in html


def test_paper_sections_render_as_one_switchable_group(cfg):
    for key, section in cfg["sections"].items():
        section["enabled"] = key in {"papers", "arxiv", "eval", "github"}
    items = [
        NewsItem("paper-1", "papers", "HF paper", "https://example.com/paper", "HF", score=20),
        NewsItem("arxiv-1", "arxiv", "arXiv paper", "https://example.com/arxiv", "arXiv"),
        NewsItem("eval-1", "eval", "Eval paper", "https://example.com/eval", "arXiv"),
    ]

    path = render(
        cfg, items, [], datetime(2026, 7, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
        update_latest=False,
    )
    html = path.read_text(encoding="utf-8")

    nav_html = html.split(
        '<nav class="section-nav" aria-label="日报板块">', 1,
    )[1].split("</nav>", 1)[0]
    assert 'href="#section-papers-group">📚 论文动态 <span class="count">3</span></a>' in nav_html
    assert 'href="#section-papers"' not in nav_html
    assert 'href="#section-arxiv"' not in nav_html
    assert 'href="#section-eval"' not in nav_html
    assert 'data-paper-topic-tab' in html
    assert 'id="paper-topic-papers"' in html
    assert 'id="paper-topic-arxiv"' in html
    assert 'id="paper-topic-eval"' in html


def test_empty_paper_topics_are_hidden_from_switcher(cfg):
    for key, section in cfg["sections"].items():
        section["enabled"] = key in {"arxiv", "eval", "agent", "data", "harness", "inference"}
    items = [
        NewsItem("arxiv-1", "arxiv", "arXiv paper", "https://example.com/arxiv", "arXiv"),
        NewsItem(
            "arxiv:2611.12345", "inference", "LLM serving", "https://example.com/fast", "arXiv",
        ),
    ]

    path = render(
        cfg, items, [], datetime(2026, 7, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
        update_latest=False,
    )
    html = path.read_text(encoding="utf-8")

    nav_html = html.split(
        '<nav class="section-nav" aria-label="日报板块">', 1,
    )[1].split("</nav>", 1)[0]
    assert 'href="#section-papers-group">📚 论文动态 <span class="count">2</span></a>' in nav_html
    assert 'id="paper-topic-arxiv"' in html
    assert 'id="paper-topic-inference"' in html
    assert 'id="paper-topic-papers"' not in html
    assert 'id="paper-topic-eval"' not in html
    assert 'id="paper-topic-agent"' not in html
    assert 'id="paper-topic-data"' not in html
    assert 'id="paper-topic-harness"' not in html


def test_render_replaces_legacy_overviews_with_linked_must_reads(cfg):
    for key, section in cfg["sections"].items():
        section["enabled"] = key == "industry"
    news = NewsItem(
        "thread-1", "industry", "OpenAI releases a new LLM safety report",
        "https://example.com/thread", "OpenAI",
        text="Safety evaluation methodology and results. " * 8,
        summary_zh="安全报告摘要",
        importance=4, meta={"quality_score": 88, "quality_reasons": ["AI 相关性强"],
                            "first_party": True, "grounding_status": "verified"},
    )

    path = render(
        cfg, [news], [], datetime(2026, 7, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
        today_threads=[{
            "title": "安全治理：OpenAI releases a new LLM safety report",
            "summary": "1 条相关内容，主要来自 OpenAI。",
            "item_ids": ["thread-1"],
            "score": 88,
        }],
        update_latest=False,
    )
    html = path.read_text(encoding="utf-8")

    assert "⚡ 今日必读" in html
    assert "今日主线" not in html
    assert "今日要点" not in html
    assert "安全治理：OpenAI releases" not in html
    soup = BeautifulSoup(html, "html.parser")
    lead = soup.select_one('.must-read')
    assert lead.select_one('.must-read-meta a')["href"] == news.url
    target = lead.select_one('.must-read-title')["href"][1:]
    assert soup.find(id=target).select_one('.title a')["href"] == news.url
    assert "质量 88" in html
    assert "AI 相关性强" in html


def test_must_reads_only_include_selected_articles_and_deduplicate_urls(cfg):
    for key, section in cfg["sections"].items():
        section["enabled"] = key == "industry"
    cfg["sections"]["industry"]["limit"] = 2
    items = [
        must_read_candidate("a", "industry", url="https://example.com/a", quality=90),
        must_read_candidate("b", "industry", url="https://example.com/a?utm_source=x", quality=80),
        must_read_candidate("c", "industry", quality=70),
        must_read_candidate("d", "papers", quality=95),
    ]
    assert [item.id for item in must_read_items(cfg, items)] == ["a"]


def test_must_reads_cover_sections_and_limit_to_five(cfg):
    papers = [
        must_read_candidate(str(i), "papers", quality=90)
        for i in range(8)
    ]
    news = must_read_candidate("n", "industry", quality=80)
    reads = must_read_items(cfg, [*papers, news])
    assert len(reads) == 5
    assert news in reads


def must_read_candidate(item_id, section="papers", *, url=None, quality=80):
    return NewsItem(
        item_id, section, f"LLM release {item_id}", url or f"https://example.com/{item_id}",
        "source", text="A detailed AI evaluation with specific results and limitations. " * 6,
        summary_zh="这项研究提供了具体的实验结果，并说明适用范围。", importance=4,
        meta={"quality_score": quality, "summary_status": "generated",
              "first_party": True, "grounding_status": "verified"},
    )


def test_must_reads_can_be_fewer_than_five_and_do_not_fill_weak_sections(cfg):
    strong = [must_read_candidate(str(i)) for i in range(3)]
    weak = must_read_candidate("weak", "github", quality=64)
    short = must_read_candidate("short", "industry", quality=99)
    short.text = "A brief AI release."
    assert must_read_items(cfg, [*strong, weak, short]) == strong


def test_must_reads_reject_missing_fallback_and_empty_summaries(cfg):
    items = [must_read_candidate(str(i)) for i in range(4)]
    items[0].summary_zh = "来源未提供更多细节。"
    items[1].meta["summary_status"] = "fallback"
    items[2].summary_zh = ""
    items[3].meta["summary_status"] = "raw"
    assert must_read_items(cfg, items) == []


def test_must_read_shows_a_single_complete_brief_and_keeps_full_article(cfg):
    story = must_read_candidate("one", "industry", quality=95)
    story.title = "这是原文的完整标题"
    story.summary_zh = "这是一条很长的详情摘要" * 15 + "。"
    story.meta.update(
        headline_zh="新版 SDK 开放",
        brief_zh="新版 SDK 已可用，使用旧接口的开发者需要更新参数。原文还记录了迁移细节。",
        grounding_status="verified",
    )
    other = must_read_candidate("unverified", "industry", quality=92)
    other.meta["grounding_status"] = "unverified"
    path = render(cfg, [story, other], [], datetime(2026, 11, 15), update_latest=False)
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")

    assert soup.select_one(".must-read-title").get_text(strip=True) == "新版 SDK 开放"
    leads = soup.select(".must-read-brief")
    assert [lead.get_text(strip=True) for lead in leads] == [
        "新版 SDK 已可用，使用旧接口的开发者需要更新参数。",
    ]
    assert soup.select_one("article.card .title").get_text(strip=True) == story.title
    assert soup.select_one("article.card .summary").get_text(strip=True) == story.summary_zh


def test_must_read_on_research_links_to_paper_and_skips_secondary_only_story(cfg):
    paper = must_read_candidate("arxiv:2611.18114", url="https://huggingface.co/papers/2611.18114")
    paper.meta["first_party"] = False
    media = must_read_candidate("coverage", "media", quality=99)
    media.meta["first_party"] = False
    path = render(cfg, [paper, media], [], datetime(2026, 11, 21), update_latest=False)
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
    assert len(soup.select(".must-read")) == 1
    assert soup.select_one(".must-read-meta a")["href"] == "https://arxiv.org/abs/2611.18114"
    assert len(soup.select("article.card")) == 2


def test_must_read_reserves_one_slot_per_event_across_sections(cfg):
    lead = must_read_candidate("release", "industry", quality=96)
    official_post = must_read_candidate("release-post", "community", quality=94)
    project = must_read_candidate("separate", "community")
    for candidate in (lead, official_post):
        candidate.meta["event_key"] = "gpt 6.2 astra + gpt 6.2 sol"
    assert must_read_items(cfg, [lead, official_post, project]) == [lead, project]


def test_empty_sections_move_from_navigation_to_coverage(cfg):
    path = render(cfg, [], [], datetime(2026, 11, 21), update_latest=False,
                  section_notes={"github": "采集到 11 条，选稿后无入选内容"})
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
    assert not soup.select('nav.section-nav, #section-github')
    assert "采集到 11 条，选稿后无入选内容" in soup.select_one("footer .coverage").get_text()


def test_must_read_thresholds_are_configurable(cfg):
    candidate = must_read_candidate("candidate", quality=70)
    cfg["must_read"]["min_quality_score"] = 75
    assert must_read_items(cfg, [candidate]) == []
    cfg["must_read"]["min_quality_score"] = 65
    assert must_read_items(cfg, [candidate]) == [candidate]
    cfg["must_read"]["min_source_chars"] = 1000
    assert must_read_items(cfg, [candidate]) == []
    assert must_read_items(cfg, [candidate], limit=0) == []


def test_interests_link_only_to_published_stories_across_sections(cfg):
    cfg["sections"]["industry"]["limit"] = 1
    science = NewsItem("s", "industry", "AI for science", "https://example.com/s", "Blog",
                       meta={"quality_score": 90, "headline_zh": "AI 帮助科学家发现新材料"})
    quant = NewsItem("q", "arxiv", "LLMs for trading", "https://example.com/q", "arXiv")
    omitted = NewsItem("o", "industry", "AI Scientist demo", "https://example.com/o", "Blog")
    path = render(cfg, [science, quant, omitted], [], datetime(2026, 12, 17))
    soup = BeautifulSoup(path.read_text(encoding="utf8"), "html.parser")
    groups = soup.select("#interests details")
    assert len(groups) == 2
    assert [g.summary.get_text(" ", strip=True) for g in groups] == [
        "AI for Science 1 条", "AI 量化投资 1 条",
    ]
    assert len(soup.select("#interests .interest-empty")) == 6
    assert groups[0].a.text == science.meta["headline_zh"]
    for group, story in zip(groups, (science, quant), strict=True):
        assert len(group.select("a")) == 1
        assert soup.select_one(group.a["href"]).get("id") == story.meta["article_id"]


def test_empty_report_has_no_must_read_block(cfg):
    path = render(cfg, [], ["旧要点"], datetime(2026, 7, 18), update_latest=False)
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
    assert not soup.select('.overview, .threads')
    assert "旧要点" not in soup.get_text()


def test_empty_chinese_practice_section_and_navigation_are_hidden(cfg):
    path = render(cfg, [], [], datetime(2026, 10, 17), update_latest=False)
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
    assert not soup.select('#section-community_cn, a[href="#section-community_cn"]')


def test_chinese_practice_shows_at_most_three_items(cfg):
    items = [must_read_candidate(f"cn-{i}", "community_cn") for i in range(5)]
    path = render(cfg, items, [], datetime(2026, 10, 17), update_latest=False)
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
    section = soup.select_one('#section-community_cn')
    nav_link = soup.select_one('a[href="#section-community_cn"]')
    assert "中文开发者订阅" in section.get_text()
    assert "中文开发者订阅" in nav_link.get_text()
    assert len(section.select('article')) == 3


def test_render_shows_topic_tags_for_paper_and_community_cards(cfg):
    for key, section in cfg["sections"].items():
        section["enabled"] = key in {"papers", "community"}
    items = [
        NewsItem(
            "paper-tag", "papers", "A benchmark paper", "https://example.com/paper",
            "HF Papers", text="A paper about benchmark evaluation.", summary_zh="论文摘要",
        ),
        NewsItem(
            "community-tag", "community", "Developer discussion", "https://example.com/community",
            "Hacker News", text="AI developer discussion.", summary_zh="社区讨论摘要",
        ),
    ]

    path = render(
        cfg, items, [], datetime(2026, 7, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
        update_latest=False,
    )
    html = path.read_text(encoding="utf-8")

    assert 'class="badge tag">论文</span>' in html
    assert 'class="badge tag">社区热议</span>' in html
