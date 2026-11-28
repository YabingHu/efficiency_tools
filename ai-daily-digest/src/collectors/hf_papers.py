"""HuggingFace Daily Papers 采集器。"""
import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ..http_client import get as http_get
from ..models import NewsItem
from ..seen_ledger import SeenLedger
from ..topics import has_paper_model_focus

log = logging.getLogger(__name__)

API = "https://huggingface.co/api/daily_papers"
HEADERS = {"User-Agent": "Mozilla/5.0 (daily-report-bot)"}
PAPER_ID = re.compile(r"(?P<id>\d{4}\.\d{4,5})(?:v\d+)?")


def collect(cfg: dict, today: date) -> list[NewsItem]:
    src_cfg = cfg["sources"]["hf_papers"]
    max_fetch = src_cfg.get("max_fetch", 16)

    dedup = cfg.get("dedup", {})
    is_today = today == datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))).date()
    ledger = None
    if is_today and dedup.get("enabled", True) and cfg.get("_root"):
        ledger = SeenLedger(Path(cfg["_root"], "history", "seen-items.json"),
                            dedup.get("window_days", 7))

    # Earlier lists help when the latest list is absent or its relevant papers were already shown.
    items, examined, dates = [], set(), []
    received = shown = off_topic = failures = 0
    for offset in range(4):
        d = today - timedelta(days=offset)
        try:
            resp = http_get(API, cfg=cfg, params={"date": d.isoformat()},
                            headers=HEADERS)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, list):
                raise ValueError("expected a list of papers")
        except Exception as e:
            log.warning("HF papers %s 请求失败: %s", d, e)
            failures += 1
            continue
        if data:
            log.info("HF papers 使用日期 %s，共 %d 篇", d, len(data))
            dates.append(d.isoformat())
        received += len(data)
        day_items = []
        for entry in data:
            paper = entry.get("paper", {}) if isinstance(entry, dict) else {}
            if not isinstance(paper, dict):
                continue
            match = PAPER_ID.fullmatch(str(paper.get("id") or ""))
            title = str(paper.get("title") or "").strip()
            if not match or not title or (pid := match["id"]) in examined:
                continue
            examined.add(pid)
            summary = str(paper.get("summary") or "")
            if not has_paper_model_focus(title, summary[:1500]):
                off_topic += 1
                continue
            day_items.append(NewsItem(
                id=f"arxiv:{pid}", section="papers", title=title,
                url=f"https://huggingface.co/papers/{pid}", source="HF Papers",
                text=summary[:1500], score=float(paper.get("upvotes") or 0),
                meta={"comments": entry.get("numComments", 0), "hf_list_date": d.isoformat()},
            ))
        if ledger:
            unseen = ledger.filter_unseen(day_items, today)
            shown += len(day_items) - len(unseen)
            day_items = unseen
        day_items.sort(key=lambda item: item.score, reverse=True)
        items.extend(day_items[:max_fetch - len(items)])
        if len(items) >= max_fetch:
            break

    cfg.setdefault("_collector_status", {})["hf_papers"] = {
        "status": "ok" if items else "failed" if failures == 4 else "empty",
        "received_items": received, "feed_dates": dates,
        "already_published": shown, "off_topic": off_topic,
    }
    return items
