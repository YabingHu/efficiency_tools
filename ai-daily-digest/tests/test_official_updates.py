from datetime import UTC, datetime

from bs4 import BeautifulSoup

from src.collectors import official_updates


def test_parses_anthropic_newsroom_cards():
    html = """
    <a href="/news/claude-update">
      <time>Jul 14, 2026</time>
      <span class="card__title">Introducing Claude Update</span>
    </a>
    """

    rows = official_updates._parse_anthropic(
        BeautifulSoup(html, "html.parser"), "https://www.anthropic.com/news"
    )

    assert len(rows) == 1
    assert rows[0]["title"] == "Introducing Claude Update"
    assert rows[0]["url"] == "https://www.anthropic.com/news/claude-update"
    assert rows[0]["date"].date().isoformat() == "2026-07-14"


def test_parses_kimi_research_cards_with_overlay_link():
    html = """
    <div class="card">
      <a aria-label="Kimi K3" href="/en/blog/kimi-k3"></a>
      <span>2026/07/17</span>
    </div>
    """

    rows = official_updates._parse_kimi(
        BeautifulSoup(html, "html.parser"), "https://www.kimi.com/en/blog/"
    )

    assert len(rows) == 1
    assert rows[0]["title"] == "Kimi K3"
    assert rows[0]["url"] == "https://www.kimi.com/en/blog/kimi-k3"
    assert rows[0]["date"].date().isoformat() == "2026-07-17"


def test_anthropic_uses_date_from_same_article_or_list_row():
    html = """
    <article>
      <header><a href="/news/announcements">Announcements</a><time>Nov 9, 2026</time></header>
      <a href="/claude-fable-and-mythos-5-2"><h2>Introducing Claude Fable 5.2</h2></a>
    </article>
    <section>
      <div>
        <div><a href="/news/roadshow-launch"><h3>Anthropic launches roadshow</h3></a></div>
        <time datetime="2026-11-10">Nov 10, 2026</time>
      </div>
      <div><a href="/news/undated"><h3>Unrelated undated story</h3></a></div>
    </section>
    """
    rows = official_updates._parse_anthropic(
        BeautifulSoup(html, "html.parser"), "https://www.anthropic.com/news",
    )
    assert [(row["title"], row["date"].date().isoformat()) for row in rows] == [
        ("Introducing Claude Fable 5.2", "2026-11-09"),
        ("Anthropic launches roadshow", "2026-11-10"),
    ]


def test_kimi_uses_iso_dates_and_ignores_duplicate_navigation_links():
    html = """
    <nav>
      <a href="/en/blog/kimi-k3-1-pro">Kimi K3.1 Pro</a>
      <a href="/en/blog/kimi-k3">Kimi K3</a>
    </nav>
    <div class="menu-card">
      <a href="/en/blog/kimi-k3-1-pro"></a><h4>Kimi K3.1 Pro</h4><p>2026-10-24</p>
    </div>
    <div class="menu-card">
      <a href="/en/blog/kimi-k3"></a><h4>Kimi K3</h4><p>2026-07-16</p>
    </div>
    """
    rows = official_updates._parse_kimi(
        BeautifulSoup(html, "html.parser"), "https://www.kimi.com/en/blog/",
    )
    assert [(row["title"], row["date"].date().isoformat()) for row in rows] == [
        ("Kimi K3.1 Pro", "2026-10-24"), ("Kimi K3", "2026-07-16"),
    ]


def test_parses_deepseek_model_release():
    html = """
    <div>
      V4.0 DeepSeek-V4 New Release Date April 24, 2026
      <a href="https://static.deepseek.com/v4-card.pdf">Model Card</a>
      <a href="https://huggingface.co/deepseek-ai/v4">Technical Report</a>
    </div>
    """

    rows = official_updates._parse_deepseek(
        BeautifulSoup(html, "html.parser"), "https://www.deepseek.com/en/transparency/"
    )

    assert len(rows) == 1
    assert rows[0]["title"] == "DeepSeek-V4 released"
    assert rows[0]["date"].date().isoformat() == "2026-04-24"


def test_parses_qwen_code_blog_cards():
    html = """
    <a href="/qwen-code-docs/en/blog/weekly-update/">
      <span>Jul 9, 2026</span>
      <h2>Qwen Code Weekly</h2>
      <p>Model fallback chains and nested sub-agents.</p>
    </a>
    """

    rows = official_updates._parse_qwen(
        BeautifulSoup(html, "html.parser"),
        "https://qwenlm.github.io/qwen-code-docs/en/blog/",
    )

    assert len(rows) == 1
    assert rows[0]["title"] == "Qwen Code Weekly"
    assert rows[0]["url"].endswith("/qwen-code-docs/en/blog/weekly-update/")


def test_qwen_parses_machine_dates_and_flags_an_empty_listing(cfg, monkeypatch):
    page = """
    <a href="/en/blog/post/"><h3>Release note</h3>
       <time datetime="2026-11-19">November 19, 2026</time></a>
    """
    assert official_updates._parse_qwen(
        BeautifulSoup(page, "html.parser"), "https://qwenlm.github.io",
    )[0]["date"] == datetime(2026, 11, 19, tzinfo=UTC)

    class Response:
        text = "<html><p>No listing after a markup redesign</p></html>"

        def raise_for_status(self):
            pass

    monkeypatch.setattr(official_updates, "http_get", lambda *args, **kwargs: Response())
    site = cfg["sources"]["official_updates"]["sites"][0]
    items, status = official_updates._collect_site(cfg, site, datetime(2026, 11, 20, tzinfo=UTC))
    assert items == []
    assert status["status"] == "parse_error"
    assert status["parsed_items"] == 0
