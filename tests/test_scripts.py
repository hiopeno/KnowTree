"""Unit tests for `scripts/clean_local_data.py` and `scripts/init_skills.py`."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any, Mapping

from knowtree import curriculum_agent, integrations, onboarding
from knowtree.models import CeilingMode, CourseOrigin
from knowtree.storage import KnowTreeStore

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "clean_local_data.py"


def _load_clean_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("clean_local_data", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _populate_knowtree_dir(base: Path) -> None:
    (base / "courses").mkdir(parents=True, exist_ok=True)
    (base / "curriculum").mkdir(parents=True, exist_ok=True)
    (base / "config.json").write_text('{"schema_version":"1.0"}\n', encoding="utf-8")
    (base / "changelog.jsonl").write_text("{}\n", encoding="utf-8")
    (base / ".init_state.json").write_text('{"status":"in_progress"}\n', encoding="utf-8")
    (base / "courses" / "cs336.json").write_text("{}\n", encoding="utf-8")
    (base / "curriculum" / "cs336_llm_scratch.json").write_text("{}\n", encoding="utf-8")
    (base / "dashboard.html").write_text("<html></html>", encoding="utf-8")
    (base / ".knowtree.lock").write_text("", encoding="utf-8")
    # Unrelated user file must NEVER be deleted
    (base / "unrelated_note.txt").write_text("keep me", encoding="utf-8")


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
    assert (fake_home_data / "courses" / "cs336.json").exists()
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
    assert not (fake_home_data / "courses").exists()
    assert not (fake_home_data / "curriculum").exists()
    assert not (fake_home_data / "changelog.jsonl").exists()
    assert not (fake_home_data / "dashboard.html").exists()
    assert (fake_workspace / "data" / "courses" / "cs336.json").exists()

    # 4. --workspace-only --yes cleans workspace data/ and dashboard.html only
    out.clear()
    code = mod.main(
        ["--workspace-only", "--yes"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    )
    assert code == 0
    assert not (fake_workspace / "data" / "courses").exists()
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
    courses = {c.course_id: c for c in store.list_courses()}
    assert set(courses.keys()) == {
        "math_linear_algebra",
        "cs336_llm_scratch",
        "learn_claude_code",
        "cmu_11768_ai_agents",
        "mit_6s081",
        "other_knowledge",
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
    assert courses["other_knowledge"].initial_rating == 0
    assert courses["other_knowledge"].modules == []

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
    assert "uv tool install" in "\n".join(out)
    int_store = KnowTreeStore(interactive_data)
    assert int_store.load_config().user.focus_topics == [
        "CS336",
        "Learn Claude Code",
        "CMU 11-768",
        "强化学习",
    ]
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
        assert "knowtree-curriculum/SKILL.md" in prompt
        assert "Recency First" in prompt
        assert "Course-Faithful Official Directory First" in prompt
        assert "Required Spec JSON Schema" in prompt
        assert "Human-in-the-Loop Preview" not in prompt
        assert "knowtree import-course --spec" not in prompt
        assert "2026" in prompt
        assert spec_path.parent == (tmp_path / "custom_curriculum").resolve()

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

    curriculum_dir = tmp_path / "custom_curriculum"
    out: list[str] = []
    code = mod.run_onboarding(
        [
            "--non-interactive",
            "--data-dir",
            str(data_dir),
            "--curriculum-dir",
            str(curriculum_dir),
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
    # All 3 web-researched structured curricula archived canonically under curriculum_dir
    archived_files = sorted(p.name for p in curriculum_dir.glob("*.json"))
    assert archived_files == [
        "cs336_llm_scratch.json",
        "math_linear_algebra.json",
        "probability_statistics.json",
    ]

    store = KnowTreeStore(data_dir)
    courses = {c.name: c for c in store.list_courses()}
    assert set(courses.keys()) == {"线性代数", "CS336", "概率论与数理统计", "其他知识"}
    assert courses["其他知识"].modules == []
    assert courses["线性代数"].ceiling_mode == CeilingMode.FULL
    assert courses["CS336"].ceiling_mode == CeilingMode.EBBINGHAUS
    assert courses["概率论与数理统计"].origin == CourseOrigin.COLD_START
    assert courses["概率论与数理统计"].initial_rating == 30


def test_init_skills_can_skip_other_knowledge_course(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    home = tmp_path / "home"
    home.mkdir()
    code = onboarding.run_onboarding(
        ["--non-interactive", "--use-builtin", "--skip-course", "其他知识",
         "--skip-skills", "--data-dir", str(data_dir)],
        home_dir=home, output_fn=lambda _: None,
    )
    assert code == 0
    assert "other_knowledge" not in {c.course_id for c in KnowTreeStore(data_dir).list_courses()}


def test_init_skills_checkpoint_interrupt_and_resume_skips_completed_work(
    tmp_path: Path,
) -> None:
    """Mid-run interruption persists checkpoint; next run resumes ONLY remaining courses and viz."""
    mod = onboarding
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    data_dir = tmp_path / "resume_kt"
    viz_out = tmp_path / "resumed_dashboard.html"

    # Run 1: Course 1 succeeds, Course 2 raises KeyboardInterrupt!
    run1_calls: list[str] = []

    def interrupting_runner(
        prompt: str,
        spec_path: Path,
        course_entry: Mapping[str, Any],
        model: str,
        d_dir: Path,
    ) -> tuple[int, str, str]:
        cid = str(course_entry["course_id"])
        run1_calls.append(cid)
        if cid == "math_linear_algebra":
            spec = _sample_spec(
                course_id=cid,
                discipline="数学基础",
                name="线性代数",
                origin="cold_start",
                ceiling_mode="full",
                initial_rating=60,
            )
            spec_path.parent.mkdir(parents=True, exist_ok=True)
            spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            return 0, "done", ""
        raise KeyboardInterrupt("Simulated Ctrl+C mid-CS336")

    out1: list[str] = []
    code1 = mod.run_onboarding(
        [
            "--non-interactive",
            "--data-dir",
            str(data_dir),
            "--education",
            "研究生二年级",
            "--major",
            "软件工程",
            "--course",
            "线性代数:60",
            "--course",
            "CS336:10",
            "--skip-course",
            "Learn Claude Code,CMU 11-768",
            "--export-viz",
            str(viz_out),
            "--date",
            "2026-12-12",
        ],
        home_dir=fake_home,
        output_fn=out1.append,
        which_fn=lambda _: "/usr/local/bin/knowtree",
        agent_runner=interrupting_runner,
    )
    assert code1 == 130
    assert run1_calls == ["math_linear_algebra", "cs336_llm_scratch"]
    assert (data_dir / ".init_state.json").is_file()
    assert not viz_out.exists()

    # Course 1 is already safely persisted on disk
    store = KnowTreeStore(data_dir)
    assert store.is_initialized()
    assert [c.course_id for c in store.list_courses()] == ["math_linear_algebra"]

    # --status surfaces the unfinished checkpoint
    status_out: list[str] = []
    assert (
        mod.run_onboarding(
            ["--status", "--data-dir", str(data_dir)],
            home_dir=fake_home,
            output_fn=status_out.append,
            which_fn=lambda _: "/usr/local/bin/knowtree",
        )
        == 0
    )
    assert "未完成的初始化断点" in "\n".join(status_out)
    assert "CS336" in "\n".join(status_out)

    # Run 2: Resume completes ONLY CS336 (never re-runs 线性代数) + exports dashboard + clears checkpoint
    run2_calls: list[str] = []

    def resuming_runner(
        prompt: str,
        spec_path: Path,
        course_entry: Mapping[str, Any],
        model: str,
        d_dir: Path,
    ) -> tuple[int, str, str]:
        cid = str(course_entry["course_id"])
        run2_calls.append(cid)
        spec = _sample_spec(
            course_id=cid,
            discipline="大模型与系统前沿",
            name="CS336",
            origin="added",
            ceiling_mode="ebbinghaus",
            initial_rating=10,
        )
        spec_path.parent.mkdir(parents=True, exist_ok=True)
        spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        return 0, "done", ""

    out2: list[str] = []
    code2 = mod.run_onboarding(
        ["--data-dir", str(data_dir), "--resume"],
        home_dir=fake_home,
        output_fn=out2.append,
        which_fn=lambda _: "/usr/local/bin/knowtree",
        agent_runner=resuming_runner,
    )
    assert code2 == 0, "\n".join(out2)
    assert run2_calls == ["cs336_llm_scratch"]
    assert "已完成，跳过" in "\n".join(out2)
    assert viz_out.is_file()
    assert not (data_dir / ".init_state.json").exists()

    cfg = store.load_config()
    assert cfg.user.education == "研究生二年级"
    assert cfg.user.major == "软件工程"
    assert {c.course_id for c in store.list_courses()} == {
        "math_linear_algebra",
        "cs336_llm_scratch",
        "other_knowledge",
    }
    assert store.load_course("cs336_llm_scratch").initial_rating == 10


def test_init_skills_resume_reuses_valid_spec_written_before_crash_and_restart(
    tmp_path: Path,
) -> None:
    """If a crash happened AFTER valid spec JSON was written, resume imports directly without re-calling LLM."""
    mod = onboarding
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    data_dir = tmp_path / "reconcile_kt"

    # Simulate a half-finished run where CS336's spec file was written right before a crash
    spec_file = data_dir / "curriculum" / "cs336_llm_scratch.json"
    spec_file.parent.mkdir(parents=True, exist_ok=True)
    spec_file.write_text(
        json.dumps(
            _sample_spec(
                course_id="cs336_llm_scratch",
                discipline="大模型与系统前沿",
                name="CS336",
                origin="added",
                ceiling_mode="ebbinghaus",
                initial_rating=30,
            ),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    ckpt_payload = {
        "schema_version": "1.0",
        "status": "in_progress",
        "mode": "agent",
        "model": "gemini-4-neon-high",
        "created_at": "2026-12-12T10:00:00+08:00",
        "updated_at": "2026-12-12T10:01:00+08:00",
        "init_date": "2026-12-12",
        "force_data": False,
        "export_viz": None,
        "target_dirs": [str(fake_home / ".agents" / "skills")],
        "copy_mode": False,
        "user": {
            "education": "本科四年级",
            "major": "计算机科学",
            "focus_topics": ["CS336"],
        },
        "steps": {
            "skills_mounted": True,
            "config_initialized": False,
            "viz_exported": False,
        },
        "courses": [
            {
                "name": "CS336",
                "course_id": "cs336_llm_scratch",
                "origin": "added",
                "ceiling_mode": "ebbinghaus",
                "initial_rating": 30,
                "source_kind": "agent",
                "template_id": "cs336_llm_scratch",
                "spec_path": str(spec_file),
                "status": "researching",
                "attempts": 1,
                "last_error": "Process killed",
                "updated_at": "2026-12-12T10:01:00+08:00",
            }
        ],
    }
    (data_dir / ".init_state.json").write_text(
        json.dumps(ckpt_payload, ensure_ascii=False), encoding="utf-8"
    )

    llm_calls = {"count": 0}

    def should_not_be_called(*args: Any, **kwargs: Any) -> tuple[int, str, str]:
        llm_calls["count"] += 1
        raise AssertionError("Runner should NOT be called when valid Spec already exists!")

    out: list[str] = []
    code = mod.run_onboarding(
        ["--non-interactive", "--data-dir", str(data_dir)],
        home_dir=fake_home,
        output_fn=out.append,
        which_fn=lambda _: "/usr/local/bin/knowtree",
        agent_runner=should_not_be_called,
    )
    assert code == 0, "\n".join(out)
    assert llm_calls["count"] == 0
    assert "跳过重复模型调用" in "\n".join(out)
    assert not (data_dir / ".init_state.json").exists()

    store = KnowTreeStore(data_dir)
    assert store.load_config().user.education == "本科四年级"
    assert store.load_course("cs336_llm_scratch").initial_rating == 30

    # Verify --restart discards an existing checkpoint and starts fresh
    (data_dir / ".init_state.json").write_text(
        json.dumps(ckpt_payload, ensure_ascii=False), encoding="utf-8"
    )
    out.clear()
    code_restart = mod.run_onboarding(
        [
            "--non-interactive",
            "--use-builtin",
            "--restart",
            "--force-data",
            "--skip-course",
            "CS336,Learn Claude Code,CMU 11-768",
            "--course",
            "线性代数:90",
            "--data-dir",
            str(data_dir),
        ],
        home_dir=fake_home,
        output_fn=out.append,
        which_fn=lambda _: "/usr/local/bin/knowtree",
    )
    assert code_restart == 0, "\n".join(out)
    assert not (data_dir / ".init_state.json").exists()
    assert {c.course_id for c in store.list_courses()} == {"math_linear_algebra", "other_knowledge"}
    assert store.load_course("math_linear_algebra").initial_rating == 90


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
        use_tty_spinner=False,
    )
    assert rc == 0
    assert stdout == "FINAL_OK"
    assert stderr == ""
    joined = "\n".join(progress_lines)
    assert "已连接模型 gemini-4-neon-high（会话 abcdef12）" in joined
    assert "读取文件：SKILL.md" in joined
    assert "联网检索：MIT 18.06 Linear Algebra syllabus" in joined
    assert "第 1 轮思考完成（4.2s，思考 320 tokens）" in joined
    assert "写入课程大纲 Spec：math_linear_algebra_spec.json" in joined
    assert "Spec 文件已落盘（0.3s）" in joined
    assert "Agent 完成（耗时 8.5s｜联网检索 1 次｜输入 5,000 / 输出 800 / 思考 320 tokens）" in joined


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


def test_open_dashboard_script_generates_and_opens_html(tmp_path: Path) -> None:
    init_mod = onboarding
    viz_mod = _load_open_dashboard_script()

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    data_dir = tmp_path / "kt_data"
    out_html = tmp_path / "dashboard.html"

    # 1. Uninitialized data dir returns 1 with helpful hint
    out: list[str] = []
    opened: list[Path] = []
    code = viz_mod.main(
        ["--data-dir", str(data_dir), "--output", str(out_html)],
        output_fn=out.append,
        open_fn=lambda p: (opened.append(p) or True),
    )
    assert code == 1
    assert "尚未初始化" in "\n".join(out)
    assert not out_html.exists()
    assert opened == []

    # 2. Initialize via builtin mode, then generate & open dashboard
    assert (
        init_mod.run_onboarding(
            [
                "--non-interactive",
                "--use-builtin",
                "--skip-skills",
                "--data-dir",
                str(data_dir),
                "--date",
                "2026-12-12",
            ],
            home_dir=fake_home,
            output_fn=lambda _: None,
        )
        == 0
    )

    out.clear()
    code = viz_mod.main(
        ["--data-dir", str(data_dir), "--output", str(out_html), "--date", "2026-12-12"],
        output_fn=out.append,
        open_fn=lambda p: (opened.append(p) or True),
    )
    assert code == 0, "\n".join(out)
    assert out_html.is_file()
    assert opened == [out_html.resolve()]
    joined = "\n".join(out)
    assert "5 门课程" in joined
    assert "已在默认浏览器中打开看板" in joined

    # 3. --no-open refreshes HTML without invoking browser
    opened.clear()
    out.clear()
    code = viz_mod.main(
        ["--data-dir", str(data_dir), "--output", str(out_html), "--no-open"],
        output_fn=out.append,
        open_fn=lambda p: (opened.append(p) or True),
    )
    assert code == 0
    assert opened == []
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
    assert "not a continuation" in integrations.STICKY_RULE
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
    integrations.install_mcp_config(home_dir=home, codex_path="/bin/knowtree-mcp",
                                    antigravity_path="/bin/knowtree-mcp")
    integrations.install_mcp_config(home_dir=home, codex_path="/bin/knowtree-mcp",
                                    antigravity_path="/bin/knowtree-mcp")
    toml = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert "model = 'keep'" in toml and "[mcp_servers.other]" in toml
    assert toml.count("[mcp_servers.knowtree]") == 1
    mcp_json = json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
    assert mcp_json["other"]["enabled"] is True
    assert mcp_json["mcpServers"]["knowtree"]["command"] == "/bin/knowtree-mcp"

    integrations.remove_sticky_rule([codex, antigravity, claude])
    integrations.remove_mcp_config(home_dir=home)
    assert codex.read_text(encoding="utf-8") == "# My rules\nKeep this.\n"
    assert not antigravity.exists() and not claude.exists()
    assert "model = 'keep'" in (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8")) == {"other": {"enabled": True}}


def test_mcp_config_accepts_empty_antigravity_placeholder(tmp_path: Path) -> None:
    home = tmp_path / "home"
    gemini = home / ".gemini" / "config" / "mcp_config.json"
    gemini.parent.mkdir(parents=True)
    gemini.write_text("", encoding="utf-8")
    integrations.install_mcp_config(home_dir=home, codex_path="knowtree-mcp")
    config = json.loads(gemini.read_text(encoding="utf-8"))
    assert config["mcpServers"]["knowtree"]["command"] == "knowtree-mcp"


def test_mcp_binary_prefers_global_tool_and_install_can_target_one_client(tmp_path: Path) -> None:
    home = tmp_path / "home"
    global_binary = home / ".local" / "bin" / "knowtree-mcp"
    global_binary.parent.mkdir(parents=True)
    global_binary.write_text("#!/bin/sh\n", encoding="utf-8")
    global_binary.chmod(0o755)
    assert integrations.find_knowtree_mcp_binary(
        home_dir=home, which_fn=lambda _: "/repo/.venv/bin/knowtree-mcp"
    ) == str(global_binary)

    paths = integrations.install_mcp_config(
        home_dir=home, codex_path=str(global_binary), clients=("codex",)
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
    assert not codex_rule.exists() and not antigravity_rule.exists() and not claude_rule.exists()
    assert not (home / ".codex" / "config.toml").exists()
    assert not (home / ".gemini" / "config" / "mcp_config.json").exists()


def test_onboarding_filters_mcp_targets_and_requires_opt_in_without_skills(tmp_path: Path) -> None:
    home = tmp_path / "home"
    output: list[str] = []
    assert onboarding.run_onboarding(
        ["--skip-data", "--target", "all"], home_dir=home,
        output_fn=output.append, which_fn=lambda name: "/usr/local/bin/knowtree-mcp" if name == "knowtree-mcp" else None,
    ) == 0
    config = json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
    assert config["mcpServers"]["knowtree"]["command"] == "/usr/local/bin/knowtree-mcp"
    codex_config = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert 'command = "/usr/local/bin/knowtree-mcp"' in codex_config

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
    assert not (home / ".codex" / "config.toml").exists()
    assert (home / ".gemini" / "config" / "mcp_config.json").exists()
    assert module.main(["--target", "antigravity", "--yes"], home_dir=home,
                       output_fn=lambda _: None) == 0
    assert not (home / ".gemini" / "config" / "mcp_config.json").exists()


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
    from knowtree.models import Signal, UserProfile
    from knowtree.templates import build_custom_course

    mod = _load_clean_script()
    fake_home_data = tmp_path / "home_knowtree"
    fake_workspace = tmp_path / "workspace"
    ws_curriculum = fake_workspace / "data" / "curriculum"
    ws_curriculum.mkdir(parents=True)

    spec_data = _sample_spec(
        course_id="cs_sample",
        discipline="工程",
        name="示例课程",
        origin="added",
        ceiling_mode="ebbinghaus",
        initial_rating=0,
    )
    (ws_curriculum / "cs_sample.json").write_text(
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
        "其他知识/编程语言与运行时/REPL",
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
    assert "其他知识" in preview_text
    assert "dry-run" in preview_text
    assert store.course_path("other_knowledge").exists()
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
    assert store.course_path("other_knowledge").exists()
    assert store.load_course("other_knowledge").modules == []
    assert not stale_board.exists()
    assert (fake_home_data / "config.json").exists()
    assert (fake_home_data / "unrelated_note.txt").exists()
    assert (ws_curriculum / "cs_sample.json").exists()
    reloaded = store.load_course("cs_sample")
    assert [c.name for c in reloaded.modules[0].children] == ["核心概念甲", "核心概念乙"]
    assert all(c.is_leaf and c.evidence_count == 0 and not c.notes for c in reloaded.modules[0].children)
    assert len(store.read_changelog()) == 3

    # 3. Running interactions mode again reports already clean without prompting
    out.clear()

    def _must_not_prompt(_: str) -> str:
        raise AssertionError("already clean interactions mode should not prompt")

    code = mod.main(
        ["--data-dir", str(fake_home_data), "--reset-interactions"],
        workspace_root=fake_workspace,
        input_fn=_must_not_prompt,
        output_fn=out.append,
    )
    assert code == 0
    assert "已处于干净状态" in "\n".join(out)

    # 4. Conflicting options fail cleanly with exit code 1
    out.clear()
    assert mod.main(
        ["--data-dir", str(fake_home_data), "--reset-interactions", "--mode", "all"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    ) == 1
    assert mod.main(
        ["--data-dir", str(fake_home_data), "--mode", "interactions", "--keep-config"],
        workspace_root=fake_workspace,
        output_fn=out.append,
    ) == 1

    # 5. Interactive choice: pick '2' (all) then confirm 'y' wipes everything
    out.clear()
    answers_all = iter(["2", "y"])
    code = mod.main(
        ["--data-dir", str(fake_home_data)],
        workspace_root=fake_workspace,
        input_fn=lambda _: next(answers_all),
        output_fn=out.append,
    )
    assert code == 0
    assert not (fake_home_data / "config.json").exists()
    assert not (fake_home_data / "courses").exists()
    assert not ws_curriculum.exists()
    assert (fake_home_data / "unrelated_note.txt").exists()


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
