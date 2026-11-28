import json
from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from src.history import _latest_report_date, sync_history


def test_sync_history_keeps_31_days_and_builds_archive(cfg):
    root = Path(cfg["_root"])
    output_dir = root / "output"
    history_dir = root / "history"
    output_dir.mkdir()
    history_dir.mkdir()

    today_html = (
        '<a class="must-read-title">AI &amp; tooling</a>'
        '<time id="edition-generated-at" datetime="2026-07-18T08:00:00+08:00"></time>'
    )
    (output_dir / "2026-07-18.html").write_text(today_html, encoding="utf-8")
    (history_dir / "2026-06-18.html").write_text("cutoff", encoding="utf-8")
    (history_dir / "2026-06-17.html").write_text("expired", encoding="utf-8")
    (history_dir / "notes.html").write_text("leave me", encoding="utf-8")

    dates = sync_history(cfg, date(2026, 7, 18), retention_days=31)

    assert dates == ["2026-07-18", "2026-06-18"]
    assert (history_dir / "2026-07-18.html").read_text(encoding="utf-8") == today_html
    assert not (history_dir / "2026-06-17.html").exists()
    assert (history_dir / "notes.html").exists()
    assert (output_dir / "2026-06-18.html").read_text(encoding="utf-8") == "cutoff"
    archive = (output_dir / "archive.html").read_text(encoding="utf-8")
    assert 'href="2026-07-18.html"' in archive
    assert 'href="2026-06-18.html"' in archive
    assert "2026-06-17" not in archive
    feed = ET.parse(output_dir / "feed.xml").findall("./channel/item")
    assert [entry.findtext("link") for entry in feed] == [
        cfg["site_url"] + "2026-07-18.html", cfg["site_url"] + "2026-06-18.html",
    ]
    assert feed[0].findtext("description") == "AI & tooling"
    assert feed[0].findtext("pubDate") == "Sat, 18 Jul 2026 08:00:00 +0800"


def test_sync_history_requires_generated_report(cfg):
    with pytest.raises(FileNotFoundError, match="generated report not found"):
        sync_history(cfg, date(2026, 7, 18))


def test_sync_history_rejects_invalid_retention(cfg):
    with pytest.raises(ValueError, match="at least 1"):
        sync_history(cfg, date(2026, 7, 18), retention_days=0)


def test_latest_report_date_uses_generated_run_status(cfg):
    root = Path(cfg["_root"])
    output_dir = root / "output"
    output_dir.mkdir()
    (output_dir / "run-status.json").write_text(
        json.dumps({"status": "success", "report_date": "2026-07-27"}),
        encoding="utf-8",
    )

    assert _latest_report_date(cfg) == date(2026, 7, 27)
