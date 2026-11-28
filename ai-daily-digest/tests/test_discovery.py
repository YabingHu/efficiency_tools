from datetime import UTC, date, datetime, timedelta

from src.collectors import discovery


class Response:
    def __init__(self, value):
        self.value = value

    def json(self):
        return self.value

    def raise_for_status(self):
        pass


def test_release_tracking_uses_real_publish_time_and_skips_prereleases(cfg, monkeypatch):
    today = date(2026, 7, 20)
    release = {
        "html_url": "https://github.com/openai/codex/releases/tag/rust-v0.140.0",
        "tag_name": "rust-v0.140.0", "published_at": "2026-07-20T01:00:00Z",
        "body": "The release introduces an LLM tool interface and updates the coding agent.",
    }
    cfg["sources"]["discovery"]["release_repos"] = ["openai/codex"]
    for section, settings in cfg["sections"].items():
        settings["enabled"] = section == "github"

    def get(url, **kwargs):
        assert url == "https://api.github.com/repos/openai/codex/releases"
        return Response([
            {**release, "prerelease": True}, {**release, "published_at": "2026-07-15T01:00:00Z"},
            release,
        ])

    monkeypatch.setattr(discovery, "http_get", get)
    items = discovery.collect(cfg, today)
    assert [item.title for item in items] == ["codex v0.140.0 released"]
    assert items[0].meta["first_party"]
    sites = cfg["_collector_status"]["discovery"]["sites"]
    assert sites["GitHub Releases · openai/codex"]["received_items"] == 3
    assert sites["DEV Community"]["status"] == "disabled"


def test_dev_deduplicates_tag_results_and_uses_article_body(cfg, monkeypatch):
    stamp = datetime(2026, 7, 20, 1, tzinfo=UTC)
    row = {
        "id": 99, "title": "Choosing an LLM evaluator", "description": "Short",
        "url": "https://dev.to/builder/choose-an-evaluator", "published_at": stamp.isoformat(),
    }
    body = "I tested the LLM evaluator against several data sets. " * 3

    def get(url, **kwargs):
        if url.endswith("/99"):
            return Response({"body_html": f"<p>{body.strip()}</p>"})
        return Response([row])

    monkeypatch.setattr(discovery, "http_get", get)
    items, count, status = discovery._dev(
        cfg, {"dev_tags": ["llm", "agents"]}, (stamp, stamp + timedelta(hours=1)), 2,
    )
    assert (len(items), count, status) == (1, 1, None)
    assert items[0].text == body.strip()
