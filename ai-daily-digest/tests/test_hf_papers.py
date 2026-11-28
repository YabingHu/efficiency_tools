from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from src.collectors import hf_papers
from src.models import NewsItem
from src.seen_ledger import SeenLedger


def test_hf_applies_quota_after_topic_and_seen_filters_then_checks_previous_list(cfg, monkeypatch):
    today = datetime.now(ZoneInfo(cfg["timezone"])).date()
    yesterday = today - timedelta(days=1)
    seen = NewsItem(
        "arxiv:2611.10001", "papers", "Language model evaluation",
        "https://huggingface.co/papers/2611.10001", "HF Papers",
    )
    ledger = SeenLedger(Path(cfg["_root"], "history", "seen-items.json"), 7)
    ledger.record([seen], yesterday)
    ledger.save()
    cfg["sources"]["hf_papers"]["max_fetch"] = 2

    def entry(pid, title, score):
        return {"paper": {"id": pid, "title": title, "summary": "", "upvotes": score}}

    lists = {
        today.isoformat(): [
            entry("2611.10001", seen.title, 100),
            entry("2611.10002", "Benchmark for residential battery reserves", 99),
            entry("2611.10003", "Language models with semantic-acoustic tokenization", 2),
        ],
        yesterday.isoformat(): [
            entry("2611.10003v2", "Language models with semantic-acoustic tokenization", 8),
            entry("2611.10004", "Measuring coding agents", 1),
        ],
    }

    class Response:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    def fetch(url, *, params, **kwargs):
        return Response(lists[params["date"]])

    monkeypatch.setattr(hf_papers, "http_get", fetch)

    items = hf_papers.collect(cfg, today)

    assert [item.id for item in items] == ["arxiv:2611.10003", "arxiv:2611.10004"]
    assert items[1].meta["hf_list_date"] == yesterday.isoformat()
    status = cfg["_collector_status"]["hf_papers"]
    assert (status["received_items"], status["already_published"], status["off_topic"]) == (5, 1, 1)
