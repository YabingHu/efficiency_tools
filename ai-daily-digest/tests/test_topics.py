from datetime import date

from src import main
from src.editorial import has_community_ai_context, topic_tags
from src.insights import PATTERNS
from src.models import NewsItem
from src.topics import (
    focus_topics,
    has_paper_model_focus,
    merge_collection_keywords,
    paper_topic_sections,
    route_paper_topics,
)


def test_focus_topics_reach_selection_tags_and_trends(cfg):
    for title, topic in [
        ("Recursive self-improvement in practice", "递归自我改进"),
        ("RSI for LLMs", "递归自我改进"),
        ("递归式自我改进", "递归自我改进"),
        ("Building personal agents", "个人智能体"),
        ("Personal AI assistants with memory", "个人智能体"),
        ("个人智能体的长期记忆", "个人智能体"),
        ("Computer use VLA", "桌面与浏览器操作"),
        ("OpenAI推出Skydive", "桌面与浏览器操作"),
        ("用Agent Skills写测试", "智能体技能"),
        ("Open-source alternative to OpenAI Skydive", "桌面与浏览器操作"),
        ("Browser agents", "桌面与浏览器操作"),
        ("Scaling agent teams", "智能体协作"),
        ("LLM multi-agent systems", "智能体协作"),
        ("Agent Skills in practice", "智能体技能"),
        ("MCP Apps in GitHub Copilot", "MCP Apps"),
    ]:
        item = paper("1", title)
        assert has_paper_model_focus(title, "")
        assert has_community_ai_context(title, "")
        route_paper_topics(cfg, [item])
        assert item.section == "agent"
        assert topic in topic_tags(item)
        assert PATTERNS[topic].search(title)


def test_domain_interests_do_not_force_papers_into_the_agent_section(cfg):
    for title, topic in [
        ("AI for Science", "AI for Science"),
        ("AI4S for materials", "AI for Science"),
        ("Reconstructing molecular structures with AI", "AI for Science"),
        ("神经网络辅助材料发现", "AI for Science"),
        ("AlphaFold 预测蛋白质结构", "AI for Science"),
        ("Machine learning in quantitative finance", "AI 量化投资"),
        ("Language models for trading", "AI 量化投资"),
        ("Portfolio optimisation with reinforcement learning", "AI 量化投资"),
        ("量化+AI", "AI 量化投资"),
        ("大模型量化选股与 RSI 因子挖掘", "AI 量化投资"),
        ("LLMs for RSI trading signals", "AI 量化投资"),
    ]:
        item = paper("1", title)
        assert focus_topics(title) == [topic]
        assert has_paper_model_focus(title, "")
        assert has_community_ai_context(title, "")
        route_paper_topics(cfg, [item])
        assert item.section == "arxiv"
        assert topic in topic_tags(item)
        assert PATTERNS[topic].search(title)
        assert not PATTERNS["推理优化"].search(title)


def test_domain_interests_exclude_model_quantization_and_unrelated_research(cfg):
    for title in ["量化交易实战", "RSI trading signals", "材料科学进展", "Scientific discovery",
                  "LLM quantization", "AI 模型量化部署", "Quantization for AI inference"]:
        assert not focus_topics(title)
    assert PATTERNS["推理优化"].search("AI 模型量化部署")
    original = paper("1", "Benchmark for AI scientists")
    route_paper_topics(cfg, [original])
    assert original.section == "eval"
    assert "AI for Science" in topic_tags(original)


def test_bare_rsi_and_unrelated_meanings_do_not_create_ai_signals():
    for text in ["RSI", "RSI overbought", "Repetitive strain injury (RSI)", "impersonal agents"]:
        assert not focus_topics(text)
        assert not has_paper_model_focus(text, "")
        assert not has_community_ai_context(text, "")
    assert focus_topics("Using an LLM to explain RSI trading signals") == ["AI 量化投资"]
    assert not has_community_ai_context("Notes", "https://example.com/recursive-self-improvement")
    assert not focus_topics("version 3 of the LLM")
    assert not focus_topics("The impact of computer use on sleep")
    assert not focus_topics("Productivity skills for teachers")
    assert not focus_topics("MCP application forms")
    assert not focus_topics("Multi-agent traffic simulation")
    assert not focus_topics("Skydive lessons this summer")


def paper(item_id, title, text="", section="arxiv"):
    return NewsItem(
        id=item_id, section=section, title=title, url=f"https://arxiv.org/abs/{item_id}",
        source="arXiv", text=text,
    )


def topic_cfg(**overrides):
    cfg = {
        "sections": {
            "papers": {"enabled": True, "title": "p"},
            "arxiv": {"enabled": True, "title": "a"},
            "eval": {"enabled": True, "title": "e"},
            "agent": {"enabled": True, "title": "g"},
        },
        "paper_topics": [
            {"section": "eval", "keywords": ["benchmark", "leaderboard"]},
            {"section": "agent", "keywords": ["agent", "tool use"]},
        ],
    }
    cfg.update(overrides)
    return cfg


def test_routes_matching_arxiv_paper_into_topic_board():
    cfg = topic_cfg()
    items = [
        paper("1", "A new benchmark for reasoning"),
        paper("2", "Scaling laws of pretraining"),
    ]
    route_paper_topics(cfg, items)
    assert items[0].section == "eval"      # 命中 benchmark
    assert items[1].section == "arxiv"     # 未命中，留在通用板


def test_matches_title_only_not_abstract():
    """摘要里提到 benchmark/leaderboard 太常见；只按标题判定，避免误伤方法类论文。"""
    cfg = topic_cfg()
    # 关键词只在摘要出现 -> 不归入专题板
    abstract_only = paper(
        "1", "Scaling laws of pretraining",
        text="We report results on the leaderboard and a benchmark suite.",
    )
    route_paper_topics(cfg, [abstract_only])
    assert abstract_only.section == "arxiv"
    # 关键词在标题出现 -> 归入专题板
    in_title = paper("2", "A leaderboard for code generation")
    route_paper_topics(cfg, [in_title])
    assert in_title.section == "eval"


def test_first_matching_topic_wins():
    cfg = topic_cfg()
    # 同时含 benchmark 和 agent，配置里 eval 在前，应归 eval
    item = paper("1", "A benchmark for LLM agent tool use")
    route_paper_topics(cfg, [item])
    assert item.section == "eval"


def test_hf_papers_are_rerouted_into_topic_boards():
    cfg = topic_cfg()
    item = paper("1", "A benchmark suite", section="papers")
    route_paper_topics(cfg, [item])
    assert item.section == "eval"


def test_default_topics_route_papers_to_their_most_specific_section(cfg):
    items = [
        paper("1", "Test-Time Scaling for Language Model Reasoning"),
        paper("2", "Parallel Decoding for Efficient LLM Serving"),
        paper("3", "A Dataset for Training Long-Horizon Agents"),
        paper("4", "Harness-Managed Memory for LLM Agents", section="papers"),
        paper("5", "A Benchmark for Agent Harnesses"),
        paper("6", "Harnessing Large Language Models for Translation"),
    ]
    route_paper_topics(cfg, items)
    assert [item.section for item in items] == [
        "reasoning", "inference", "data", "harness", "eval", "arxiv",
    ]


def test_disabled_topic_section_leaves_paper_in_arxiv():
    cfg = topic_cfg()
    cfg["sections"]["eval"]["enabled"] = False
    item = paper("1", "A benchmark for reasoning")
    route_paper_topics(cfg, [item])
    assert item.section == "arxiv"


def test_merge_collection_keywords_unions_without_duplicates():
    cfg = topic_cfg()
    merged = merge_collection_keywords(["LLM", "benchmark"], cfg)
    # 全局在前、专题在后，大小写归一，去重
    assert merged[:2] == ["llm", "benchmark"]
    assert merged.count("benchmark") == 1
    assert "leaderboard" in merged
    assert "tool use" in merged


def test_paper_topic_sections_lists_configured_boards():
    assert paper_topic_sections(topic_cfg()) == {"eval", "agent"}


def test_arxiv_collector_runs_when_only_topic_board_enabled(monkeypatch):
    cfg = topic_cfg()
    for key, section in cfg["sections"].items():
        section["enabled"] = key == "eval"   # 通用 arxiv 板关闭，仅开 eval 专题板

    ran = {}

    def fake_arxiv(_cfg, _today):
        ran["called"] = True
        return [paper("1", "A benchmark for reasoning")]

    monkeypatch.setattr(main, "COLLECTORS", {"arxiv": (fake_arxiv, {"arxiv"})})
    items, _ = main.collect_all(cfg, date(2026, 7, 20))
    assert ran.get("called") is True
    assert [item.id for item in items] == ["1"]
