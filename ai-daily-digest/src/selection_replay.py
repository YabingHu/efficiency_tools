"""Compare editorial rules against fixed inputs from recent editions."""
import argparse
import json
from collections import Counter
from datetime import date
from pathlib import Path

import yaml

from .config import load_config, validate_config
from .editorial import filter_noise_items
from .models import NewsItem
from .utils import safe_http_url

STAGES = ("pre_llm", "post_llm")
SCORING_META = ("comments", "engagement_percentile", "grounding_status", "stars_today",
                "activity_kind")


def snapshot(items, kept):
    public = [item for item in items if safe_http_url(item.url) and (
        item.source != "X" or item.meta.get("public_post") is True
    )]
    rows = [
        {
            "id": item.id, "section": item.section, "title": item.title, "url": item.url,
            "source": item.source, "text": item.text, "score": item.score,
            "summary_zh": item.summary_zh, "comment": item.comment, "importance": item.importance,
            "meta": {key: item.meta[key] for key in SCORING_META if key in item.meta},
        }
        for item in public
    ]
    public_ids = {item.id for item in public}
    return {"items": rows, "retained": [item.id for item in kept if item.id in public_ids]}


def _retained(rows, cfg, stage):
    items = [NewsItem(**{**row, "meta": dict(row.get("meta", {}))}) for row in rows]
    return {item.id for item in filter_noise_items(cfg, items, stage=stage)}


def compare(directory, candidate, *, baseline=None, stage="pre_llm", days=14):
    paths = sorted(directory.glob("????-??-??.json"), reverse=True)
    paths = paths[:days]
    sources = {}
    added, removed, dates = [], [], []
    for path in reversed(paths):
        edition = json.loads(path.read_text(encoding="utf-8"))
        if stage not in edition:
            continue
        dates.append(date.fromisoformat(path.stem).isoformat())
        sample = edition[stage]
        before = set(sample["retained"]) if baseline is None else _retained(
            sample["items"], baseline, stage,
        )
        after = _retained(sample["items"], candidate, stage)
        for row in sample["items"]:
            key = row["id"]
            counts = sources.setdefault(row["source"], Counter())
            counts.update(candidates=1, baseline=int(key in before), candidate=int(key in after))
            if (key in before) != (key in after):
                change = {"date": dates[-1], "source": row["source"], "title": row["title"],
                          "url": row["url"], "section": row["section"]}
                (added if key in after else removed).append(change)
    return {"stage": stage, "editions": dates, "sources": dict(sorted(sources.items())),
            "added": added, "removed": removed}


def _load(path):
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    validate_config(cfg)
    return cfg


def main():
    parser = argparse.ArgumentParser(description="离线回放摘要前或摘要后选稿")
    parser.add_argument("--stage", choices=STAGES, default="pre_llm")
    parser.add_argument("--days", type=int, default=14, help="最多读取多少期")
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--baseline-config", type=Path, help="默认对照当期实际选稿结果")
    parser.add_argument("--candidate-config", type=Path, help="默认用当前配置")
    args = parser.parse_args()
    if not 1 <= args.days <= 31:
        parser.error("--days 必须是 1~31")
    cfg = load_config()
    result = compare(
        args.directory or Path(cfg["_root"], "history", "selection-replay"),
        _load(args.candidate_config) if args.candidate_config else cfg,
        baseline=_load(args.baseline_config) if args.baseline_config else None,
        stage=args.stage, days=args.days,
    )
    if not result["editions"]:
        parser.error("没有找到选稿快照，可从日报 workflow 的 digest-history 产物取得")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
