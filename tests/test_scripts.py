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


def test_shared_runner_streams_large_prompt_through_stdin_without_deadlock(tmp_path: Path) -> None:
    prompt = "λ" * 1_000_000
    rc, stdout, stderr = curriculum_agent._run_subprocess_streaming(
        [sys.executable, "-c", "import sys; print(len(sys.stdin.buffer.read()))"],
        cwd=tmp_path, timeout_sec=10, parse_stream_json=False, output_fn=lambda _line: None,
        stdin_text=prompt,
    )
    assert rc == 0 and stderr == ""
    assert stdout.strip() == str(len(prompt.encode("utf-8")))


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


def test_open_dashboard_script_runs_foreground_statuses_and_stops(tmp_path: Path, monkeypatch: Any) -> None:
    from knowtree.dashboard import server as dashboard
    init_mod = onboarding
    wrapper = _load_open_dashboard_script()
    home = tmp_path / "home"
    home.mkdir()
    data_dir = tmp_path / "kt_data"
    rsshub_dir = tmp_path / "isolated-rsshub"
    out: list[str] = []
    served: list[dict[str, Any]] = []
    opened: list[str] = []
    assert wrapper.main(["--data-dir", str(data_dir), "--no-open"], output_fn=out.append) == 1
    assert "尚未初始化" in out[-1]
    assert init_mod.run_onboarding(["--non-interactive", "--use-builtin", "--skip-skills",
        "--data-dir", str(data_dir), "--date", "2026-12-12"], home_dir=home,
        output_fn=lambda _: None) == 0

    def fake_serve(serve_data_dir, **kwargs):
        served.append({"data_dir": serve_data_dir, **kwargs})
        kwargs["ready_fn"](kwargs["port"])

    # Pre-existing stale server is terminated before foreground bind
    (data_dir / ".dashboard_server.json").write_text(json.dumps({
        "pid": 456, "port": 9001, "data_dir": str(data_dir.resolve()),
        "rsshub_dir": str(rsshub_dir),
    }))
    health_state = {"ok": True, "pid": 456, "port": 9001, "data_dir": str(data_dir.resolve())}
    stale_checks = iter([dict(health_state), None])
    killed: list[tuple[int, int]] = []
    assert dashboard.run_open_dashboard_cli(
        ["--data-dir", str(data_dir), "--port", "9001", "--rsshub-dir", str(rsshub_dir)],
        output_fn=out.append,
        open_fn=lambda url: opened.append(url) or True,
        serve_fn=fake_serve,
        health_fn=lambda _port: next(stale_checks, None),
        kill_fn=lambda pid, sig: killed.append((pid, sig)),
        sleep_fn=lambda _: None,
    ) == 0
    assert killed == [(456, dashboard.signal.SIGTERM)]
    assert len(served) == 1 and served[0]["rsshub_dir"] == rsshub_dir
    assert served[0]["output_fn"] == out.append
    assert opened == ["http://127.0.0.1:9001/"]
    assert not (data_dir / ".dashboard_server.json").exists()

    # --no-open skips browser launch; bind OSError returns 1
    opened.clear()
    assert dashboard.run_open_dashboard_cli(
        ["--data-dir", str(data_dir), "--port", "9002", "--no-open"],
        output_fn=out.append,
        open_fn=lambda url: opened.append(url) or True,
        serve_fn=fake_serve,
        health_fn=lambda _port: None,
    ) == 0
    assert opened == []

    def busy_serve(*_args, **_kwargs):
        raise OSError("Address already in use")

    assert dashboard.run_open_dashboard_cli(
        ["--data-dir", str(data_dir), "--port", "9002", "--no-open"],
        output_fn=out.append,
        serve_fn=busy_serve,
        health_fn=lambda _port: None,
    ) == 1
    assert "9002" in out[-1]

    # --status reports both dashboard and RSSHub statuses
    (data_dir / ".dashboard_server.json").write_text(json.dumps({
        "pid": 456, "port": 9001, "data_dir": str(data_dir.resolve()),
        "rsshub_dir": str(rsshub_dir),
    }))
    rss_status = {"running": True, "port": 1200, "pid": 789, "managed": True}
    assert dashboard.run_open_dashboard_cli(
        ["--data-dir", str(data_dir), "--status"], output_fn=out.append,
        health_fn=lambda port: dict(health_state) if port == 9001 else None,
        rsshub_status_fn=lambda path: rss_status,
    ) == 0
    assert "看板服务：运行中" in out[-2] and "RSSHub：运行中" in out[-1]

    # --stop stops both dashboard and managed RSSHub
    stopped_rss: list[Path] = []
    monkeypatch.setattr(dashboard.os, "kill", lambda pid, sig: None)
    responses = iter([dict(health_state), None])
    assert dashboard.run_open_dashboard_cli(
        ["--data-dir", str(data_dir), "--stop"], output_fn=out.append,
        health_fn=lambda port: next(responses, None), sleep_fn=lambda _: None,
        stop_rsshub_fn=lambda path: stopped_rss.append(path) or True,
    ) == 0
    assert stopped_rss == [rsshub_dir] and "托管 RSSHub" in out[-1]
    assert not (data_dir / ".dashboard_server.json").exists()

    # --stop cleans orphaned default RSSHub when state file is absent
    fallback_stopped: list[Path] = []
    assert dashboard.run_open_dashboard_cli(
        ["--data-dir", str(data_dir), "--stop"], output_fn=out.append,
        health_fn=lambda _port: None,
        stop_rsshub_fn=lambda path: fallback_stopped.append(path) or True,
    ) == 0
    assert fallback_stopped == [dashboard.DEFAULT_RSSHUB_DIR]
    assert "残留托管 RSSHub" in out[-1]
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

    # 5. Interactive choice: pick '3' (all) then confirm 'y' wipes everything
    out.clear()
    answers_all = iter(["3", "y"])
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


def test_clean_local_data_briefings_mode_and_dashboard_stop_injection(tmp_path: Path) -> None:
    from knowtree.core.models import UserProfile
    from knowtree.core.templates import build_custom_course
    mod = _load_clean_script()
    home = tmp_path / "home-data"
    workspace = tmp_path / "workspace"
    store = KnowTreeStore(home)
    store.initialize_cold_start(
        user=UserProfile(education="研究生", major="计算机"),
        courses=[build_custom_course(discipline="工程", name="Keep tree", initial_rating=0,
                                     modules=[{"id":"m", "name":"M", "concepts":["L"]}])],
        today="2026-12-20",
    )
    from knowtree.briefing.feeds import init_feeds
    init_feeds(store.briefings_dir)
    snapshot = store.briefings_dir / "2026-12-20.json"
    snapshot.write_text("{}", encoding="utf-8")
    seen = store.briefings_dir / "seen.json"
    seen.write_text("{}", encoding="utf-8")
    feed_config = store.briefings_dir / "feeds.json"
    debug_dir = store.briefings_dir / ".debug"
    debug_dir.mkdir()
    (debug_dir / "last_curation.json").write_text("{}", encoding="utf-8")
    tree_path = store.course_path("keep_tree")
    out: list[str] = []

    assert mod.main(["--data-dir", str(home), "--mode", "briefings", "--dry-run"],
                    workspace_root=workspace, output_fn=out.append) == 0
    assert snapshot.exists() and seen.exists() and feed_config.exists() and tree_path.exists()
    assert debug_dir.exists()
    assert mod.main(["--data-dir", str(home), "--mode", "briefings", "--yes"],
                    workspace_root=workspace, output_fn=out.append) == 0
    assert not snapshot.exists() and not seen.exists() and not debug_dir.exists()
    assert feed_config.exists() and tree_path.exists()
    snapshot.write_text("{}", encoding="utf-8")
    seen.write_text("{}", encoding="utf-8")
    assert mod.main(["--data-dir", str(home), "--mode", "briefings", "--keep-config"],
                    workspace_root=workspace, output_fn=out.append) == 1
    answers = iter(["2", "y"])
    assert mod.main(["--data-dir", str(home)], workspace_root=workspace,
                    input_fn=lambda _: next(answers), output_fn=out.append) == 0
    assert not snapshot.exists() and not seen.exists()
    assert feed_config.exists() and tree_path.exists()

    state = home / ".dashboard_server.json"
    log = home / ".dashboard_server.log"
    state.write_text("{}", encoding="utf-8")
    log.write_text("server log", encoding="utf-8")
    called: list[Path] = []
    def stop_server(service_store):
        called.append(service_store.data_dir)
        return True
    assert mod.main(["--data-dir", str(home), "--mode", "all", "--dry-run"],
                    workspace_root=workspace, stop_server_fn=stop_server,
                    output_fn=out.append) == 0
    assert not called and state.exists() and log.exists()
    assert mod.main(["--data-dir", str(home), "--mode", "all"], workspace_root=workspace,
                    input_fn=lambda _: "n", stop_server_fn=stop_server,
                    output_fn=out.append) == 0
    assert not called and state.exists() and log.exists()
    assert mod.main(["--data-dir", str(home), "--mode", "all", "--yes"],
                    workspace_root=workspace, stop_server_fn=stop_server,
                    output_fn=out.append) == 0
    assert called == [home.resolve()]
    assert not state.exists() and not log.exists()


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
