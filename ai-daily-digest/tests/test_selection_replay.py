from copy import deepcopy

from src.editorial import filter_noise_items
from src.models import NewsItem
from src.renderer import write_json
from src.selection_replay import compare, snapshot


def test_replay_compares_fixed_candidates_excluding_unverified_x_posts(cfg, tmp_path):
    cfg["quality"]["min_items_per_section"] = 0
    article = NewsItem(
        "dev:1", "community", "Our LLM evaluation workflow",
        "https://dev.to/a/eval", "DEV Community",
        text="The LLM team compares model evaluation outcomes and false positives. " * 3,
    )
    x = NewsItem("x:1", "community", "Private post", "https://x.com/a/status/1", "X")
    originals = [article, x]
    kept = filter_noise_items(cfg, originals, stage="pre_llm")
    write_json(tmp_path / "2026-07-20.json", {"pre_llm": snapshot(originals, kept)})
    candidate = deepcopy(cfg)
    candidate["quality"]["min_score"]["pre_llm"]["community"] = 100

    result = compare(tmp_path, candidate)

    assert result["editions"] == ["2026-07-20"]
    assert result["sources"] == {"DEV Community": {"candidates": 1, "baseline": 1, "candidate": 0}}
    assert [row["title"] for row in result["removed"]] == [article.title]
    assert result["added"] == []
