"""Entirely offline curation: shared runner, hallucination guardrails, and CLI."""
from __future__ import annotations

from dataclasses import replace
from io import StringIO
import json
from pathlib import Path

import pytest

from knowtree.briefing import feeds as b, curator as c
from knowtree import agent_runner as agent
from knowtree.cli import main
from knowtree.core.models import UserProfile
from knowtree.core.storage import KnowTreeStore
from knowtree.core.templates import build_custom_course


@pytest.fixture(autouse=True)
def block_external_io(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("curation tests must not access the network or start a real agent")
    monkeypatch.setattr(b, "urlopen", blocked)
    monkeypatch.setattr(b, "build_opener", blocked)
    monkeypatch.setattr(agent.subprocess, "Popen", blocked)


@pytest.fixture
def store(tmp_path):
    store = KnowTreeStore(tmp_path / "data")
    course = build_custom_course(discipline="工程", name="Agent", initial_rating=30,
                                 modules=[{"name": "运行时", "concepts": ["事件流"]}])
    store.initialize_cold_start(UserProfile("研究生", "计算机"), [course], today="2026-12-17")
    return store


@pytest.fixture
def raw():
    return b.BriefingReport("2026-12-17", "2026-12-17 10:00", items=[
        b.BriefingItem(str(i), "feed-" + ch, ch, ch, "Raw " + ch,
                       "https://example.org/" + str(i), "Author", "2026-12-17 09:00", "Original summary")
        for i, ch in enumerate(("github", "arxiv", "x"))
    ], sources_status=[b.FeedFetchStatus("feed-github", "GitHub", "github", True, 3, 3),
                       b.FeedFetchStatus("broken", "X", "x", False, error="auth error")])


def payload(item_id="0"):
    return {"overview": "Harness 运行时更新。RSI 尚待实测。", "items": [{
        "id": item_id, "title": "精炼标题", "summary": "精炼摘要。",
        "takeaway": "【踩坑与边界】保留事件序列的不变量。", "tags": ["Harness", "事件流"],
        "related_modules": ["Agent/运行时"],
    }]}


def snapshot_learning(store):
    return {p: p.read_bytes() for p in [store.config_path, store.changelog_path, *store.trees_dir.glob("*.json")]}


def test_prompt_three_channels_perspectives_real_catalog_and_no_writes(store, raw):
    before = snapshot_learning(store)
    prompt = c.build_briefing_curation_prompt(raw, store)
    for text in ("不需要额外按兴趣主题筛选", "宁缺毋滥", "禁止按题材乱贴", "免责套话",
                 "github：", "arxiv：", "x：", "blog：", "telegram：", "Agent/运行时", '"prior": 30', '"measured": 0',
                 '"total": 1', "不可信", *c.PERSPECTIVES):
        assert text in prompt
    assert "关注焦点" not in prompt and "Harness 双路线对比" not in prompt
    catalog = json.loads(prompt.split("实测进度）：\n", 1)[1].split("\n", 1)[0])
    assert "事件流" not in json.dumps(catalog, ensure_ascii=False)  # No leaf tree/history in the catalog.
    assert snapshot_learning(store) == before
    assert "最多 2 条" in c.build_briefing_curation_prompt(raw, store, max_items=2)


def test_merge_locks_metadata_status_and_filters_unknown_ids_modules(raw):
    data = payload()
    entry = data["items"][0]
    for key in ("feed_id", "feed_name", "channel", "url", "author", "published_at"):
        entry[key] = "forged"
    entry["related_modules"] = ["fake/module", " Agent/运行时 ", "Agent/运行时", "A/B", "A/B", "C/D"]
    data["sources_status"] = []
    data["items"].extend([dict(entry, id="unknown"), dict(entry)])
    report = c.validate_and_merge_curated_report(raw, data, allowed_modules=["Agent/运行时", "A/B", "C/D"])
    assert report.mode == "curated" and len(report.items) == 1
    item = report.items[0]
    for key in ("id", "feed_id", "feed_name", "channel", "url", "author", "published_at"):
        assert getattr(item, key) == getattr(raw.items[0], key)
    assert item.title == "精炼标题" and item.related_modules == ["Agent/运行时", "A/B"]
    assert report.sources_status == raw.sources_status
    data["items"] = [payload(str(i))["items"][0] for i in range(3)]
    assert len(c.validate_and_merge_curated_report(raw, data, allowed_modules=[], max_items=2).items) == 2
    assert all(not item.related_modules for item in c.validate_and_merge_curated_report(raw, data, allowed_modules=[]).items)


@pytest.mark.parametrize("changes", [
    {"overview": "", "items": []}, {"items": [{"id": "hallucinated"}]}, {"items": [{"id": " 0 "}]}, {"items": "bad"},
    {"overview": 0.5}, {"ignored": {"confidence": 0.9}},
    {"items": [{"id": "0", "url": 0.1}]},
    {"items": [{"id": "0", "tags": [1]}]},
    {"items": [{"id": "0", "related_modules": "Agent/运行时"}]},
    {"items": [{"id": "0", "title": 42}]},
    {"overview": "占位"},
    {"items": [{"id": "0", "title": "占位", "summary": "真实有效的摘要说明。", "takeaway": "【踩坑与边界】真实有效的边界说明。", "tags": ["Harness"]}]},
    {"items": [{"id": "0", "title": "真实标题说明", "summary": "占位", "takeaway": "【踩坑与边界】真实有效的边界说明。", "tags": ["Harness"]}]},
    {"items": [{"id": "0", "title": "真实标题说明", "summary": "真实有效的摘要说明。", "takeaway": "【踩坑与边界】占位", "tags": ["Harness"]}]},
    {"items": [{"id": "0", "title": "真实标题说明", "summary": "真实有效的摘要说明。", "takeaway": "【踩坑与边界】过短", "tags": ["Harness"]}]},
    {"items": [{"id": "0", "title": "真实标题说明", "summary": "真实有效的摘要说明。", "takeaway": "【踩坑与边界】真实有效的边界说明。", "tags": ["占位", "TBD"]}]},
])
def test_merge_rejects_invalid_output_and_floats_even_in_ignored_metadata(raw, changes):
    with pytest.raises((ValueError, TypeError)):
        c.validate_and_merge_curated_report(raw, dict(payload(), **changes), allowed_modules=[])


def test_merge_deduplicates_tags_and_retries_on_placeholder_output(store, raw):
    data = payload()
    data["items"][0]["tags"] = ["Harness", "事件流", "Harness"]
    merged = c.validate_and_merge_curated_report(raw, data, allowed_modules=["Agent/运行时"])
    assert merged.items[0].tags == ["Harness", "事件流"]

    placeholder_json = json.dumps({
        "overview": "本轮有若干真实候选条目。",
        "items": [{"id": "0", "title": "占位", "summary": "占位", "takeaway": "【踩坑与边界】占位", "tags": ["占位", "占位"]}],
    }, ensure_ascii=False)
    prompts = []

    def runner(prompt, **kwargs):
        prompts.append(prompt)
        if len(prompts) == 1:
            return 0, placeholder_json, ""
        return 0, json.dumps(payload(), ensure_ascii=False), ""

    report = c.curate_briefing(store, raw, runner_fn=runner)
    assert len(prompts) == 2
    assert "严禁输出任何" in prompts[0]
    assert "占位" in prompts[1] and "上次输出无效" in prompts[1]
    assert report.items[0].title == "精炼标题"


@pytest.mark.parametrize("failure", [
    "invalid json", json.dumps(payload("unknown")), "nonzero", "timeout",
    json.dumps({"overview": "", "items": []}),
    json.dumps({"overview": "全为噪音。", "items": [{"id": "0", "takeaway": "缺少视角前缀"}]}),
    json.dumps({"items": [{"id": "0"}]}),
])
def test_retry_once_with_error_context_then_success(store, raw, failure):
    prompts = []
    def runner(prompt, **kwargs):
        prompts.append(prompt)
        assert kwargs["print_timeout"] == "2m" and kwargs["model"] == "test-model"
        if len(prompts) == 1:
            if failure == "timeout":
                raise TimeoutError("time budget")
            return (3, "", "model failed") if failure == "nonzero" else (0, failure, "")
        return 0, "```json\n" + json.dumps(payload()) + "\n```", ""
    report = c.curate_briefing(store, raw, model="test-model", agent_timeout="2m", runner_fn=runner)
    assert len(prompts) == 2 and "上次输出无效" in prompts[1]
    assert report.items[0].title == "精炼标题"
    assert not store.briefings_dir.exists()


def test_failure_is_explicit_empty_fastpath_and_default_model(store, raw, monkeypatch):
    calls = []
    def fail(prompt, **kwargs):
        calls.append(kwargs)
        return 0, "bad", ""
    monkeypatch.setenv("KNOWTREE_MODEL", "env-model")
    with pytest.raises(ValueError, match="已重试 1 次"):
        c.curate_briefing(store, raw, runner_fn=fail)
    assert len(calls) == 2 and calls[0]["model"] == "env-model"
    assert calls[0]["backend"] == "codex" and calls[0]["reasoning_effort"] == "high"
    assert calls[0]["isolate_cwd"] is True
    assert calls[0]["output_schema"] == c.BRIEFING_CURATION_OUTPUT_SCHEMA
    monkeypatch.delenv("KNOWTREE_MODEL", raising=False)
    calls.clear()
    with pytest.raises(ValueError, match="已重试 1 次"):
        c.curate_briefing(store, raw, runner_fn=fail)
    assert calls[0]["model"] == "gpt-6.1-sol"
    empty = replace(raw, items=[])
    report = c.curate_briefing(store, empty, runner_fn=lambda *a, **k: pytest.fail("empty calls agent"))
    assert not report.items and report.mode == "curated" and report.sources_status == raw.sources_status
    assert report.overview == "本期未抓取到新的未读前沿条目。"
    for limit in (True, 0, -1, 1.5):
        with pytest.raises(ValueError):
            c.curate_briefing(store, raw, max_items=limit, runner_fn=fail)
    with pytest.raises(ValueError, match="timeout"):
        c.curate_briefing(store, raw, agent_timeout="wrong", runner_fn=fail)


def test_strict_output_schema_and_pipeline_debug_snapshots_are_opt_in(store, raw, monkeypatch):
    schema = c.BRIEFING_CURATION_OUTPUT_SCHEMA
    def check_schema(value):
        if value.get("type") == "object":
            assert value["additionalProperties"] is False
            assert set(value["required"]) == set(value["properties"])
            for child in value["properties"].values():
                check_schema(child)
        elif value.get("type") == "array":
            check_schema(value["items"])
    check_schema(schema)

    def run(*args, **kwargs):
        return 0, json.dumps(payload(), ensure_ascii=False), ""
    monkeypatch.setattr(agent, "run_agent_prompt", run)
    c.run_briefing_pipeline(store, raw_report=raw, dry_run=True)
    assert not store.briefings_dir.exists()
    c.run_briefing_pipeline(store, raw_report=raw, dry_run=False)
    debug = store.briefings_dir / ".debug"
    assert (debug / "last_raw.json").is_file()
    record = json.loads((debug / "last_curation.json").read_text(encoding="utf-8"))
    assert record["ok"] is True and record["attempt"] == 1 and record["selected_count"] == 1
    assert len(record["raw_output"].encode("utf-8")) <= 200_000


def test_debug_snapshot_write_failure_does_not_mask_curation(store, raw):
    blocked = store.data_dir / "debug-is-a-file"
    blocked.write_text("occupied", encoding="utf-8")
    report = c.curate_briefing(
        store, raw, debug_dir=blocked,
        runner_fn=lambda *args, **kwargs: (0, json.dumps(payload(), ensure_ascii=False), ""),
    )
    assert report.items[0].title == "精炼标题"


def test_shared_runner_commands_timeout_quoting_and_temp_cleanup(tmp_path, monkeypatch):
    observed = []
    def execute(cmd, **kwargs):
        observed.append((cmd, kwargs))
        if not kwargs["parse_stream_json"]:
            prompt_path = Path(cmd[2])
            assert prompt_path.read_text() == "Test prompt"
        return 0, '{"items":[]}', ""
    monkeypatch.setattr(agent, "_run_subprocess_streaming", execute)
    monkeypatch.setattr(agent, "find_agy_binary", lambda: "/mock/bin/agy")
    assert agent.run_agent_prompt("Test prompt", model="model with space", data_dir=tmp_path,
                                   cwd=tmp_path, print_timeout="2m")[0] == 0
    cmd, kwargs = observed[-1]
    assert cmd[0] == "/mock/bin/agy" and cmd[cmd.index("--model") + 1] == "model with space"
    assert kwargs["timeout_sec"] == 150 and kwargs["parse_stream_json"] is True
    assert kwargs["task_name"] == "前沿简报"
    agent.run_agent_prompt("Test prompt", model="model with space", data_dir=tmp_path / "dir with space",
                           agent_cmd="fake {model} {prompt_file} {data_dir}", cwd=tmp_path, print_timeout="30s")
    cmd, kwargs = observed[-1]
    assert cmd[1] == "model with space" and cmd[3] == str(tmp_path / "dir with space")
    assert kwargs["timeout_sec"] == 30 and kwargs["parse_stream_json"] is False
    assert not Path(cmd[2]).exists()
    def failing(cmd, **kwargs):
        observed.append((cmd, kwargs))
        raise TimeoutError("stop")
    monkeypatch.setattr(agent, "_run_subprocess_streaming", failing)
    with pytest.raises(TimeoutError):
        agent.run_agent_prompt("Test prompt", model="m", data_dir=tmp_path,
                               agent_cmd="fake {model} {prompt_file} {data_dir}")
    assert not Path(observed[-1][0][2]).exists()
    monkeypatch.setattr(agent, "find_agy_binary", lambda: None)
    with pytest.raises(ValueError, match="prompt-only"):
        agent.run_agent_prompt("p", model="m", data_dir=tmp_path)

    # Codex backend constructs `codex exec` with high reasoning effort and reads `-o` output file
    fake_ext_bin = tmp_path / ".vscode" / "extensions" / "openai.chatgpt-1.0.0-darwin-arm64" / "bin" / "macos-aarch64" / "codex"
    fake_ext_bin.parent.mkdir(parents=True)
    fake_ext_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_ext_bin.chmod(0o755)
    assert agent.find_codex_binary(home_dir=tmp_path, which_fn=lambda _: None) == str(fake_ext_bin)

    def codex_execute(cmd, **kwargs):
        observed.append((cmd, kwargs))
        out_path = Path(cmd[cmd.index("-o") + 1])
        out_path.write_text('{"overview":"ok","items":[]}', encoding="utf-8")
        return 0, "noisy stdout banner", ""

    monkeypatch.setattr(agent, "_run_subprocess_streaming", codex_execute)
    monkeypatch.setattr(agent, "find_codex_binary", lambda: "/mock/bin/codex")
    rc, stdout, _ = agent.run_agent_prompt(
        "Curate prompt", model="gpt-6.1-sol", data_dir=tmp_path,
        backend="codex", reasoning_effort="high", cwd=tmp_path, print_timeout="3m",
    )
    assert rc == 0 and stdout == '{"overview":"ok","items":[]}'
    cmd, kwargs = observed[-1]
    assert cmd[:4] == ["/mock/bin/codex", "exec", "--model", "gpt-6.1-sol"]
    assert 'model_reasoning_effort="high"' in cmd
    assert "-s" in cmd and cmd[cmd.index("-s") + 1] == "read-only"
    assert "--ephemeral" in cmd and "--skip-git-repo-check" in cmd
    assert cmd[cmd.index("--web-search") + 1] == "disabled"
    assert "--no-read-memories" in cmd and "--no-subagents" in cmd
    assert cmd[-1] == "-" and kwargs["stdin_text"] == "Curate prompt"
    assert kwargs["timeout_sec"] == 180 and kwargs["parse_stream_json"] is False
    agent.run_agent_prompt("Search prompt", model="gpt-6.1-sol", data_dir=tmp_path,
                           backend="codex", enable_search=True, isolate_cwd=True,
                           output_schema={"type":"object", "additionalProperties":False,
                                          "required":["ok"], "properties":{"ok":{"type":"boolean"}}},
                           cwd=tmp_path, print_timeout="3m")
    search_cmd = observed[-1][0]
    search_kwargs = observed[-1][1]
    assert search_cmd[:4] == ["/mock/bin/codex", "exec", "--model", "gpt-6.1-sol"]
    assert search_cmd[search_cmd.index("--web-search") + 1] == "live"
    assert "--output-schema" in search_cmd and search_kwargs["cwd"] != str(tmp_path)
    assert str(search_kwargs["cwd"]).endswith("/work")
    agent.run_agent_prompt("No search", model="gpt-6.1-sol", data_dir=tmp_path,
                           backend="codex", enable_search=False, cwd=tmp_path, print_timeout="3m")
    no_search_cmd = observed[-1][0]
    assert no_search_cmd[:2] == ["/mock/bin/codex", "exec"]
    assert no_search_cmd[no_search_cmd.index("--web-search") + 1] == "disabled"
    monkeypatch.setattr(agent, "find_codex_binary", lambda: None)
    with pytest.raises(ValueError, match="codex"):
        agent.run_agent_prompt("p", model="gpt-6.1-sol", data_dir=tmp_path, backend="codex")


def test_shared_json_extractor_retains_curriculum_default():
    assert agent.extract_json_object_from_text('{"items": []}') is None
    assert agent.extract_json_object_from_text('prefix ```json\n{"modules": []}\n```') == {"modules": []}
    assert agent.extract_json_object_from_text('prefix {"items": []} suffix', required_key="items") == {"items": []}
    assert agent.extract_json_object_from_text('{"overview":"x"}', required_key=None) == {"overview": "x"}


def test_cli_prompt_only_dryrun_save_stdin_export_and_seen(store, raw, monkeypatch, tmp_path):
    before = snapshot_learning(store)
    raw_file = tmp_path / "raw.json"
    raw_file.write_text(json.dumps({"ok": True, **raw.to_dict()}))
    prompts = []
    def fake_runner(prompt, **kwargs):
        prompts.append(prompt)
        return 0, json.dumps(payload()), ""
    monkeypatch.setattr(agent, "run_agent_prompt", fake_runner)
    def run(*args):
        out, err = [], []
        rc = main(["briefing", "curate", "--data-dir", str(store.data_dir), "--json", *args],
                  output_fn=out.append, error_fn=err.append)
        assert rc == 0, err
        return json.loads(out[0])
    result = run("--input", str(raw_file), "--prompt-only")
    assert "宁缺毋滥" in result["prompt"] and not prompts
    assert not store.briefings_dir.exists()
    assert run("--input", str(raw_file), "--dry-run")["mode"] == "curated"
    assert not store.briefings_dir.exists()
    html = tmp_path / "dashboard.html"
    monkeypatch.setattr("sys.stdin", StringIO(raw_file.read_text()))
    result = run("--input", "-", "--date", "2026-12-18", "--export-viz", str(html))
    assert result["mode"] == "curated" and result["date"] == "2026-12-18"
    assert len(result["items"]) == 1
    assert len(b.load_seen(store.briefings_dir)["items"]) == 3
    assert '"as_of_date":"2026-12-18"' in html.read_text()
    assert snapshot_learning(store) == before


def test_cli_rich_fetch_and_errors_are_structured(store, monkeypatch, tmp_path):
    b.save_feeds_config(store.briefings_dir, b.DEFAULT_FEEDS[:1])
    long_summary = "x" * 1800
    rss = f'<rss><channel><item><guid>new</guid><title>T</title><description>{long_summary}</description></item></channel></rss>'.encode()
    monkeypatch.setattr(b, "fetch_feed_bytes", lambda *a, **k: rss)
    out, err = [], []
    base = ["briefing", "curate", "--data-dir", str(store.data_dir), "--json"]
    assert main([*base, "--prompt-only"], output_fn=out.append, error_fn=err.append) == 0
    prompt = json.loads(out.pop())["prompt"]
    assert "x" * 1597 + "..." in prompt and "x" * 1601 not in prompt
    assert not (store.briefings_dir / "seen.json").exists()
    for extra in (["--max-items", "0", "--prompt-only"], ["--input", str(tmp_path / "missing")],
                  ["--dry-run", "--export-viz", str(tmp_path / "x.html")], ["--agent-timeout", "bad"]):
        assert main([*base, *extra], output_fn=out.append, error_fn=err.append) == 1
        assert json.loads(err[-1])["error"]["code"] == "ERR_INVALID_ARGUMENT"
    def fetch_fail(*a, **k):
        raise ValueError("failed source")
    monkeypatch.setattr(b, "fetch_feed_bytes", fetch_fail)
    assert main(base, output_fn=out.append, error_fn=err.append) == 1
    assert "全部目标信源" in json.loads(err[-1])["error"]["message"]
    assert not list(store.briefings_dir.glob("????-??-??.json"))


@pytest.mark.parametrize("overview", [None, "", " \n\t ", 0, False])
def test_all_noise_requires_nonempty_string_overview(raw, overview):
    with pytest.raises(ValueError, match="^筛选后无入选条目时必须提供非空 overview 说明过滤原因$"):
        c.validate_and_merge_curated_report(raw, {"overview": overview, "items": []}, allowed_modules=[])


def test_hallucinated_ids_cannot_claim_all_noise(raw):
    with pytest.raises(ValueError, match="^精炼结果未保留任何有效候选 ID$"):
        c.validate_and_merge_curated_report(
            raw, {"overview": "本期候选全为噪音。", "items": [{"id": "invented"}]}, allowed_modules=[],
        )


@pytest.mark.parametrize("takeaway", [None, "", " \t", 0, False, "无前缀的解释", "解释【踩坑与边界】"])
def test_selected_item_requires_perspective_prefix(raw, takeaway):
    data = payload()
    data["items"][0]["takeaway"] = takeaway
    with pytest.raises(ValueError, match="takeaway"):
        c.validate_and_merge_curated_report(raw, data, allowed_modules=[])


def test_selected_item_cannot_omit_takeaway(raw):
    data = payload()
    del data["items"][0]["takeaway"]
    with pytest.raises(ValueError, match="takeaway"):
        c.validate_and_merge_curated_report(raw, data, allowed_modules=[])


@pytest.mark.parametrize("perspective", c.PERSPECTIVES)
def test_selected_item_accepts_each_perspective(raw, perspective):
    data = payload()
    data["items"][0]["takeaway"] = perspective + "可复用原理。"
    report = c.validate_and_merge_curated_report(raw, data, allowed_modules=[])
    assert report.items[0].takeaway == perspective + "可复用原理。"


def test_all_noise_cli_saves_empty_curated_report_and_marks_all_candidates_seen(store, raw, monkeypatch, tmp_path):
    before = snapshot_learning(store)
    source = tmp_path / "raw.json"
    source.write_text(json.dumps(raw.to_dict()), encoding="utf-8")
    overview = "本期候选均为依赖更新、泛泛观点或重复信息，已全部过滤。"
    validated = c.validate_and_merge_curated_report(raw, {"overview": overview, "items": []}, allowed_modules=[])
    assert validated.mode == "curated" and validated.items == [] and validated.overview == overview
    assert validated.sources_status == raw.sources_status
    prompts = []
    def all_noise_runner(prompt, **kwargs):
        prompts.append(prompt)
        return 0, json.dumps({"overview": overview, "items": []}), ""
    monkeypatch.setattr(agent, "run_agent_prompt", all_noise_runner)
    out, err = [], []
    assert main(["briefing", "curate", "--data-dir", str(store.data_dir), "--input", str(source), "--json"],
                output_fn=out.append, error_fn=err.append) == 0, err
    result = json.loads(out[0])
    assert result["mode"] == "curated" and result["items"] == [] and result["overview"] == overview
    assert len(prompts) == 1
    assert set(b.load_seen(store.briefings_dir)["items"]) == {item.id for item in raw.items}
    assert b.load_recent_briefings(store.briefings_dir)[0] == validated.to_dict()
    assert snapshot_learning(store) == before


def test_cli_curate_zero_new_preserves_existing_and_include_seen_overwrites(store, monkeypatch):
    b.save_feeds_config(store.briefings_dir, b.DEFAULT_FEEDS[:1])
    rss = b'<rss><channel><item><guid>p1</guid><title>Paper One</title><description>Abstract</description></item></channel></rss>'
    monkeypatch.setattr(b, "fetch_feed_bytes", lambda *a, **k: rss)
    import hashlib
    item_id = hashlib.sha256(b"p1").hexdigest()[:16]
    calls = []
    def fake_runner(prompt, **kwargs):
        calls.append(prompt)
        return 0, json.dumps({
            "overview": f"精炼第 {len(calls)} 次",
            "items": [{
                "id": item_id, "title": f"精炼标题第 {len(calls)} 版", "summary": "精炼后的真实核心事实摘要。",
                "takeaway": "【设计取舍】明确说明方案前提与代价。", "tags": ["Harness", "上下文"],
            }],
        }), ""
    monkeypatch.setattr(agent, "run_agent_prompt", fake_runner)
    base = ["briefing", "curate", "--data-dir", str(store.data_dir), "--date", "2026-12-19", "--json"]
    out, err = [], []
    assert main(base, output_fn=out.append, error_fn=err.append) == 0, err
    assert json.loads(out[-1])["items"][0]["title"] == "精炼标题第 1 版"
    # Second run finds 0 new unread items -> skips LLM and keeps existing curated item
    assert main(base, output_fn=out.append, error_fn=err.append) == 0, err
    second = json.loads(out[-1])
    assert len(calls) == 1 and [i["title"] for i in second["items"]] == ["精炼标题第 1 版"]
    assert second["overview"] == "精炼第 1 次"
    # Explicit --include-seen re-curates and overwrites
    assert main([*base, "--include-seen"], output_fn=out.append, error_fn=err.append) == 0, err
    third = json.loads(out[-1])
    assert len(calls) == 2 and [i["title"] for i in third["items"]] == ["精炼标题第 2 版"]
