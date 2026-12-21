"""Unit tests for `scripts/clean_local_data.py` and `scripts/init_skills.py`."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tomllib
from types import ModuleType
from typing import Any, Mapping

from knowtree import agent_runner as curriculum_agent
from knowtree.setup import integrations
from knowtree.setup import onboarding
from knowtree.core.models import CeilingMode, CourseOrigin, LeafNode
from knowtree.core.storage import KnowTreeStore

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "clean_local_data.py"


def _load_clean_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("clean_local_data", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _populate_knowtree_dir(base: Path) -> None:
    (base / "trees").mkdir(parents=True, exist_ok=True)
    (base / "specs").mkdir(parents=True, exist_ok=True)
    (base / "chat_file_source" / "2026-12").mkdir(parents=True, exist_ok=True)
    (base / "chat_file_source" / ".index.json").write_text('{"schema_version":1,"files":{}}\n', encoding="utf-8")
    (base / "chat_file_source" / "2026-12" / "links.md").write_text("# links\n", encoding="utf-8")
    (base / "chat_file_source" / "2026-12" / "attachment.pdf").write_bytes(b"file")
    (base / "config.json").write_text('{"schema_version":"1.0"}\n', encoding="utf-8")
    (base / "changelog.jsonl").write_text("{}\n", encoding="utf-8")
    (base / ".init_state.json").write_text('{"status":"in_progress"}\n', encoding="utf-8")
    (base / "trees" / "cs336.json").write_text("{}\n", encoding="utf-8")
    (base / "specs" / "cs336_llm_scratch.json").write_text("{}\n", encoding="utf-8")
    (base / "dashboard.html").write_text("<html></html>", encoding="utf-8")
    (base / ".knowtree.lock").write_text("", encoding="utf-8")
    # Unrelated user file must NEVER be deleted
    (base / "unrelated_note.txt").write_text("keep me", encoding="utf-8")


def test_briefings_clean_preserves_feeds_with_keep_config_and_interactions(tmp_path: Path) -> None:
    from knowtree.briefing.feeds import init_feeds
    clean = _load_clean_script()
    workspace = tmp_path / "workspace"
    data_dir = workspace / "data"
    inbox = data_dir / "briefings"
    init_feeds(inbox)
    (inbox / "seen.json").write_text('{"schema_version":1,"items":{}}', encoding="utf-8")
    (inbox / "2026-12-17.json").write_text("{}", encoding="utf-8")
    before = {p.name: p.read_bytes() for p in inbox.iterdir()}
    out: list[str] = []
    def no_prompt(_):
        raise AssertionError("briefings must not count as learning interactions")
    assert clean.main(["--workspace-only", "--mode", "interactions"], workspace_root=workspace,
                      input_fn=no_prompt, output_fn=out.append) == 0
    assert {p.name: p.read_bytes() for p in inbox.iterdir()} == before
    assert clean.main(["--workspace-only", "--mode", "all", "--keep-config", "--dry-run"],
                      workspace_root=workspace, output_fn=out.append) == 0
    assert "2026-12-17.json" in "\n".join(out)
    assert {p.name: p.read_bytes() for p in inbox.iterdir()} == before
    assert clean.main(["--workspace-only", "--mode", "all", "--keep-config", "--yes"],
                      workspace_root=workspace, output_fn=out.append) == 0
    assert [p.name for p in inbox.iterdir()] == ["feeds.json"]
    assert inbox.joinpath("feeds.json").read_bytes() == before["feeds.json"]
    assert clean.main(["--workspace-only", "--mode", "all", "--yes"], workspace_root=workspace,
                      output_fn=out.append) == 0
    assert not inbox.exists()


def _sample_spec(
    *,
    course_id: str,
    discipline: str,
    name: str,
    origin: str = "added",
    ceiling_mode: str = "ebbinghaus",
    initial_rating: int = 0,
    bad_concept: bool = False,
) -> dict[str, Any]:
    concept_a = "非法/斜杠概念" if bad_concept else "核心概念甲"
    return {
        "course_id": course_id,
        "discipline": discipline,
        "name": name,
        "origin": origin,
        "ceiling_mode": ceiling_mode,
        "initial_rating": initial_rating,
        "sources": ["https://ocw.mit.edu/courses/example/"],
        "modules": [
            {
                "id": "core_foundations",
                "name": "核心基础",
                "concepts": [concept_a, "核心概念乙"],
            },
            {
                "id": "advanced_methods",
                "name": "进阶方法",
                "concepts": ["进阶概念甲", "进阶概念乙"],
            },
        ],
    }


def test_clean_local_data_dry_run_keep_config_and_full_clean(tmp_path: Path) -> None:
    mod = _load_clean_script()

    fake_home_data = tmp_path / "home_knowtree"
    fake_workspace = tmp_path / "workspace"
    _populate_knowtree_dir(fake_home_data)
    _populate_knowtree_dir(fake_workspace / "data")
    (fake_workspace / "dashboard.html").write_text("<html></html>", encoding="utf-8")

    # 1. --dry-run deletes nothing
    out: list[str] = []
    code = mod.main(
        ["--data-dir", str(fake_home_data), "--dry-run"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    )
    assert code == 0
    assert "dry-run" in "\n".join(out)
    assert (fake_home_data / "trees" / "cs336.json").exists()
    assert (fake_home_data / ".init_state.json").exists()
    assert (fake_workspace / "dashboard.html").exists()


    # 2. Interactive cancel ('n') deletes nothing
    out.clear()
    code = mod.main(
        ["--data-dir", str(fake_home_data)],
        workspace_root=fake_workspace,
        input_fn=lambda _: "n",
        output_fn=out.append,
    )
    assert code == 0
    assert "已取消" in "\n".join(out)
    assert (fake_home_data / "config.json").exists()

    # 3. --home-only --keep-config --yes keeps config.json, unrelated files, and workspace data
    out.clear()
    code = mod.main(
        ["--home-only", "--data-dir", str(fake_home_data), "--keep-config", "--yes"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    )
    assert code == 0
    assert (fake_home_data / "config.json").exists()
    assert (fake_home_data / "unrelated_note.txt").exists()
    assert not (fake_home_data / ".init_state.json").exists()
    assert not (fake_home_data / "trees").exists()
    assert not (fake_home_data / "specs").exists()
    assert not (fake_home_data / "changelog.jsonl").exists()
    assert not (fake_home_data / "dashboard.html").exists()
    assert (fake_workspace / "data" / "trees" / "cs336.json").exists()

    # 4. --workspace-only --yes cleans workspace data/ and dashboard.html only
    out.clear()
    code = mod.main(
        ["--workspace-only", "--yes"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    )
    assert code == 0
    assert not (fake_workspace / "data" / "trees").exists()
    assert not (fake_workspace / "data" / "config.json").exists()
    assert not (fake_workspace / "data" / ".init_state.json").exists()
    assert not (fake_workspace / "dashboard.html").exists()
    assert (fake_workspace / "data" / "unrelated_note.txt").exists()
    assert (fake_home_data / "config.json").exists()

    # 5. Full --yes wipes remaining config.json in fake_home_data
    out.clear()
    code = mod.main(
        ["--data-dir", str(fake_home_data), "--yes"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    )
    assert code == 0
    assert not (fake_home_data / "config.json").exists()
    assert (fake_home_data / "unrelated_note.txt").exists()


def test_init_skills_builtin_onboarding_interactive_and_safety(
    tmp_path: Path,
) -> None:
    mod = onboarding
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    custom_dir = tmp_path / "project_skills"
    extra_spec = tmp_path / "mit_spec.json"
    extra_spec.write_text(
        json.dumps(
            {
                "course_id": "mit_6s081",
                "discipline": "计算机系统",
                "name": "MIT 6.S081",
                "origin": "added",
                "ceiling_mode": "ebbinghaus",
                "initial_rating": 30,
                "sources": ["https://pdos.csail.mit.edu/6.828/"],
                "modules": [
                    {"id": "vm", "name": "虚拟内存", "concepts": ["多级页表", "COW Fork"]},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    discovered = mod.discover_skills()
    assert [p.name for p in discovered] == ["knowtree-curriculum", "knowtree-learning"]

    # 1. --non-interactive --dry-run creates neither symlinks nor data dir
    out: list[str] = []
    code = mod.run_onboarding(
        ["--non-interactive", "--use-builtin", "--target", "all", "--dry-run"],
        home_dir=fake_home,
        output_fn=out.append,
        which_fn=lambda _: "/usr/local/bin/knowtree",
    )
    assert code == 0
    assert not (fake_home / ".agents" / "skills").exists()
    assert not (fake_home / ".knowtree").exists()

    # 2. Full non-interactive offline onboarding: Skills + User Profile + LA + CS336 + extra-spec + viz
    viz_out = tmp_path / "init_dashboard.html"
    out.clear()
    code = mod.run_onboarding(
        [
            "--non-interactive",
            "--use-builtin",
            "--target",
            "all",
            "--education",
            "博士一年级",
            "--major",
            "人工智能",
            "--course",
            "线性代数:熟悉",
            "--course",
            "CS336:略有印象",
            "--extra-spec",
            str(extra_spec),
            "--export-viz",
            str(viz_out),
            "--date",
            "2026-12-12",
        ],
        home_dir=fake_home,
        output_fn=out.append,
        which_fn=lambda _: "/Users/me/.local/bin/knowtree",
    )
    assert code == 0, "\n".join(out)
    assert (fake_home / ".agents" / "skills" / "knowtree-learning").is_symlink()
    assert (fake_home / ".gemini" / "config" / "skills" / "knowtree-curriculum").is_symlink()
    assert (fake_home / ".claude" / "skills" / "knowtree-learning").is_symlink()
    assert viz_out.is_file()
    # Checkpoint file cleaned up upon full completion
    assert not (fake_home / ".knowtree" / ".init_state.json").exists()

    store = KnowTreeStore(fake_home / ".knowtree")
    assert store.is_initialized() is True
    cfg = store.load_config()
    assert cfg.user.education == "博士一年级"
    assert cfg.user.major == "人工智能"
    assert "CS336" in cfg.user.focus_topics
    assert "Learn Claude Code" in cfg.user.focus_topics
    assert "CMU 11-768" in cfg.user.focus_topics
    from knowtree.core.templates import OTHER_KNOWLEDGE_COURSE_IDS
    courses = {c.course_id: c for c in store.list_courses()}
    assert set(courses.keys()) == {
        "math_linear_algebra",
        "cs336_llm_scratch",
        "learn_claude_code",
        "cmu_11768_ai_agents",
        "mit_6s081",
        *OTHER_KNOWLEDGE_COURSE_IDS,
    }
    assert courses["math_linear_algebra"].origin == CourseOrigin.COLD_START
    assert courses["math_linear_algebra"].ceiling_mode == CeilingMode.FULL
    assert courses["math_linear_algebra"].initial_rating == 60
    assert courses["cs336_llm_scratch"].origin == CourseOrigin.ADDED
    assert courses["cs336_llm_scratch"].ceiling_mode == CeilingMode.EBBINGHAUS
    assert courses["cs336_llm_scratch"].initial_rating == 10
    assert courses["learn_claude_code"].ceiling_mode == CeilingMode.EBBINGHAUS
    assert courses["learn_claude_code"].initial_rating == 0
    assert courses["cmu_11768_ai_agents"].ceiling_mode == CeilingMode.EBBINGHAUS
    assert courses["cmu_11768_ai_agents"].initial_rating == 0
    assert courses["mit_6s081"].initial_rating == 30
    for cid in OTHER_KNOWLEDGE_COURSE_IDS:
        assert courses[cid].discipline == "其他知识"
        assert courses[cid].initial_rating == 0
        assert courses[cid].modules == []

    # Re-running without --force-data preserves existing tree and skips existing symlinks
    out.clear()
    code = mod.run_onboarding(
        ["--non-interactive", "--use-builtin"],
        home_dir=fake_home,
        output_fn=out.append,
        which_fn=lambda _: "/Users/me/.local/bin/knowtree",
    )
    assert code == 0
    joined = "\n".join(out)
    assert "已挂载（跳过）" in joined
    assert "保留现有知识树" in joined

    # Re-running interactively without --force-data skips already-initialized default courses before prompting
    out.clear()
    asked: list[str] = []
    code = mod.run_onboarding(
        ["--use-builtin", "--skip-skills", "--skip-mcp"],
        home_dir=fake_home,
        input_fn=lambda prompt: (asked.append(prompt) or "n"),
        output_fn=out.append,
        which_fn=lambda _: "/Users/me/.local/bin/knowtree",
    )
    assert code == 0
    assert asked == []
    interactive_joined = "\n".join(out)
    assert "已存在，跳过默认课《线性代数》" in interactive_joined
    assert "已存在，跳过默认课《CS336》" in interactive_joined

    # 3. --status reports both Skill mount status and initialized knowledge tree
    out.clear()
    code = mod.run_onboarding(
        ["--status"],
        home_dir=fake_home,
        output_fn=out.append,
        which_fn=lambda _: "/Users/me/.local/bin/knowtree",
    )
    assert code == 0
    status_text = "\n".join(out)
    assert "已软链（指向当前仓库）" in status_text
    assert "博士一年级 · 人工智能" in status_text
    assert "线性代数" in status_text
    assert "CS336" in status_text
    assert "knowtree-mcp:" in status_text

    # 4. Interactive onboarding (builtin) rejecting 100/精通 cleanly
    interactive_data = tmp_path / "interactive_kt"
    answers = [
        "研究生一年级",  # education
        "计算机科学与技术",  # major
        "y",            # include 线性代数
        "y",            # include CS336
        "y",            # include Learn Claude Code
        "y",            # include CMU 11-768
        "强化学习",     # extra focus topic tag
        "100",          # invalid -> re-prompt
        "精通",         # invalid -> re-prompt
        "较为了解",     # 线性代数 -> 30
        "0",            # CS336 -> 0
        "10",           # Learn Claude Code -> 10
        "0",            # CMU 11-768 -> 0
    ]
    ans_iter = iter(answers)
    out.clear()
    code = mod.run_onboarding(
        [
            "--use-builtin",
            "--dir",
            str(custom_dir),
            "--data-dir",
            str(interactive_data),
            "--date",
            "2026-12-12",
        ],
        home_dir=fake_home,
        input_fn=lambda _: next(ans_iter),
        output_fn=out.append,
        which_fn=lambda _: None,
    )
    assert code == 0, "\n".join(out)
    assert "无效输入" in "\n".join(out)
    int_store = KnowTreeStore(interactive_data)
    assert set(int_store.load_config().user.focus_topics) == {
        "CS336", "Learn Claude Code", "CMU 11-768", "强化学习"
    }
    assert int_store.load_course("math_linear_algebra").initial_rating == 30
    assert int_store.load_course("cs336_llm_scratch").initial_rating == 0
    assert int_store.load_course("learn_claude_code").initial_rating == 10
    assert int_store.load_course("cmu_11768_ai_agents").initial_rating == 0

    # 6. Conflict protection without --force vs overwrite with --force --copy --skip-data
    conflict_dir = tmp_path / "conflict_skills"
    existing = conflict_dir / "knowtree-learning"
    existing.mkdir(parents=True)
    (existing / "old.txt").write_text("old", encoding="utf-8")

    out.clear()
    code = mod.run_onboarding(
        ["--dir", str(conflict_dir), "--skip-data"],
        home_dir=fake_home,
        output_fn=out.append,
        which_fn=lambda _: "/usr/local/bin/knowtree",
    )
    assert code == 1
    assert (existing / "old.txt").exists()

    out.clear()
    code = mod.run_onboarding(
        ["--dir", str(conflict_dir), "--copy", "--force", "--skip-data"],
        home_dir=fake_home,
        output_fn=out.append,
        which_fn=lambda _: "/usr/local/bin/knowtree",
    )
    assert code == 0
    assert (existing / "SKILL.md").is_file()
    assert not (existing / "old.txt").exists()


def test_init_skills_agent_mode_validation_retry_and_stdout_fallback(
    tmp_path: Path,
) -> None:
    """Default agent mode invokes Gemini 4 Neon (High) + knowtree-curriculum, retries validation errors."""
    mod = onboarding
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    data_dir = tmp_path / "agent_kt"

    calls: list[dict[str, Any]] = []
    la_attempts = {"count": 0}

    def fake_runner(
        prompt: str,
        spec_path: Path,
        course_entry: Mapping[str, Any],
        model: str,
        d_dir: Path,
    ) -> tuple[int, str, str]:
        calls.append(
            {
                "course_id": course_entry["course_id"],
                "name": course_entry["name"],
                "model": model,
                "prompt": prompt,
                "spec_path": spec_path,
            }
        )
        assert model == "gemini-4-neon-high"
        assert "优先查找 2026 年" in prompt
        assert "官方章节/单元边界" in prompt
        assert "最多 30 个模块" in prompt
        assert "不超过 200 个" in prompt
        assert "knowtree import-course --spec" not in prompt
        assert "2026" in prompt
        assert spec_path.parent == (tmp_path / "custom_specs").resolve()

        cid = str(course_entry["course_id"])
        if cid == "math_linear_algebra":
            la_attempts["count"] += 1
            # First attempt returns forbidden '/' in concept name -> triggers error-feedback retry!
            bad = la_attempts["count"] == 1
            if not bad:
                assert "cannot contain '/'" in prompt
            spec = _sample_spec(
                course_id="math_linear_algebra",
                discipline="数学基础",
                name="线性代数",
                origin="cold_start",
                ceiling_mode="full",
                initial_rating=60,
                bad_concept=bad,
            )
            spec_path.parent.mkdir(parents=True, exist_ok=True)
            spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            return 0, f"Wrote {spec_path}", ""

        if cid == "cs336_llm_scratch":
            # Test stdout JSON extraction fallback (agent prints JSON instead of writing file)
            spec = _sample_spec(
                course_id="cs336_llm_scratch",
                discipline="大模型与系统前沿",
                name="CS336",
                origin="added",
                ceiling_mode="ebbinghaus",
                initial_rating=0,
            )
            return 0, "```json\n" + json.dumps(spec, ensure_ascii=False) + "\n```", ""

        # Extra dynamically requested course via --course (agent refines placeholder id -> canonical id)
        spec = _sample_spec(
            course_id="probability_statistics",
            discipline="数学基础",
            name=str(course_entry["name"]),
            origin="cold_start",
            ceiling_mode="full",
            initial_rating=30,
        )
        spec_path.parent.mkdir(parents=True, exist_ok=True)
        spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        return 0, "ok", ""

    specs_dir = tmp_path / "custom_specs"
    out: list[str] = []
    code = mod.run_onboarding(
        [
            "--non-interactive",
            "--data-dir",
            str(data_dir),
            "--specs-dir",
            str(specs_dir),
            "--course",
            "线性代数:60",
            "--course",
            "CS336:0",
            "--skip-course",
            "Learn Claude Code,CMU 11-768",
            "--course",
            "概率论与数理统计:30:cold_start",
            "--date",
            "2026-12-12",
        ],
        home_dir=fake_home,
        output_fn=out.append,
        which_fn=lambda _: "/usr/local/bin/knowtree",
        agent_runner=fake_runner,
    )
    assert code == 0, "\n".join(out)
    # LA ran twice (1 bad + 1 fixed), CS336 once, Probability once -> 4 total calls
    assert len(calls) == 4
    assert la_attempts["count"] == 2
    assert "自动修复" in "\n".join(out)
    assert not (data_dir / ".init_state.json").exists()
    # All 3 web-researched structured specs archived canonically under specs_dir
    archived_files = sorted(p.name for p in specs_dir.glob("*.json"))
    assert archived_files == [
        "cs336_llm_scratch.json",
        "math_linear_algebra.json",
        "probability_statistics.json",
    ]

    from knowtree.core.templates import OTHER_KNOWLEDGE_COURSE_NAMES
    store = KnowTreeStore(data_dir)
    courses = {c.name: c for c in store.list_courses()}
    assert set(courses.keys()) == {
        "线性代数", "CS336", "概率论与数理统计", *OTHER_KNOWLEDGE_COURSE_NAMES,
    }
    for cat in OTHER_KNOWLEDGE_COURSE_NAMES:
        assert courses[cat].discipline == "其他知识"
        assert courses[cat].modules == []
    assert courses["线性代数"].ceiling_mode == CeilingMode.FULL
    assert courses["CS336"].ceiling_mode == CeilingMode.EBBINGHAUS
    assert courses["概率论与数理统计"].origin == CourseOrigin.COLD_START
    assert courses["概率论与数理统计"].initial_rating == 30


def test_init_skills_always_creates_other_knowledge_fallback(tmp_path: Path) -> None:
    from knowtree.core.templates import OTHER_KNOWLEDGE_COURSE_IDS
    data_dir = tmp_path / "data"
    home = tmp_path / "home"
    home.mkdir()
    code = onboarding.run_onboarding(
        ["--non-interactive", "--use-builtin", "--skip-course", "计算机",
         "--skip-skills", "--data-dir", str(data_dir)],
        home_dir=home, output_fn=lambda _: None,
    )
    assert code == 0
    assert OTHER_KNOWLEDGE_COURSE_IDS.issubset(
        {c.course_id for c in KnowTreeStore(data_dir).list_courses()}
    )
    assert KnowTreeStore(data_dir).load_config().source_dir == str(onboarding.DEFAULT_SOURCE_DIR.resolve())


def test_init_skills_source_dir_override_is_persisted(tmp_path: Path) -> None:
    source_dir = tmp_path / "custom-source-archive"
    data_dir = tmp_path / "data"
    code = onboarding.run_onboarding(
        ["--non-interactive", "--use-builtin", "--skip-skills", "--skip-mcp",
         "--skip-course", "线性代数", "--skip-course", "CS336", "--skip-course", "Learn Claude Code",
         "--skip-course", "CMU 11-768", "--data-dir", str(data_dir), "--source-dir", str(source_dir)],
        output_fn=lambda _: None,
    )
    assert code == 0
    assert KnowTreeStore(data_dir).load_config().source_dir == str(source_dir.resolve())


def test_initialized_onboarding_backfills_source_dir_only_outside_dry_run(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    home = tmp_path / "home"
    home.mkdir()
    base_args = [
        "--non-interactive", "--use-builtin", "--skip-skills", "--skip-mcp",
        "--skip-course", "线性代数", "--skip-course", "CS336",
        "--skip-course", "Learn Claude Code", "--skip-course", "CMU 11-768",
        "--data-dir", str(data_dir),
    ]
    assert onboarding.run_onboarding(base_args, home_dir=home, output_fn=lambda _: None) == 0
    store = KnowTreeStore(data_dir)
    config = store.load_config()
    config.source_dir = None
    store.save_config(config)

    override = tmp_path / "override-archive"
    assert onboarding.run_onboarding(
        [*base_args, "--source-dir", str(override), "--dry-run"],
        home_dir=home, output_fn=lambda _: None,
    ) == 0
    assert store.load_config().source_dir is None

    assert onboarding.run_onboarding(
        [*base_args, "--source-dir", str(override)],
        home_dir=home, output_fn=lambda _: None,
    ) == 0
    assert store.load_config().source_dir == str(override.resolve())


def test_init_skills_rerun_skips_imported_courses_and_reuses_archive(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    data_dir = tmp_path / "data"
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir()
    archived = specs_dir / "cs336_llm_scratch.json"
    archived.write_text(json.dumps(_sample_spec(
        course_id="cs336_llm_scratch", discipline="大模型与系统前沿", name="CS336",
        origin="added", ceiling_mode="ebbinghaus", initial_rating=30,
    ), ensure_ascii=False), encoding="utf-8")

    calls: list[str] = []
    def runner(prompt: str, spec_path: Path, entry: Mapping[str, Any], model: str,
               d_dir: Path) -> tuple[int, str, str]:
        calls.append(str(entry["course_id"]))
        raise AssertionError("A valid archived Spec must be imported without running the Agent")

    out: list[str] = []
    code = onboarding.run_onboarding([
        "--non-interactive", "--data-dir", str(data_dir), "--specs-dir", str(specs_dir),
        "--course", "CS336:30", "--skip-course", "线性代数,Learn Claude Code,CMU 11-768",
    ], home_dir=home, output_fn=out.append, agent_runner=runner)
    assert code == 0, "\n".join(out)
    assert not calls
    assert KnowTreeStore(data_dir).load_course("cs336_llm_scratch").initial_rating == 30
    assert not (data_dir / ".init_state.json").exists()

    # A second run sees the course file and skips it without any checkpoint flags.
    out.clear()
    code = onboarding.run_onboarding([
        "--non-interactive", "--data-dir", str(data_dir), "--specs-dir", str(specs_dir),
        "--course", "CS336:30", "--skip-course", "线性代数,Learn Claude Code,CMU 11-768",
    ], home_dir=home, output_fn=out.append, agent_runner=runner)
    assert code == 0, "\n".join(out)
    assert "已导入，跳过" in "\n".join(out)
    assert not (data_dir / ".init_state.json").exists()


def test_onboarding_parser_has_no_checkpoint_compatibility_flags() -> None:
    options = {option for action in onboarding.build_parser()._actions for option in action.option_strings}
    assert "--resume" not in options
    assert "--restart" not in options
    assert "--agent-timeout" in options
    assert "--print-timeout" not in options


def test_config_dry_run_is_read_only_and_adds_general_inbox(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    config = tmp_path / "init.json"
    config.write_text(json.dumps({
        "user": {"education": "研究生", "major": "计算机"},
        "courses": [{
            "course_id": "dry_config_course", "discipline": "工程", "name": "配置课程",
            "origin": "added", "ceiling_mode": "ebbinghaus", "initial_rating": 0,
            "modules": [{"id": "core", "name": "核心", "concepts": ["概念"]}],
        }],
    }, ensure_ascii=False), encoding="utf-8")
    data_dir = tmp_path / "data"
    out: list[str] = []
    code = onboarding.run_onboarding([
        "--config", str(config), "--dry-run", "--skip-skills", "--skip-mcp",
        "--data-dir", str(data_dir),
    ], home_dir=home, output_fn=out.append)
    assert code == 0
    assert "14 门课程" in "\n".join(out)
    assert not data_dir.exists()


def test_agent_zero_exit_without_spec_retries(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    data_dir = tmp_path / "data"
    calls = 0
    def runner(prompt: str, spec_path: Path, entry: Mapping[str, Any], model: str,
               d_dir: Path) -> tuple[int, str, str]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return 0, "", ""
        spec_path.parent.mkdir(parents=True, exist_ok=True)
        spec_path.write_text(json.dumps(_sample_spec(
            course_id="sample_agent_course", discipline="工程", name="样例课程",
            origin="added", ceiling_mode="ebbinghaus", initial_rating=0,
        ), ensure_ascii=False), encoding="utf-8")
        return 0, "", ""
    out: list[str] = []
    code = onboarding.run_onboarding([
        "--non-interactive", "--skip-skills", "--skip-mcp", "--data-dir", str(data_dir),
        "--specs-dir", str(tmp_path / "specs"), "--course", "样例课程",
        "--skip-course", "线性代数,CS336,Learn Claude Code,CMU 11-768",
    ], home_dir=home, output_fn=out.append, agent_runner=runner)
    assert code == 0, "\n".join(out)
    assert calls == 2


def test_invalid_agent_timeout_fails_before_integration_writes(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    code = onboarding.run_onboarding([
        "--non-interactive", "--dry-run", "--skip-skills", "--skip-mcp",
        "--agent-cmd", "true", "--agent-timeout", "abc",
    ], home_dir=home, output_fn=lambda _: None)
    assert code == 1
    assert not (home / ".agents").exists()


def test_interactive_rerun_reuses_existing_profile_without_prompting_again(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    data_dir = tmp_path / "data"
    assert onboarding.run_onboarding([
        "--non-interactive", "--use-builtin", "--skip-skills", "--skip-mcp",
        "--data-dir", str(data_dir), "--education", "博士", "--major", "数学",
        "--skip-course", "线性代数,CS336,Learn Claude Code,CMU 11-768",
    ], home_dir=home, output_fn=lambda _: None) == 0
    prompts: list[str] = []
    def answer(prompt: str) -> str:
        prompts.append(prompt)
        return "n"
    code = onboarding.run_onboarding([
        "--use-builtin", "--skip-skills", "--skip-mcp", "--data-dir", str(data_dir),
    ], home_dir=home, input_fn=answer, output_fn=lambda _: None)
    assert code == 0
    assert not any("学历/阶段" in prompt or "专业/方向" in prompt for prompt in prompts)
    assert KnowTreeStore(data_dir).load_config().user.education == "博士"


def test_agent_timeout_and_quoted_course_name(tmp_path: Path) -> None:
    import pytest

    for invalid in ("abc", "0", "-5s"):
        with pytest.raises(ValueError):
            curriculum_agent._parse_timeout_seconds(invalid)

    child = tmp_path / "agent.py"
    child.write_text("import sys; print(sys.argv[1])\n", encoding="utf-8")
    runner = curriculum_agent.make_custom_cmd_runner(
        f"{sys.executable} {child} {{course_name}}", cwd=tmp_path,
        print_timeout="5s", output_fn=lambda _: None,
    )
    rc, stdout, _ = runner(
        "prompt", tmp_path / "spec.json", {"course_id": "learn_claude_code", "name": "Learn Claude Code"},
        "model", tmp_path,
    )
    assert rc == 0
    assert stdout.strip() == "Learn Claude Code"


def test_init_skills_stream_json_realtime_progress_rendering(tmp_path: Path) -> None:
    """Verify real-time NDJSON stream parsing and progress output during subprocess execution."""
    import sys

    mod = onboarding
    fake_stream_script = tmp_path / "fake_agy.py"
    fake_stream_script.write_text(
        "\n".join(
            [
                "import json, sys",
                "events = [",
                '    {"event":"init","conversation_id":"abcdef1234567890","init":{"model":"gemini-4-neon-high"}},',
                '    {"event":"step_update","step_update":{"step_index":1,"state":"ACTIVE","step_type":"tool","tool_name":"read_file","tool_info":{"parameters":{"Path":"/repo/skill/knowtree-curriculum/SKILL.md"}}}},',
                '    {"event":"step_update","step_update":{"step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"search_web","tool_info":{"parameters":{"query":"MIT 18.06 Linear Algebra syllabus"}}}},',
                '    {"event":"step_update","step_update":{"step_index":3,"state":"DONE","step_type":"agent_response","duration_seconds":4.2,"usage":{"thinking_tokens":320}}},',
                '    {"event":"step_update","step_update":{"step_index":4,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"parameters":{"Path":"/tmp/math_linear_algebra_spec.json"}}}},',
                '    {"event":"step_update","step_update":{"step_index":4,"state":"DONE","step_type":"tool","tool_name":"write_file","duration_seconds":0.3}},',
                '    {"event":"result","result":{"status":"SUCCESS","response":"FINAL_OK","duration_seconds":8.5,"usage":{"input_tokens":5000,"output_tokens":800,"thinking_tokens":320}}},',
                "]",
                "for ev in events:",
                "    print(json.dumps(ev, ensure_ascii=False), flush=True)",
            ]
        ),
        encoding="utf-8",
    )

    progress_lines: list[str] = []
    rc, stdout, stderr = curriculum_agent._run_subprocess_streaming(
        [sys.executable, str(fake_stream_script)],
        cwd=tmp_path,
        timeout_sec=10.0,
        course_name="线性代数",
        parse_stream_json=True,
        output_fn=progress_lines.append,
    )
    assert rc == 0
    assert stdout == "FINAL_OK"
    assert stderr == ""
    joined = "\n".join(progress_lines)
    assert "Agent 进度：init" in joined
    assert "Agent 工具：read_file" in joined
    assert "Agent 工具：search_web" in joined
    assert joined.count("Agent 工具：write_file") == 1
    assert "Agent 进度：step_update" not in joined
    assert "Agent 已完成一轮输出" in joined


def test_stream_json_suppresses_noisy_step_updates_and_duplicate_summaries(tmp_path: Path) -> None:
    noisy_script = tmp_path / "noisy_stream.py"
    noisy_script.write_text(
        "\n".join(
            [
                "import json",
                "events = [{'event': 'step_update'} for _ in range(25)]",
                "events.extend([{'type': 'delta'}, {'type': 'thinking'}, {'type': 'thinking'}])",
                "events.append({'type': 'result', 'response': 'CLEAN_OK'})",
                "for ev in events:",
                "    print(json.dumps(ev), flush=True)",
            ]
        ),
        encoding="utf-8",
    )
    progress: list[str] = []
    rc, stdout, _ = curriculum_agent._run_subprocess_streaming(
        [sys.executable, str(noisy_script)],
        cwd=tmp_path,
        timeout_sec=10.0,
        task_name="前沿简报",
        parse_stream_json=True,
        output_fn=progress.append,
    )
    assert rc == 0 and stdout == "CLEAN_OK"
    assert not any("step_update" in line or "delta" in line for line in progress)
    assert sum("Agent 进度：thinking" in line for line in progress) == 1
    assert sum("Agent 已完成一轮输出" in line for line in progress) == 1


def _load_remove_skills_script() -> ModuleType:
    import sys

    path = Path(__file__).resolve().parent.parent / "scripts" / "remove_skills.py"
    spec = importlib.util.spec_from_file_location("remove_skills", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_remove_skills_script_safety_dry_run_and_full_uninstall(tmp_path: Path) -> None:
    init_mod = onboarding
    rm_mod = _load_remove_skills_script()

    fake_home = tmp_path / "home"
    fake_home.mkdir()

    # Mount skills into all 3 preset dirs (agents=symlink, antigravity=symlink, claude=copy) + init data
    assert (
        init_mod.run_onboarding(
            ["--non-interactive", "--use-builtin", "--target", "agents,antigravity"],
            home_dir=fake_home,
            output_fn=lambda _: None,
            which_fn=lambda _: "/usr/local/bin/knowtree",
        )
        == 0
    )
    assert (
        init_mod.run_onboarding(
            ["--skip-data", "--target", "claude", "--copy"],
            home_dir=fake_home,
            output_fn=lambda _: None,
        )
        == 0
    )

    # Plant an unrelated third-party skill in ~/.agents/skills and a foreign symlink in custom dir
    third_party = fake_home / ".agents" / "skills" / "other-vendor-skill"
    third_party.mkdir(parents=True)
    (third_party / "SKILL.md").write_text("---\nname: other-vendor-skill\n---\n", encoding="utf-8")

    custom_dir = tmp_path / "custom_skills"
    custom_dir.mkdir()
    foreign_target = tmp_path / "foreign_repo"
    foreign_target.mkdir()
    (custom_dir / "knowtree-learning").symlink_to(foreign_target, target_is_directory=True)

    # 1. --dry-run lists all 6 installed KnowTree skills across 3 preset dirs without removing
    out: list[str] = []
    code = rm_mod.main(["--dry-run"], home_dir=fake_home, output_fn=out.append)
    assert code == 0
    assert "发现以下 6 项可移除的 KnowTree Skill" in "\n".join(out)
    assert (fake_home / ".agents" / "skills" / "knowtree-learning").is_symlink()

    # 2. Interactive cancel ('n') keeps everything intact
    out.clear()
    code = rm_mod.main([], home_dir=fake_home, input_fn=lambda _: "n", output_fn=out.append)
    assert code == 0
    assert "已取消" in "\n".join(out)
    assert (fake_home / ".claude" / "skills" / "knowtree-curriculum").is_dir()

    # 3. Selective removal (--skill knowtree-curriculum --target agents --yes)
    out.clear()
    code = rm_mod.main(
        ["--skill", "knowtree-curriculum", "--target", "agents", "--yes"],
        home_dir=fake_home,
        output_fn=out.append,
    )
    assert code == 0
    assert not (fake_home / ".agents" / "skills" / "knowtree-curriculum").exists()
    assert (fake_home / ".agents" / "skills" / "knowtree-learning").is_symlink()

    # 4. Full removal (--yes) removes all remaining 5 KnowTree skills (symlinks + copies),
    #    while preserving third-party skills AND ~/.knowtree learning data!
    out.clear()
    code = rm_mod.main(["--yes"], home_dir=fake_home, output_fn=out.append)
    assert code == 0
    assert "共移除 5 项" in "\n".join(out)
    assert not (fake_home / ".agents" / "skills" / "knowtree-learning").exists()
    assert not (fake_home / ".gemini" / "config" / "skills" / "knowtree-learning").exists()
    assert not (fake_home / ".claude" / "skills" / "knowtree-curriculum").exists()
    assert third_party.is_dir()
    assert (fake_home / ".knowtree" / "config.json").is_file()

    # 5. Foreign symlink in custom_dir is skipped without --force (returns 1), removed with --force
    out.clear()
    code = rm_mod.main(["--dir", str(custom_dir), "--yes"], home_dir=fake_home, output_fn=out.append)
    assert code == 1
    assert (custom_dir / "knowtree-learning").is_symlink()

    out.clear()
    code = rm_mod.main(
        ["--dir", str(custom_dir), "--force", "--yes"],
        home_dir=fake_home,
        output_fn=out.append,
    )
    assert code == 0
    assert not (custom_dir / "knowtree-learning").exists()
    assert foreign_target.is_dir()  # Never deletes the foreign symlink's target!


def _load_open_dashboard_script() -> ModuleType:
    path = Path(__file__).resolve().parent.parent / "scripts" / "open_dashboard.py"
    spec = importlib.util.spec_from_file_location("open_dashboard", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_open_dashboard_script_starts_reuses_statuses_and_stops_http_service(tmp_path: Path, monkeypatch: Any) -> None:
    init_mod = onboarding
    dashboard_mod = _load_open_dashboard_script()
    home = tmp_path / "home"
    home.mkdir()
    data_dir = tmp_path / "kt_data"
    out: list[str] = []
    opened: list[str] = []
    spawned: list[list[str]] = []
    health_state = {"ok": True, "pid": 456, "port": 9001, "data_dir": str(data_dir.resolve())}
    def fake_health(port: int):
        return dict(health_state) if port == 9001 else None
    def fake_popen(command, **kwargs):
        spawned.append(command)
        (data_dir / ".dashboard_server.json").write_text(json.dumps({
            "pid": 456, "port": 9001, "data_dir": str(data_dir.resolve()),
        }))
        return object()
    assert dashboard_mod.main(["--data-dir", str(data_dir), "--no-open"], output_fn=out.append,
                              popen_fn=fake_popen, health_fn=fake_health) == 1
    assert "尚未初始化" in out[-1] and not spawned
    assert init_mod.run_onboarding(["--non-interactive", "--use-builtin", "--skip-skills",
        "--data-dir", str(data_dir), "--date", "2026-12-12"], home_dir=home,
        output_fn=lambda _: None) == 0
    assert dashboard_mod.main(["--data-dir", str(data_dir), "--port", "9001", "--no-open"],
        output_fn=out.append, open_fn=lambda url: opened.append(url) or True,
        popen_fn=fake_popen, health_fn=fake_health) == 0
    assert spawned and spawned[0][1:4] == ["-m", "knowtree.dashboard.server", "--data-dir"]
    assert opened == [] and "http://127.0.0.1:9001/" in out[-1]
    assert dashboard_mod.main(["--data-dir", str(data_dir)], output_fn=out.append,
        open_fn=lambda url: opened.append(url) or True,
        popen_fn=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should reuse")),
        health_fn=fake_health) == 0
    assert opened == ["http://127.0.0.1:9001/"]
    assert dashboard_mod.main(["--data-dir", str(data_dir), "--status"], output_fn=out.append,
                              health_fn=fake_health) == 0
    assert "运行中" in out[-1]
    monkeypatch.setattr(dashboard_mod.os, "kill", lambda pid, sig: None)
    assert (data_dir / ".dashboard_server.json").is_file()
    assert json.loads((data_dir / ".dashboard_server.json").read_text())["port"] == 9001
    responses = iter([dict(health_state), None])
    assert dashboard_mod.main(["--data-dir", str(data_dir), "--stop"], output_fn=out.append,
                              health_fn=lambda port: next(responses, None), sleep_fn=lambda _: None) == 0
    assert not (data_dir / ".dashboard_server.json").exists()
    assert "file://" not in "\n".join(out)


def test_sticky_and_mcp_config_install_remove_are_idempotent_and_preserve_user_data(tmp_path: Path) -> None:
    home = tmp_path / "home"
    codex = home / ".codex" / "AGENTS.md"
    codex.parent.mkdir(parents=True)
    codex.write_text("# My rules\nKeep this.\n", encoding="utf-8")
    antigravity = integrations.get_rule_target_files(home)["antigravity"]
    claude = home / ".claude" / "CLAUDE.md"

    first = integrations.install_sticky_rule([codex, antigravity, claude])
    second = integrations.install_sticky_rule([codex, antigravity, claude])
    assert first[0][1] == "installed"
    assert all(state == "already_installed" for _, state in second)
    assert codex.read_text(encoding="utf-8").count(integrations.STICKY_START) == 1
    assert all(integrations.STICKY_START in p.read_text(encoding="utf-8")
               for p in (codex, antigravity, claude))
    assert "Standing User Authorization" in integrations.STICKY_RULE
    assert "for the current message itself" in integrations.STICKY_RULE
    assert antigravity.read_text(encoding="utf-8") == codex.read_text(encoding="utf-8").split("\n\n", 1)[1]
    assert "always_on" not in antigravity.read_text(encoding="utf-8")
    assert codex.read_text(encoding="utf-8").startswith("# My rules\nKeep this.")

    (home / ".codex" / "config.toml").write_text(
        "model = 'keep'\n\n[mcp_servers.other]\ncommand = 'other'\n", encoding="utf-8"
    )
    (home / ".gemini" / "config").mkdir(parents=True, exist_ok=True)
    (home / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps({"other": {"enabled": True}}), encoding="utf-8"
    )
    integrations.install_mcp_config(home_dir=home, mcp_command="/bin/knowtree-mcp")
    integrations.install_mcp_config(home_dir=home, mcp_command="/bin/knowtree-mcp")
    toml = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert "model = 'keep'" in toml and "[mcp_servers.other]" in toml
    assert toml.count("[mcp_servers.knowtree]") == 1
    mcp_json = json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
    assert mcp_json["other"]["enabled"] is True
    assert mcp_json["mcpServers"]["knowtree"]["command"] == "/bin/knowtree-mcp"

    integrations.remove_sticky_rule([codex, antigravity, claude])
    integrations.remove_mcp_config(home_dir=home)
    assert codex.read_text(encoding="utf-8") == "# My rules\nKeep this.\n"
    assert antigravity.exists() and antigravity.read_text(encoding="utf-8") == ""
    assert claude.exists() and claude.read_text(encoding="utf-8") == ""
    assert "model = 'keep'" in (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8")) == {"other": {"enabled": True}}


def test_mcp_config_accepts_empty_antigravity_placeholder(tmp_path: Path) -> None:
    home = tmp_path / "home"
    gemini = home / ".gemini" / "config" / "mcp_config.json"
    gemini.parent.mkdir(parents=True)
    gemini.write_text("", encoding="utf-8")
    integrations.install_mcp_config(home_dir=home, mcp_command="knowtree-mcp")
    config = json.loads(gemini.read_text(encoding="utf-8"))
    assert config["mcpServers"]["knowtree"]["command"] == "knowtree-mcp"


def test_integration_cleanup_handles_toml_eof_subtables_and_duplicate_rules(tmp_path: Path) -> None:
    home = tmp_path / "home"
    config = home / ".codex" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text(
        "[mcp_servers.knowtree]\ncommand='one'\n"
        "[mcp_servers.knowtree.env]\nA='b'\n"
        "[mcp_servers.keep]\ncommand='keep'\n",
        encoding="utf-8",
    )
    rule = integrations.get_rule_target_files(home)["codex"]
    duplicate = integrations.STICKY_RULE + "\n\n" + integrations.STICKY_RULE
    rule.parent.mkdir(parents=True, exist_ok=True)
    rule.write_text(duplicate, encoding="utf-8")
    integrations.install_sticky_rule([rule])
    assert rule.read_text(encoding="utf-8").count(integrations.STICKY_START) == 1

    integrations.remove_mcp_config(home_dir=home, clients=("codex",))
    content = config.read_text(encoding="utf-8")
    assert "knowtree" not in content and "[mcp_servers.keep]" in content
    assert tomllib.loads(content)["mcp_servers"]["keep"]["command"] == "keep"

    config.write_text("[mcp_servers.knowtree]\ncommand='alone'", encoding="utf-8")
    integrations.remove_mcp_config(home_dir=home, clients=("codex",))
    assert config.exists() and config.read_text(encoding="utf-8") == ""

def test_integration_status_uses_injected_mcp_lookup(tmp_path: Path, monkeypatch: Any) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(integrations, "REPO_ROOT", tmp_path / "repo")
    status = integrations.inspect_integration_status(
        home, skills_root=tmp_path / "skills", which_fn=lambda name: "/custom/knowtree-mcp",
    )
    assert status["mcp_binary"] == "/custom/knowtree-mcp"


def test_mcp_config_paths_and_formats_follow_client_registry(tmp_path: Path, monkeypatch: Any) -> None:
    from dataclasses import replace

    home = tmp_path / "home"
    original = integrations.CLIENT_SPECS["codex"]
    custom = replace(original, skills_rel_dir=Path("custom/skills"),
                     mcp_rel_file=Path("custom/mcp.json"), mcp_format="json")
    monkeypatch.setitem(integrations.CLIENT_SPECS, "codex", custom)
    assert integrations.get_preset_targets(home)["codex"] == home / "custom/skills"
    installed = integrations.install_mcp_config(
        home_dir=home, clients=("codex",), mcp_command="custom-mcp",
    )
    assert installed[0][0] == home / "custom/mcp.json"
    assert json.loads(installed[0][0].read_text(encoding="utf-8"))["mcpServers"]["knowtree"]["command"] == "custom-mcp"
    status = integrations.inspect_integration_status(home, skills_root=tmp_path / "skills")
    assert status["clients"]["codex"]["mcp_file"] == home / "custom/mcp.json"
    integrations.remove_mcp_config(home_dir=home, clients=("codex",))


def test_remove_mcp_config_rejects_non_object_json_root(tmp_path: Path) -> None:
    home = tmp_path / "home"
    path = home / ".gemini/config/mcp_config.json"
    path.parent.mkdir(parents=True)
    path.write_text("[]", encoding="utf-8")
    import pytest
    with pytest.raises(ValueError, match="JSON object"):
        integrations.remove_mcp_config(home_dir=home, clients=("antigravity",))


def test_mcp_binary_precedence_and_install_can_target_one_client(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    project_binary = repo / ".venv" / "bin" / "knowtree-mcp"
    project_binary.parent.mkdir(parents=True)
    project_binary.write_text("#!/bin/sh\n", encoding="utf-8")
    project_binary.chmod(0o755)
    monkeypatch.setattr(integrations, "REPO_ROOT", repo)
    global_binary = home / ".local" / "bin" / "knowtree-mcp"
    global_binary.parent.mkdir(parents=True)
    global_binary.write_text("#!/bin/sh\n", encoding="utf-8")
    global_binary.chmod(0o755)
    assert integrations.find_knowtree_mcp_binary(
        home_dir=home, which_fn=lambda _: "/repo/.venv/bin/knowtree-mcp"
    ) == str(project_binary)
    project_binary.unlink()
    assert integrations.find_knowtree_mcp_binary(
        home_dir=home, which_fn=lambda _: "/repo/.venv/bin/knowtree-mcp"
    ) == str(global_binary)

    paths = integrations.install_mcp_config(
        home_dir=home, mcp_command=str(global_binary), clients=("codex",)
    )
    assert len(paths) == 1 and paths[0][0].name == "config.toml"
    assert (home / ".codex" / "config.toml").is_file()
    assert not (home / ".gemini" / "config" / "mcp_config.json").exists()


def test_remove_skills_also_removes_registered_companion_integrations(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parent.parent / "scripts" / "remove_skills.py"
    spec = importlib.util.spec_from_file_location("remove_skills_under_test", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    home = tmp_path / "home"
    codex_rule, antigravity_rule, claude_rule = (
        integrations.get_rule_target_files(home)[name]
        for name in ("codex", "antigravity", "claude")
    )
    integrations.install_sticky_rule([codex_rule, antigravity_rule, claude_rule])
    integrations.install_mcp_config(home_dir=home)
    output: list[str] = []
    result = module.main(["--yes"], home_dir=home, output_fn=output.append)
    assert result == 0
    assert all(path.is_file() and integrations.STICKY_START not in path.read_text(encoding="utf-8")
               for path in (codex_rule, antigravity_rule, claude_rule))
    assert (home / ".codex" / "config.toml").is_file()
    assert (home / ".gemini" / "config" / "mcp_config.json").is_file()


def test_onboarding_filters_mcp_targets_and_requires_opt_in_without_skills(tmp_path: Path) -> None:
    home = tmp_path / "home"
    output: list[str] = []
    assert onboarding.run_onboarding(
        ["--skip-data", "--target", "all"], home_dir=home,
        output_fn=output.append, which_fn=lambda name: "/usr/local/bin/knowtree-mcp" if name == "knowtree-mcp" else None,
    ) == 0
    config = json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
    assert config["mcpServers"]["knowtree"]["command"] == integrations.find_knowtree_mcp_binary(home_dir=home)
    codex_config = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert f'command = "{integrations.find_knowtree_mcp_binary(home_dir=home)}"' in codex_config

    other_home = tmp_path / "other_home"
    assert onboarding.run_onboarding(
        ["--skip-data", "--skip-skills"], home_dir=other_home,
        output_fn=lambda _: None,
    ) == 0
    assert not (other_home / ".codex" / "config.toml").exists()
    assert not (other_home / ".gemini" / "config" / "mcp_config.json").exists()

    explicit_home = tmp_path / "explicit_home"
    assert onboarding.run_onboarding(
        ["--skip-data", "--skip-skills", "--install-mcp"], home_dir=explicit_home,
        output_fn=lambda _: None,
    ) == 0
    assert (explicit_home / ".codex" / "config.toml").is_file()
    assert (explicit_home / ".gemini" / "config" / "mcp_config.json").is_file()

    invalid_home = tmp_path / "invalid_home"
    assert onboarding.run_onboarding(
        ["--skip-data", "--target", "invalid"], home_dir=invalid_home,
        output_fn=lambda _: None,
    ) == 1
    assert not (invalid_home / ".codex" / "config.toml").exists()


def test_remove_skills_target_only_removes_matching_mcp_client(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parent.parent / "scripts" / "remove_skills.py"
    spec = importlib.util.spec_from_file_location("remove_skills_target_test", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    home = tmp_path / "home"
    integrations.install_mcp_config(home_dir=home)
    assert module.main(["--target", "agents", "--yes"], home_dir=home,
                       output_fn=lambda _: None) == 0
    assert (home / ".codex" / "config.toml").is_file()
    assert (home / ".gemini" / "config" / "mcp_config.json").exists()
    assert module.main(["--target", "antigravity", "--yes"], home_dir=home,
                       output_fn=lambda _: None) == 0
    assert (home / ".gemini" / "config" / "mcp_config.json").is_file()


def test_remove_empty_installation_returns_without_confirmation(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parent.parent / "scripts" / "remove_skills.py"
    spec = importlib.util.spec_from_file_location("remove_skills_empty_test", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    output: list[str] = []

    def should_not_prompt(_: str) -> str:
        raise AssertionError("empty uninstall must not ask for confirmation")

    result = module.main(["--target", "all"], home_dir=tmp_path / "empty_home",
                         input_fn=should_not_prompt, output_fn=output.append)
    assert result == 0
    assert "未发现可卸载内容" in "\n".join(output)


def test_clean_local_data_interactions_mode_and_interactive_choice(tmp_path: Path) -> None:
    from knowtree.core.models import Signal, UserProfile
    from knowtree.core.templates import build_custom_course

    mod = _load_clean_script()
    fake_home_data = tmp_path / "home_knowtree"
    fake_workspace = tmp_path / "workspace"
    ws_specs = fake_workspace / "data" / "specs"
    ws_specs.mkdir(parents=True)

    spec_data = _sample_spec(
        course_id="cs_sample",
        discipline="工程",
        name="示例课程",
        origin="added",
        ceiling_mode="ebbinghaus",
        initial_rating=0,
    )
    (ws_specs / "cs_sample.json").write_text(
        json.dumps(spec_data, ensure_ascii=False), encoding="utf-8"
    )
    (fake_home_data / "unrelated_note.txt").parent.mkdir(parents=True, exist_ok=True)
    (fake_home_data / "unrelated_note.txt").write_text("keep me", encoding="utf-8")

    store = KnowTreeStore(fake_home_data)
    store.initialize_cold_start(
        user=UserProfile(education="研究生", major="计算机", focus_topics=["示例课程"]),
        courses=[
            build_custom_course(
                course_id="math_keep",
                discipline="数学",
                name="线性代数",
                initial_rating=60,
                modules=[{"id": "m1", "name": "基础", "concepts": ["矩阵"]}],
                origin=CourseOrigin.COLD_START,
                ceiling_mode=CeilingMode.FULL,
            )
        ],
        today="2026-12-10",
    )
    archived_attachment = store.source_dir / "2026-12" / "paper.pdf"
    archived_attachment.parent.mkdir(parents=True, exist_ok=True)
    archived_attachment.write_bytes(b"paper")
    store.import_course_spec(spec_data, today="2026-12-10")
    store.update_node(
        "示例课程/核心基础/核心概念甲",
        Signal.UNFAMILIAR,
        note="第一次接触",
        today="2026-12-11",
    )
    store.update_node(
        "示例课程/核心基础/核心概念甲/子概念一",
        Signal.UNFAMILIAR,
        today="2026-12-11",
    )
    store.update_node(
        "计算机/编程语言与运行时/REPL",
        Signal.UNFAMILIAR,
        today="2026-12-11",
    )
    stale_board = fake_workspace / "dashboard.html"
    stale_board.write_text("<html>stale</html>", encoding="utf-8")

    # 1. --mode interactions --dry-run previews without modifying anything
    out: list[str] = []
    code = mod.main(
        ["--data-dir", str(fake_home_data), "--mode", "interactions", "--dry-run"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    )
    assert code == 0
    preview_text = "\n".join(out)
    assert "归档大纲还原" in preview_text
    assert "计算机" in preview_text
    assert "dry-run" in preview_text
    assert str(store.source_dir) in preview_text
    assert archived_attachment.exists()
    assert store.course_path("other_cs").exists()
    assert stale_board.exists()

    # 2. Interactive choice: pick '1' (interactions) then confirm 'y'
    out.clear()
    answers = iter(["1", "y"])
    code = mod.main(
        ["--data-dir", str(fake_home_data)],
        workspace_root=fake_workspace,
        input_fn=lambda _: next(answers),
        output_fn=out.append,
    )
    assert code == 0
    assert "交互痕迹清理完成" in "\n".join(out)
    assert store.course_path("other_cs").exists()
    assert store.load_course("other_cs").modules == []
    assert not stale_board.exists()
    assert not store.source_dir.exists()
    assert (fake_home_data / "config.json").exists()
    assert (fake_home_data / "unrelated_note.txt").exists()
    assert (ws_specs / "cs_sample.json").exists()
    reloaded = store.load_course("cs_sample")
    assert [c.name for c in reloaded.modules[0].children] == ["核心概念甲", "核心概念乙"]
    assert all(isinstance(c, LeafNode) and c.evidence_count == 0 and not c.misconceptions for c in reloaded.modules[0].children)
    assert len(store.read_changelog()) == 3

    # 3. Running interactions mode again reports already clean without prompting
    out.clear()

    def _must_not_prompt(_: str) -> str:
        raise AssertionError("already clean interactions mode should not prompt")

    code = mod.main(
        ["--data-dir", str(fake_home_data), "--mode", "interactions"],
        workspace_root=fake_workspace,
        input_fn=_must_not_prompt,
        output_fn=out.append,
    )
    assert code == 0
    assert "已处于干净状态" in "\n".join(out)

    # 4. The removed alias is rejected; mode-specific invalid options still fail cleanly.
    out.clear()
    import pytest
    with pytest.raises(SystemExit):
        mod.main(["--data-dir", str(fake_home_data), "--reset-interactions"],
                 workspace_root=fake_workspace, output_fn=out.append)
    assert mod.main(
        ["--data-dir", str(fake_home_data), "--mode", "interactions", "--keep-config"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    ) == 1

    # 5. Interactive choice: pick '2' (all) then confirm 'y' wipes everything
    out.clear()
    answers_all = iter(["2", "y"])
    (fake_workspace / "data" / "chat_file_source" / "2026-12").mkdir(parents=True, exist_ok=True)
    (fake_workspace / "data" / "chat_file_source" / "2026-12" / "asset.bin").write_bytes(b"all")
    code = mod.main(
        ["--data-dir", str(fake_home_data)],
        workspace_root=fake_workspace,
        input_fn=lambda _: next(answers_all),
        output_fn=out.append,
    )
    assert code == 0
    assert not (fake_home_data / "config.json").exists()
    assert not (fake_home_data / "trees").exists()
    assert not ws_specs.exists()
    assert not (fake_workspace / "data" / "chat_file_source").exists()
    assert (fake_home_data / "unrelated_note.txt").exists()


def test_interactions_clean_ignores_empty_chat_source_directory(tmp_path: Path) -> None:
    mod = _load_clean_script()
    workspace = tmp_path / "empty_workspace"
    empty_archive = workspace / "data" / "chat_file_source"
    empty_archive.mkdir(parents=True)
    out: list[str] = []
    code = mod.main(
        ["--workspace-only", "--mode", "interactions", "--dry-run"],
        workspace_root=workspace,
        output_fn=out.append,
    )
    assert code == 0
    joined = "\n".join(out)
    assert "未发现需要清理" in joined
    assert "对话来源归档" not in joined


def test_curriculum_model_env_override_and_unified_client_mapping(monkeypatch: Any) -> None:
    monkeypatch.delenv("KNOWTREE_MODEL", raising=False)
    assert curriculum_agent.resolve_default_model() == curriculum_agent.DEFAULT_MODEL
    monkeypatch.setenv("KNOWTREE_MODEL", "custom-model-v2")
    assert curriculum_agent.resolve_default_model() == "custom-model-v2"

    assert integrations.resolve_clients_for_targets(["agents"], None) == ("codex",)
    assert integrations.resolve_clients_for_targets(["all"], None) == (
        "codex",
        "antigravity",
        "claude",
    )
    assert integrations.resolve_clients_for_targets(None, ["/tmp/custom"]) == ()


def _load_named_script(name: str, filename: str) -> ModuleType:
    path = Path(__file__).resolve().parent.parent / "scripts" / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_start_rsshub_port_node_probe_status_daemon_and_stop(tmp_path: Path, monkeypatch: Any) -> None:
    import subprocess
    start_mod = _load_named_script("rsshub_start", "rsshub_start.py")
    rsshub_dir = tmp_path / "RSSHub"
    rsshub_dir.mkdir()
    (rsshub_dir / ".env").write_text("# comment\nPORT=1300 # custom\n", encoding="utf-8")
    assert start_mod.read_rsshub_port(rsshub_dir) == 1300
    assert start_mod.read_rsshub_port(rsshub_dir, 1450) == 1450
    import pytest
    with pytest.raises(ValueError):
        start_mod.read_rsshub_port(rsshub_dir, 70000)

    # Node probe skips Node 24 and accepts Node 26
    old_node = tmp_path / "node24"
    new_node = tmp_path / "node26"
    old_node.write_text("", encoding="utf-8")
    new_node.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        start_mod.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout="v24.22.1\n" if cmd[0] == str(old_node) else "v26.15.0\n", stderr=""
        ),
    )
    with pytest.raises(RuntimeError):
        start_mod.find_node26_bin(str(old_node))
    assert start_mod.find_node26_bin(str(new_node)) == new_node

    # Already healthy short-circuits idempotently
    out: list[str] = []
    monkeypatch.setattr(start_mod, "is_rsshub_healthy", lambda port, **kw: True)
    assert start_mod.main(["--rsshub-dir", str(rsshub_dir), "--status"], output_fn=out.append) == 0
    assert "1300" in out[-1]
    out.clear()
    assert start_mod.ensure_rsshub_running(rsshub_dir, output_fn=out.append) == 0
    assert "运行中" in out[-1]

    # Missing tsx returns failure
    monkeypatch.setattr(start_mod, "is_rsshub_healthy", lambda port, **kw: False)
    out.clear()
    assert start_mod.main(["--rsshub-dir", str(rsshub_dir), "--status"], output_fn=out.append) == 1
    assert start_mod.ensure_rsshub_running(rsshub_dir, output_fn=out.append) == 1
    assert "pnpm install" in out[-1]

    # Daemon mode launches subprocess with Node 26 PATH, writes PID, and stops cleanly
    tsx = rsshub_dir / "node_modules" / ".bin" / "tsx"
    tsx.parent.mkdir(parents=True)
    tsx.write_text("#!/bin/sh\n", encoding="utf-8")
    (rsshub_dir / "lib").mkdir()
    (rsshub_dir / "lib" / "index.ts").write_text("", encoding="utf-8")

    health_checks = iter([False, False, True])
    monkeypatch.setattr(start_mod, "is_rsshub_healthy", lambda port, **kw: next(health_checks, True))
    monkeypatch.setattr(start_mod, "find_node26_bin", lambda *_a: new_node)
    monkeypatch.setattr(start_mod.time, "sleep", lambda _s: None)

    class _FakeProc:
        pid = 43210
        returncode = None
        def poll(self):
            return None

    captured_env: dict[str, str] = {}
    def _fake_popen(cmd, **kwargs):
        captured_env.update(kwargs["env"])
        return _FakeProc()

    monkeypatch.setattr(start_mod.subprocess, "Popen", _fake_popen)
    out.clear()
    assert start_mod.main(["--rsshub-dir", str(rsshub_dir), "--daemon"], output_fn=out.append) == 0
    assert captured_env["PATH"].startswith(str(new_node.parent))
    assert captured_env["NODE_ENV"] == "dev"
    assert (rsshub_dir / ".rsshub.pid").read_text(encoding="utf-8").strip() == "43210"

    killed: list[tuple[int, int]] = []
    alive = [True, False]
    def _fake_kill(pid: int, sig: int) -> None:
        if sig == 0:
            if alive and alive.pop(0):
                return
            raise ProcessLookupError
        killed.append((pid, sig))

    monkeypatch.setattr(start_mod.os, "kill", _fake_kill)
    out.clear()
    assert start_mod.main(["--rsshub-dir", str(rsshub_dir), "--stop"], output_fn=out.append) == 0
    assert killed and killed[0][0] == 43210
    assert not (rsshub_dir / ".rsshub.pid").exists()


def test_configure_briefing_cli_and_interactive_flows(tmp_path: Path) -> None:
    cfg_mod = _load_named_script("configure_briefing", "configure_briefing.py")
    from knowtree.briefing.feeds import load_feeds

    data_dir = tmp_path / "data"
    rsshub_dir = tmp_path / "RSSHub"
    rsshub_dir.mkdir()
    (rsshub_dir / ".env").write_text("# TWITTER_AUTH_TOKEN=\n", encoding="utf-8")
    assert not cfg_mod.has_twitter_auth_token(rsshub_dir)

    from knowtree.briefing.sources import build_feed_from_spec, normalize_x_handle
    url = build_feed_from_spec("arxiv", {
        "name": "Harness research", "keywords": ["context compression", "KV cache"],
        "must_match": ["agent", "LLM"], "categories": ["cs.AI", "cs.CL"], "limit": 15,
    }).url
    assert "all:(%22context+compression%22+OR+%22KV+cache%22)+AND+all:(agent+OR+LLM)" in url
    assert "(cat:cs.AI+OR+cat:cs.CL)" in url and "max_results=15" in url
    assert " " not in url
    assert normalize_x_handle("https://x.com/karpathy/status/123") == "karpathy"
    assert normalize_x_handle("@OpenAI") == "OpenAI"
    import pytest
    with pytest.raises(ValueError):
        normalize_x_handle("bad handle!")

    out: list[str] = []
    # CLI mode: add arXiv + X + disable + enable + remove + list
    assert cfg_mod.main([
        "--data-dir", str(data_dir), "--rsshub-dir", str(rsshub_dir),
        "--add-arxiv-name", "arXiv · Speculative Decoding",
        "--arxiv-keywords", "speculative decoding, drafting",
        "--arxiv-and", "LLM", "--arxiv-cats", "cs.CL", "--limit", "8",
        "--add-x", "@karpathy,https://x.com/OpenAI",
        "--disable", "x-elonmusk", "--list",
    ], output_fn=out.append) == 0
    assert "TWITTER_AUTH_TOKEN" in "\n".join(out)
    feeds = {f.id: f for f in load_feeds(data_dir / "briefings")}
    assert "arxiv_speculative_decoding" in feeds
    assert feeds["x-karpathy"].url == "http://localhost:1200/twitter/user/karpathy"
    assert feeds["x-openai"].url == "http://localhost:1200/twitter/user/OpenAI"
    assert feeds["x-elonmusk"].enabled is False
    assert cfg_mod.main([
        "--data-dir", str(data_dir), "--rsshub-dir", str(rsshub_dir),
        "--enable", "x-elonmusk", "--remove", "x-openai",
    ], output_fn=out.append) == 0
    feeds_after = {f.id: f for f in load_feeds(data_dir / "briefings")}
    assert feeds_after["x-elonmusk"].enabled is True
    assert "x-openai" not in feeds_after

    # Interactive mode: add one X feed, toggle first feed, reset, exit
    (rsshub_dir / ".env").write_text("TWITTER_AUTH_TOKEN=secret\n", encoding="utf-8")
    assert cfg_mod.has_twitter_auth_token(rsshub_dir)
    answers = iter(["2", "@ylecun", "5", "5", "0"])
    out.clear()
    assert cfg_mod.main(
        ["--data-dir", str(data_dir), "--rsshub-dir", str(rsshub_dir)],
        input_fn=lambda _: next(answers),
        output_fn=out.append,
    ) == 0
    reset_feeds = load_feeds(data_dir / "briefings")
    from knowtree.briefing.feeds import DEFAULT_FEEDS
    assert [f.id for f in reset_feeds] == [feed.id for feed in DEFAULT_FEEDS]


def test_run_briefing_autostart_dry_run_and_failure_exit_codes(tmp_path: Path) -> None:
    run_mod = _load_named_script("run_briefing", "run_briefing.py")
    from knowtree.briefing.feeds import init_feeds, load_seen

    data_dir = tmp_path / "data"
    out_html = tmp_path / "dashboard.html"
    rss_xml = b'<rss version="2.0"><channel><item><title>Agent Memory</title><guid>g1</guid><link>https://example.org/p1</link><description>Summary</description></item></channel></rss>'

    started_ports: list[int] = []
    opened_paths: list[Path] = []
    out: list[str] = []

    def _fake_ensure(_rsshub_dir: Path, *, port: int | None = None, **_kw: Any) -> int:
        assert port is not None
        started_ports.append(port)
        return 0

    # 1. Dry-run saves nothing and exports nothing, still auto-starts local RSSHub
    code = run_mod.main(
        ["--data-dir", str(data_dir), "--raw", "--dry-run", "--output", str(out_html), "--date", "2026-12-17", "--json"],
        output_fn=out.append,
        fetch_fn=lambda url, **kw: rss_xml,
        ensure_rsshub_fn=_fake_ensure,
        open_fn=lambda p: opened_paths.append(p) or True,
    )
    assert code == 0
    assert started_ports == [1200]
    dry_payload = json.loads(out[0])
    assert dry_payload["ok"] is True and dry_payload["dry_run"] is True and len(dry_payload["items"]) == 1
    assert not (data_dir / "briefings" / "2026-12-17.json").exists()
    assert not out_html.exists()

    # 2. Normal run with partial failure (X fails, arXiv succeeds) -> exit 0, saves, exports & opens
    def _partial_fetch(url: str, **kw: Any) -> bytes:
        if "twitter" in url:
            raise ValueError("X 路由未登录被拒或受限")
        return rss_xml

    out.clear()
    started_ports.clear()
    code = run_mod.main(
        ["--data-dir", str(data_dir), "--raw", "--output", str(out_html), "--open", "--no-auto-start", "--date", "2026-12-17", "--json"],
        output_fn=out.append,
        fetch_fn=_partial_fetch,
        ensure_rsshub_fn=_fake_ensure,
        open_fn=lambda p: opened_paths.append(p) or True,
    )
    assert code == 0
    assert started_ports == []
    payload = json.loads(out[0])
    assert payload["ok"] is True and payload["opened"] is True
    assert out_html.is_file() and opened_paths == [out_html.resolve()]
    assert len(load_seen(data_dir / "briefings")["items"]) == 1

    # 3. All feeds failing -> exit code 1 and ok=False
    init_feeds(data_dir / "briefings")
    out.clear()
    code = run_mod.main(
        ["--data-dir", str(data_dir), "--raw", "--no-export", "--no-auto-start", "--date", "2026-12-18", "--json"],
        output_fn=out.append,
        fetch_fn=lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("network down")),
        ensure_rsshub_fn=_fake_ensure,
    )
    assert code == 1
    assert json.loads(out[0])["ok"] is False

    import pytest
    with pytest.raises(SystemExit):
        run_mod.main(["--data-dir", str(data_dir), "--curate"])


def test_run_briefing_default_open_uses_interactive_http_dashboard(tmp_path: Path) -> None:
    from knowtree.briefing.feeds import DEFAULT_FEEDS
    from knowtree.core.models import UserProfile
    from knowtree.core.templates import build_custom_course
    run_mod = _load_named_script("run_briefing_http_open", "run_briefing.py")
    data_dir = tmp_path / "data"
    store = KnowTreeStore(data_dir)
    course = build_custom_course(discipline="工程", name="Open test", initial_rating=0,
                                 modules=[{"id":"m", "name":"Runtime", "concepts":["Loop"]}])
    store.initialize_cold_start(UserProfile("研究生", "计算机"), [course], today="2026-12-17")
    from knowtree.briefing.feeds import save_feeds_config
    save_feeds_config(store.briefings_dir, DEFAULT_FEEDS[:1])
    opened: list[str] = []
    ensured: list[tuple[Path, str | None]] = []
    out: list[str] = []
    xml = b'<rss><channel><item><guid>x</guid><title>Open path</title></item></channel></rss>'

    def ensure(service_store, *, date, rsshub_dir):
        assert service_store.data_dir == data_dir
        ensured.append((rsshub_dir, date))
        return 9012

    code = run_mod.main(
        ["--data-dir", str(data_dir), "--raw", "--no-export", "--open", "--no-auto-start",
         "--date", "2026-12-17", "--json"],
        output_fn=out.append, fetch_fn=lambda *args, **kwargs: xml,
        ensure_server_fn=ensure, open_url_fn=lambda url: opened.append(url) or True,
    )
    assert code == 0 and json.loads(out[-1])["opened"] is True
    assert ensured and ensured[0][1] == "2026-12-17"
    assert opened == ["http://127.0.0.1:9012/"]

def test_configure_github_routes_and_validation(tmp_path: Path) -> None:
    import pytest
    from knowtree.briefing.feeds import load_feeds

    cfg = _load_named_script("configure_briefing_github", "configure_briefing.py")
    from knowtree.briefing.sources import normalize_github_repo
    for raw in ("OpenHands/software-agent-sdk", "https://github.com/OpenHands/software-agent-sdk.git",
                "https://github.com/OpenHands/software-agent-sdk/"):
        assert normalize_github_repo(raw) == ("OpenHands", "software-agent-sdk")
    for raw in ("OpenHands", "OpenHands/sdk/issues", "a/..", "-a/repo", "a--b/repo", "a/b c",
                "https://evil.org/OpenHands/sdk", "https://github.com.evil.org/a/b",
                "https://github.com/a/b?x=1", "http://github.com/a/b", "https://user@github.com/a/b"):
        with pytest.raises(ValueError):
            normalize_github_repo(raw)
    from knowtree.briefing.sources import build_feed_from_spec
    release = build_feed_from_spec("github", {"repo":"OpenHands/software-agent-sdk"})
    assert release.id == "github-openhands-software-agent-sdk-releases"
    assert release.url == "https://github.com/OpenHands/software-agent-sdk/releases.atom"
    assert build_feed_from_spec("github", {"repo":"OpenHands/benchmarks", "kind":"issues"}).url.endswith("/github/issue/OpenHands/benchmarks/open")
    assert build_feed_from_spec("github", {"repo":"OpenHands/software-agent-sdk", "kind":"pulls"}).url.endswith("/github/pull/OpenHands/software-agent-sdk/closed")
    assert build_feed_from_spec("github", {"repo":"OpenHands/benchmarks", "kind":"issues", "state":"closed", "labels":["bug", "help wanted"],
                                 "limit":2}, rsshub_base_url="http://127.0.0.1:1201").url == "http://127.0.0.1:1201/github/issue/OpenHands/benchmarks/closed/bug,help%20wanted"
    for kwargs in ({"kind": "commits"}, {"state": "bad"}, {"limit": True}, {"limit": 0},
                   {"kind": "issues", "labels": [""]}):
        with pytest.raises((ValueError, TypeError)):
            build_feed_from_spec("github", {"repo":"OpenHands/sdk", **kwargs})
    with pytest.raises(ValueError):
        build_feed_from_spec("github", {"repo":"OpenHands/sdk", "kind":"issues"}, rsshub_base_url="file:///tmp")
    data = tmp_path / "data"
    output = []
    assert cfg.main(["--data-dir", str(data), "--add-github", "OpenHands/OpenHands:releases",
                     "--add-github", "OpenHands/benchmarks:issues", "--github-state", "closed",
                     "--github-labels", "bug,help wanted", "--list"],
                    output_fn=output.append) == 0
    feeds = {f.id: f for f in load_feeds(data / "briefings")}
    assert feeds["github-openhands-benchmarks-issues"].url.endswith("/open")
    assert feeds["github-openhands-benchmarks-issues_2"].url.endswith("/closed/bug,help%20wanted")
    assert cfg.main(["--data-dir", str(data), "--disable", "x-elonmusk"], output_fn=output.append) == 0
    answers = iter(["6", "https://github.com/OpenHands/Other.git:pulls", "", "bug", "0"])
    assert cfg.main(["--data-dir", str(data)], input_fn=lambda _: next(answers), output_fn=output.append) == 0
    assert any(f.id == "github-openhands-other-pulls" for f in load_feeds(data / "briefings"))
    assert cfg.main(["--data-dir", str(data), "--add-github", "not-a-repo"], output_fn=output.append) == 1


def test_run_briefing_curates_rich_context_all_candidates_seen_and_dryrun(tmp_path: Path, monkeypatch) -> None:
    import pytest
    from knowtree import agent_runner as agent
    from knowtree.briefing.feeds import DEFAULT_FEEDS, load_seen, save_feeds_config
    run = _load_named_script("run_briefing_curate", "run_briefing.py")
    data = tmp_path / "data"
    save_feeds_config(data / "briefings", DEFAULT_FEEDS[:1])
    rss = ('<rss><channel><item><guid>one</guid><title>Keep</title><description>' + 'x' * 2000 +
           '</description></item><item><guid>two</guid><title>Noise</title></item></channel></rss>').encode()
    fetched, prompts = [], []
    def fetch(url, **kwargs):
        fetched.append(url)
        return rss
    def fake_agent(prompt, **kwargs):
        prompts.append(prompt)
        assert "x" * 1597 + "..." in prompt
        import hashlib
        return 0, json.dumps({"overview": "Harness 精炼概览。", "items": [{
            "id": hashlib.sha256(b"one").hexdigest()[:16], "title": "中文标题", "summary": "高价值信息",
            "takeaway": "【设计取舍】机制", "tags": ["Harness", "上下文"],
        }]}), ""
    monkeypatch.setattr(agent, "run_agent_prompt", fake_agent)
    monkeypatch.setattr(agent.subprocess, "Popen", lambda *a, **k: pytest.fail("no real agent"))
    base = ["--data-dir", str(data), "--json", "--no-auto-start", "--date", "2026-12-17"]
    output = []
    html = tmp_path / "dashboard.html"
    assert run.main([*base, "--dry-run", "--output", str(html)], fetch_fn=fetch, output_fn=output.append) == 0
    assert json.loads(output[-1])["mode"] == "curated"
    assert not (data / "briefings" / "seen.json").exists() and not html.exists()
    assert run.main([*base, "--output", str(html)], fetch_fn=fetch, output_fn=output.append) == 0
    result = json.loads(output[-1])
    assert result["ok"] and len(result["items"]) == 1 and result["mode"] == "curated"
    assert len(load_seen(data / "briefings")["items"]) == 2
    assert len(fetched) == len(prompts) == 2
    assert html.exists() and '"as_of_date":"2026-12-17"' in html.read_text()
    assert [p.name for p in data.iterdir()] == ["briefings"]

    # Rerun with 0 new unread items preserves existing curated report and prints retention hint in text mode
    text_out: list[str] = []
    assert run.main(["--data-dir", str(data), "--no-auto-start", "--no-export", "--date", "2026-12-17"],
                    fetch_fn=fetch, output_fn=text_out.append) == 0
    assert len(prompts) == 2
    assert any("已保留当日既有简报" in line for line in text_out)
    from knowtree.briefing.feeds import load_recent_briefings
    latest = load_recent_briefings(data / "briefings", limit=1)[0]
    assert len(latest["items"]) == 1 and latest["items"][0]["title"] == "中文标题"
    # Explicit --include-seen re-curates and refreshes
    assert run.main([*base, "--include-seen", "--no-export"], fetch_fn=fetch, output_fn=output.append) == 0
    assert len(prompts) == 3


def test_run_briefing_curation_failure_fallback_no_double_fetch_and_all_failed(tmp_path: Path, monkeypatch) -> None:
    from knowtree import agent_runner as agent
    from knowtree.briefing.feeds import DEFAULT_FEEDS, load_seen, save_feeds_config
    run = _load_named_script("run_briefing_fallback", "run_briefing.py")
    data = tmp_path / "data"
    save_feeds_config(data / "briefings", DEFAULT_FEEDS[:1])
    fetched, agent_calls, output = [], [], []
    def fetch(url, **kwargs):
        fetched.append(url)
        return b'<rss><channel><item><guid>keep</guid><title>Raw retained</title></item></channel></rss>'
    def failing_agent(*args, **kwargs):
        agent_calls.append(True)
        return 1, "", "unavailable"
    monkeypatch.setattr(agent, "run_agent_prompt", failing_agent)
    base = ["--data-dir", str(data), "--json", "--no-auto-start", "--no-export", "--date", "2026-12-17"]
    assert run.main(base, fetch_fn=fetch, output_fn=output.append) == 1
    assert len(agent_calls) == 2 and not json.loads(output[-1])["ok"]
    assert not (data / "briefings" / "seen.json").exists()
    fetched.clear()
    agent_calls.clear()
    assert run.main([*base, "--fallback-raw"], fetch_fn=fetch, output_fn=output.append) == 0
    result = json.loads(output[-1])
    assert result["mode"] == "raw" and result["items"][0]["title"] == "Raw retained"
    assert result["curation_error"] and len(fetched) == 1 and len(agent_calls) == 2
    assert len(load_seen(data / "briefings")["items"]) == 1
    before = {p: p.read_bytes() for p in (data / "briefings").iterdir() if p.is_file()}
    assert run.main([*base, "--fallback-raw", "--dry-run", "--include-seen"], fetch_fn=fetch, output_fn=output.append) == 0
    assert {p: p.read_bytes() for p in before} == before
    agent_calls.clear()
    def failed_fetch(*args, **kwargs):
        raise ValueError("all down")
    assert run.main([*base, "--fallback-raw"], fetch_fn=failed_fetch, output_fn=output.append) == 1
    assert not agent_calls and not json.loads(output[-1])["ok"]


def test_github_token_detection_and_api_only_hints_in_cli_and_menu(tmp_path: Path) -> None:
    from knowtree.briefing.feeds import load_feeds
    cfg = _load_named_script("configure_briefing_github_token", "configure_briefing.py")
    rsshub = tmp_path / "RSSHub"
    assert not cfg.has_github_access_token(rsshub)
    rsshub.mkdir()
    env = rsshub / ".env"
    for text in ("# GITHUB_ACCESS_TOKEN=commented\n", "GITHUB_ACCESS_TOKEN=\n", "GITHUB_ACCESS_TOKEN= # comment\n",
                 "GITHUB_ACCESS_TOKEN='  '\n", 'GITHUB_ACCESS_TOKEN=""\n', "OTHER_GITHUB_ACCESS_TOKEN=wrong\n"):
        env.write_text(text)
        assert not cfg.has_github_access_token(rsshub)
        assert env.read_text() == text
    for text in ("GITHUB_ACCESS_TOKEN=local-test-token\n", " GITHUB_ACCESS_TOKEN = 'local-test-token' # note\n"):
        env.write_text(text)
        assert cfg.has_github_access_token(rsshub)
        assert env.read_text() == text
    data = tmp_path / "data"
    for has_token in (False, True):
        env.write_text("GITHUB_ACCESS_TOKEN=local-test-token\n" if has_token else "# GITHUB_ACCESS_TOKEN=\n")
        before = env.read_bytes()
        for kind in ("releases", "issues", "pulls"):
            out = []
            assert cfg.main(["--data-dir", str(data), "--rsshub-dir", str(rsshub),
                             "--add-github", "openai/codex:" + kind], output_fn=out.append) == 0
            warnings = [line for line in out if "GITHUB_ACCESS_TOKEN" in line]
            assert len(warnings) == (0 if has_token or kind == "releases" else 1)
            out.clear()
            answers = iter(["6", "OpenHands/sdk:" + kind, "", "", "0"])
            assert cfg.main(["--data-dir", str(data), "--rsshub-dir", str(rsshub)],
                            input_fn=lambda _: next(answers), output_fn=out.append) == 0
            assert sum("GITHUB_ACCESS_TOKEN" in line for line in out) == (0 if has_token or kind == "releases" else 1)
        assert env.read_bytes() == before
    out = []
    assert cfg.main(["--data-dir", str(data), "--reset-default"], output_fn=out.append) == 0
    assert len(load_feeds(data / "briefings")) == 10
    assert "十路订阅" in "\n".join(out)
    answers = iter(["5", "0"])
    out.clear()
    assert cfg.main(["--data-dir", str(data)], input_fn=lambda _: next(answers), output_fn=out.append) == 0
    assert "OpenHands / Codex / SWE-bench / MCP / RSI / X" in "\n".join(out)
    assert len(load_feeds(data / "briefings")) == 10


def test_configure_briefing_supports_x_list_urls_and_rejects_invalid_ids(tmp_path: Path) -> None:
    import pytest
    from knowtree.briefing.feeds import load_feeds

    cfg = _load_named_script("configure_briefing_x_list", "configure_briefing.py")
    from knowtree.briefing.sources import extract_x_list_id
    assert extract_x_list_id("https://x.com/i/lists/1585430245762441216") == "1585430245762441216"
    assert extract_x_list_id("https://twitter.com/i/lists/1585430245762441216/") == "1585430245762441216"
    assert extract_x_list_id("x.com/i/lists/1585430245762441216") == "1585430245762441216"
    assert extract_x_list_id("list:1585430245762441216") == "1585430245762441216"
    assert extract_x_list_id("@elonmusk") is None
    for bad in ("https://x.com/i/lists/not-digits", "list:abc", "https://x.com/i/lists/"):
        with pytest.raises(ValueError):
            extract_x_list_id(bad)

    data = tmp_path / "data"
    rsshub = tmp_path / "RSSHub"
    rsshub.mkdir()
    (rsshub / ".env").write_text("# TWITTER_AUTH_TOKEN=\n", encoding="utf-8")
    out: list[str] = []
    assert cfg.main(
        ["--data-dir", str(data), "--rsshub-dir", str(rsshub),
         "--add-x", "https://x.com/i/lists/1585430245762441216"],
        output_fn=out.append,
    ) == 0
    assert "TWITTER_AUTH_TOKEN" in "\n".join(out)
    feeds = {f.id: f for f in load_feeds(data / "briefings")}
    assert "x-list-1585430245762441216" in feeds
    assert feeds["x-list-1585430245762441216"].url == "http://localhost:1200/twitter/list/1585430245762441216"
    assert feeds["x-list-1585430245762441216"].channel == "x"
    assert cfg.main(
        ["--data-dir", str(data), "--rsshub-dir", str(rsshub), "--add-x", "https://x.com/i/lists/abc"],
        output_fn=out.append,
    ) == 1


def test_run_briefing_since_hours_defaults_to_24_and_can_disable(tmp_path: Path) -> None:
    from email.utils import format_datetime
    from datetime import timedelta, timezone
    from knowtree.briefing.feeds import DEFAULT_FEEDS, save_feeds_config
    run_mod = _load_named_script("run_briefing_since", "run_briefing.py")
    data = tmp_path / "data"
    save_feeds_config(data / "briefings", DEFAULT_FEEDS[:1])
    now = __import__("datetime").datetime.now(timezone.utc)
    fresh_dt = format_datetime(now - timedelta(hours=2))
    stale_dt = format_datetime(now - timedelta(hours=40))
    xml = (
        f'<rss version="2.0"><channel>'
        f'<item><guid>fresh</guid><title>Fresh</title><pubDate>{fresh_dt}</pubDate></item>'
        f'<item><guid>stale</guid><title>Stale</title><pubDate>{stale_dt}</pubDate></item>'
        f'</channel></rss>'
    ).encode()
    out: list[str] = []
    assert run_mod.main(
        ["--data-dir", str(data), "--raw", "--dry-run", "--no-auto-start", "--json"],
        output_fn=out.append, fetch_fn=lambda *a, **k: xml,
    ) == 0
    assert [i["title"] for i in json.loads(out[-1])["items"]] == ["Fresh"]
    assert run_mod.main(
        ["--data-dir", str(data), "--raw", "--dry-run", "--no-auto-start", "--since-hours", "0", "--json"],
        output_fn=out.append, fetch_fn=lambda *a, **k: xml,
    ) == 0
    assert [i["title"] for i in json.loads(out[-1])["items"]] == ["Fresh", "Stale"]
    assert run_mod.main(
        ["--data-dir", str(data), "--raw", "--dry-run", "--no-auto-start", "--since-hours", "-3", "--json"],
        output_fn=out.append, fetch_fn=lambda *a, **k: xml,
    ) == 1


def test_configure_briefing_add_blog_telegram_and_github_discussions(tmp_path: Path) -> None:
    from knowtree.briefing.sources import SUPPORTED_CHANNELS
    from knowtree.briefing.feeds import load_feeds
    cfg = _load_named_script("configure_briefing_all_channels", "configure_briefing.py")
    output = []
    data = tmp_path / "data"
    code = cfg.main(["--data-dir", str(data), "--add-github", "modelcontextprotocol/modelcontextprotocol:discussions",
                     "--github-state", "answered", "--add-blog", "/cursor/blog",
                     "--add-telegram", "@mcp_updates"], output_fn=output.append)
    assert code == 0, output
    feeds = load_feeds(data / "briefings")
    added = {feed.id: feed for feed in feeds}
    discussion = next(feed for feed in feeds if "/github/discussion/" in feed.url)
    assert discussion.url.endswith("/github/discussion/modelcontextprotocol/modelcontextprotocol/answered")
    assert any(feed.channel == "blog" and feed.url == "http://localhost:1200/cursor/blog" for feed in feeds)
    assert any(feed.channel == "telegram" and feed.url.endswith("/telegram/channel/mcp_updates") for feed in feeds)
    assert set(SUPPORTED_CHANNELS) == {"github", "arxiv", "x", "blog", "telegram"}
    assert not (data / "briefings" / "seen.json").exists()
