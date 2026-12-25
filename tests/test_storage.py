"""Comprehensive unit tests for KnowTree storage (`storage.py`) and templates (`templates.py`).

Covers built-in templates, direct L4 preset leaf creation (`evidence_count=0`,
`is_measured=False`), anti-drift curriculum spec validation (`import_course_spec`),
atomic writes, dynamic 6-level growth, non-leaf protection (`fallback` vs `reject`),
multi-keyword search, interaction reset, and changelog parsing.
"""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path

import pytest

from knowtree.core.models import (
    CeilingMode,
    ChangeSource,
    Course,
    CourseOrigin,
    ERR_NON_LEAF_TARGET,
    FALLBACK_LEAF_NAME,
    GroupNode,
    LeafNode,
    NonLeafPolicy,
    Signal,
    SkipReason,
    UpdateStatus,
    UserProfile,
)
from knowtree.core.maintenance import reset_interactions
from knowtree.core.queries import search_nodes
from knowtree.core.scoring import collect_leaves
from knowtree.core.storage import (
    AlreadyInitializedError,
    ConfigNotFoundError,
    CourseAlreadyExistsError,
    CourseModuleNotFoundError,
    CourseNotFoundError,
    DEFAULT_DATA_DIR,
    ENV_KNOWTREE_HOME,
    InvalidPathError,
    KnowTreeStore,
    NonLeafTargetError,
    PathNotFoundError,
    atomic_write_json,
    parse_path,
    resolve_data_dir,
)
from knowtree.core.templates import (
    OTHER_KNOWLEDGE_COURSE_IDS,
    OTHER_KNOWLEDGE_COURSE_NAMES,
    OTHER_KNOWLEDGE_TEMPLATES,
    build_course_from_template,
    build_custom_course,
    find_other_knowledge_template,
    find_template,
    list_builtin_templates,
    validate_and_build_course_spec,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_user() -> UserProfile:
    return UserProfile(
        education="研究生一年级",
        major="计算机科学与技术",
        focus_topics=["CS336"],
    )


def _init_os_store(
    tmp_path: Path,
    *,
    os_rating: int = 60,
) -> KnowTreeStore:
    """Create a clean custom OS course store (no preset L4 leaves) for tree-growth tests."""
    store = KnowTreeStore(tmp_path)
    os_course = build_custom_course(
        course_id="cs_os",
        discipline="计算机核心专业课",
        name="操作系统",
        initial_rating=os_rating,
        modules=[
            "进程与线程管理",
            "CPU 调度算法",
            "并发与同步",
            "死锁预防、避免与检测",
            "内存管理与虚拟内存",
            "文件系统与磁盘 I/O",
            "系统调用、中断与进程间通信",
        ],
        origin=CourseOrigin.COLD_START,
    )
    store.initialize_cold_start(
        user=_make_user(),
        courses=[os_course],
        today="2026-12-11",
        now_iso="2026-12-11T12:00:00+08:00",
    )
    return store


# ---------------------------------------------------------------------------
# 1. Built-in Minimal Templates (`线性代数` + `CS336`) & Curriculum Spec Import
# ---------------------------------------------------------------------------


class TestTemplatesAndCurriculumImport:
    def test_builtin_templates_keep_four_default_courses(self) -> None:
        assert [t.course_id for t in [t for t in list_builtin_templates() if t.default_origin == CourseOrigin.COLD_START]] == ["math_linear_algebra"]
        assert [t.course_id for t in [t for t in list_builtin_templates() if t.default_origin == CourseOrigin.ADDED]] == [
            "cs336_llm_scratch",
            "learn_claude_code",
            "cmu_11768_ai_agents",
        ]
        assert len((*list_builtin_templates(), *OTHER_KNOWLEDGE_TEMPLATES)) == 17
        assert len(OTHER_KNOWLEDGE_TEMPLATES) == 13
        assert OTHER_KNOWLEDGE_COURSE_NAMES == (
            "数学", "英语", "语文", "化学", "物理", "地理",
            "生物", "历史", "政治", "计算机", "电子", "经济", "哲学",
        )
        assert len(list_builtin_templates()) == 4
        assert sorted(len(item.modules) for item in list_builtin_templates()) == [10, 17, 17, 23]

        # Old 17 courses were cleanly removed
        for removed in ("cs_os", "cs_ds", "cs_net", "ai_dl", "topic_llm_agents"):
            assert find_template(removed) is None

        # Lookup by name, id, and alias
        assert find_template("线性代数") == find_template("线性代数")
        assert find_template("Linear Algebra") == find_template("线性代数")
        assert find_template("CS336") == find_template("CS336")
        assert find_template("Stanford CS336") == find_template("CS336")
        assert find_template("learn claude code") == find_template("Learn Claude Code")
        assert find_template("CMU 11768") == find_template("CMU 11-768")
        assert find_template("CMU 11-768") == find_template("CMU 11-768")

    def test_builtin_added_origin_uses_ebbinghaus_default(self) -> None:
        course = build_course_from_template(
            find_template("线性代数"), 0, origin=CourseOrigin.ADDED
        )
        assert course.origin == CourseOrigin.ADDED
        assert course.ceiling_mode == CeilingMode.EBBINGHAUS

        # All 4 built-in templates have rich L3 modules and atomic L4 concepts
        assert len(find_template("线性代数").modules) == 10
        assert sum(len(m.concepts) for m in find_template("线性代数").modules) == 60
        assert len(find_template("CS336").modules) == 17
        assert sum(len(m.concepts) for m in find_template("CS336").modules) == 109
        assert len(find_template("CS336").sources) >= 2
        assert len(find_template("Learn Claude Code").modules) == 17
        assert sum(len(m.concepts) for m in find_template("Learn Claude Code").modules) == 98
        assert len(find_template("Learn Claude Code").sources) >= 2
        assert len(find_template("CMU 11-768").modules) == 23
        assert sum(len(m.concepts) for m in find_template("CMU 11-768").modules) == 138
        assert len(find_template("CMU 11-768").sources) >= 2

    def test_direct_preset_leaves_inherit_ceiling_and_start_unmeasured(
        self,
        tmp_path: Path,
    ) -> None:
        la = build_course_from_template(find_template("线性代数"), "熟悉")
        cs336 = build_course_from_template(find_template("CS336"), "没有印象")

        assert la.origin == CourseOrigin.COLD_START
        assert la.ceiling_mode == CeilingMode.FULL
        assert la.initial_rating == 60
        assert cs336.origin == CourseOrigin.ADDED
        assert cs336.ceiling_mode == CeilingMode.EBBINGHAUS
        assert cs336.initial_rating == 0

        # Every preset concept is directly created as a LeafNode with evidence_count=0
        la_leaves = [c for m in la.modules for c in m.children]
        assert len(la_leaves) == 60
        assert all(
            isinstance(lf, LeafNode)
            and lf.mastery == 60
            and lf.ceiling == 100
            and lf.stage == 10
            and lf.evidence_count == 0
            and lf.is_measured is False
            for lf in la_leaves
        )

        cs_leaves = [c for m in cs336.modules for c in m.children]
        assert len(cs_leaves) == 109
        assert all(
            isinstance(lf, LeafNode)
            and lf.mastery == 0
            and lf.ceiling == 10
            and lf.stage == 1
            and lf.evidence_count == 0
            and lf.is_measured is False
            for lf in cs_leaves
        )

        store = KnowTreeStore(tmp_path)
        store.initialize_cold_start(
            user=_make_user(),
            courses=[la, cs336],
            today="2026-12-11",
        )

        # Updating an existing preset leaf flips is_measured -> True without duplicating
        res_la = store.update_node(
            "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD",
            Signal.UNFAMILIAR,
            note="混淆左右奇异向量",
            today="2026-12-11",
        )
        assert res_la.transition.created_node is False
        assert res_la.transition.before == 60
        assert res_la.transition.after == 20
        assert res_la.transition.node.is_measured is True
        # 6 leaves [20, 60, 60, 60, 60, 60] -> pure arithmetic mean round(320/6) = 53
        assert res_la.module.computed_mastery == 53

        # Updating a preset CS336 leaf in ebbinghaus mode: 0 -> 10 on day 0, 10 -> 20 on day 1
        res_cs0 = store.update_node(
            "CS336/GPU 与 TPU 硬件体系结构（GPUs & TPUs）/FlashAttention 分块矩阵乘与在线 Softmax 前向算法",
            Signal.APPLIED,
            today="2026-12-11",
        )
        assert res_cs0.transition.created_node is False
        assert res_cs0.transition.after == 10
        assert res_cs0.transition.ceiling_after == 10

        res_cs1 = store.update_node(
            "CS336/GPU 与 TPU 硬件体系结构（GPUs & TPUs）/FlashAttention 分块矩阵乘与在线 Softmax 前向算法",
            Signal.APPLIED,
            today="2026-12-12",
        )
        assert res_cs1.transition.after == 20
        assert res_cs1.transition.ceiling_after == 20
        assert res_cs1.transition.node.stage == 2

    def test_import_course_spec_and_anti_drift_validation(self, tmp_path: Path) -> None:
        valid_spec = {
            "course_id": "mit_6s081",
            "discipline": "系统基础",
            "name": "MIT 6.S081 操作系统工程",
            "origin": "added",
            "ceiling_mode": "ebbinghaus",
            "initial_rating": 30,
            "sources": ["https://pdos.csail.mit.edu/6.828/"],
            "modules": [
                {
                    "id": "virtual_memory",
                    "name": "页表与虚拟内存",
                    "concepts": ["Sv39 多级页表", "缺页异常与 COW Fork"],
                },
                {
                    "id": "concurrency",
                    "name": "锁与并发原语",
                    "concepts": ["自旋锁与内存屏障", "Sleep Lock 与调度"],
                },
            ],
        }
        store = KnowTreeStore(tmp_path)
        imported = store.import_course_spec(valid_spec, today="2026-12-12")
        assert imported.course_id == "mit_6s081"
        assert imported.ceiling_mode == CeilingMode.EBBINGHAUS
        assert imported.sources == ["https://pdos.csail.mit.edu/6.828/"]
        assert len(imported.modules) == 2
        assert sum(len(m.children) for m in imported.modules) == 4

        # Duplicate import without force raises CourseAlreadyExistsError
        with pytest.raises(CourseAlreadyExistsError):
            store.import_course_spec(valid_spec, today="2026-12-12")

        # Chronological module name rejected (anti-drift!)
        bad_week = dict(valid_spec, course_id="bad_week", modules=[{"name": "Week 1: Intro", "concepts": ["A"]}])
        with pytest.raises(ValueError, match="chronological"):
            validate_and_build_course_spec(bad_week)

        bad_zh_week = dict(valid_spec, course_id="bad_zh", modules=[{"name": "第 2 讲：页表", "concepts": ["A"]}])
        with pytest.raises(ValueError, match="chronological"):
            validate_and_build_course_spec(bad_zh_week)

        # Duplicate concept across modules rejected (MECE check!)
        bad_dup = dict(
            valid_spec,
            course_id="bad_dup",
            modules=[
                {"name": "模块A", "concepts": ["KV Cache"]},
                {"name": "模块B", "concepts": ["kv cache"]},
            ],
        )
        with pytest.raises(ValueError, match="Duplicate concept"):
            validate_and_build_course_spec(bad_dup)

        # Overly long sentence-style concept rejected (> 48 chars)
        bad_long = dict(
            valid_spec,
            course_id="bad_long",
            modules=[{"name": "模块A", "concepts": ["这是一段明显超过四十八个字符上限的非常冗长且不符合原子概念命名规范的完整长句子解释描述而不是简短标准术语"]}],
        )
        with pytest.raises(ValueError, match="48"):
            validate_and_build_course_spec(bad_long)

        # Official numbered session directories (e.g. s00..s20, 21 modules) are faithfully allowed!
        faithful_21 = dict(
            valid_spec,
            course_id="faithful_sessions",
            modules=[
                {"id": f"s{i:02d}_unit", "name": f"s{i:02d} 官方模块{i}", "concepts": [f"核心概念{i}"]}
                for i in range(21)
            ],
        )
        built_21 = validate_and_build_course_spec(faithful_21)
        assert len(built_21.modules) == 21

        # Too many modules (> 30) rejected
        bad_many_mods = dict(
            valid_spec,
            course_id="bad_mods",
            modules=[{"name": f"主题模块{i}", "concepts": [f"概念{i}"]} for i in range(31)],
        )
        with pytest.raises(ValueError, match="Too many L3 modules"):
            validate_and_build_course_spec(bad_many_mods)

        # Slash `/` rejected in course.name, discipline, module.name, and concept
        with pytest.raises(ValueError, match="cannot contain '/'"):
            validate_and_build_course_spec(dict(valid_spec, name="CS/336"))
        with pytest.raises(ValueError, match="cannot contain '/'"):
            validate_and_build_course_spec(dict(valid_spec, discipline="AI/Systems"))
        with pytest.raises(ValueError, match="cannot contain '/'"):
            validate_and_build_course_spec(
                dict(
                    valid_spec,
                    modules=[{"name": "SFT/RLHF 对齐", "concepts": ["DPO"]}],
                )
            )
        with pytest.raises(ValueError, match="cannot contain '/'"):
            validate_and_build_course_spec(
                dict(
                    valid_spec,
                    modules=[{"name": "后训练对齐", "concepts": ["RLHF/DPO"]}],
                )
            )

        # Search-engine grounding redirect URL rejected in sources
        with pytest.raises(ValueError, match="redirect"):
            validate_and_build_course_spec(
                dict(
                    valid_spec,
                    sources=[
                        "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc"
                    ],
                )
            )

        with pytest.raises(ValueError, match="at least one non-empty source"):
            validate_and_build_course_spec(
                dict(valid_spec, sources=["   "]), require_sources=True,
            )
        with pytest.raises(TypeError, match="string or mapping"):
            build_custom_course(
                discipline="工程", name="严格模块", initial_rating=0,
                modules=[("legacy_id", "Legacy tuple")],  # type: ignore[list-item]
            )
        assert find_template("Claude Code").course_id == "learn_claude_code"

        # Fresh uninitialized store auto-bootstraps config.json on import_course_spec
        assert store.is_initialized() is True
        bootstrapped_cfg = store.load_config()
        assert bootstrapped_cfg.schema_version == "1.0"

    def test_add_course_defaults_to_a2_and_force_reinit(self, tmp_path: Path) -> None:
        store = _init_os_store(tmp_path)
        added = store.add_course(
            discipline="前沿科研专题",
            name="强化学习前沿",
            initial_rating="没有印象",
            modules=["PPO", "GRPO", "Reward Modeling"],
            today="2026-12-11",
        )
        assert added.origin == CourseOrigin.ADDED
        assert added.ceiling_mode == CeilingMode.EBBINGHAUS
        assert added.initial_rating == 0

        with pytest.raises(CourseAlreadyExistsError):
            store.add_course(
                discipline="前沿科研专题",
                name="强化学习前沿",
                initial_rating=0,
                modules=["PPO"],
            )

        with pytest.raises(AlreadyInitializedError):
            store.initialize_cold_start(user=_make_user(), courses=[])

        built = [build_course_from_template(find_template("线性代数"), "熟悉")]
        assert len(built) == 1
        custom = build_custom_course(
            discipline="自定义",
            name="Rust 系统编程",
            initial_rating=30,
            modules=["所有权", "生命周期"],
            origin=CourseOrigin.COLD_START,
        )
        assert custom.origin == CourseOrigin.COLD_START
        assert custom.ceiling_mode == CeilingMode.FULL

        store.initialize_cold_start(
            user=_make_user(),
            courses=[custom],
            force=True,
            today="2026-12-12",
        )
        assert [c.course_id for c in store.list_courses()] == [custom.course_id]
        assert len(store.read_changelog()) == 1


# ---------------------------------------------------------------------------
# 2. Data Directory Resolution & Atomic Writes
# ---------------------------------------------------------------------------


class TestDataDirAndAtomicWrites:
    def test_resolve_data_dir_precedence(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        env_dir = tmp_path / "from_env"
        explicit_dir = tmp_path / "from_arg"

        monkeypatch.setenv(ENV_KNOWTREE_HOME, str(env_dir))
        assert resolve_data_dir(explicit_dir) == explicit_dir
        assert resolve_data_dir(None) == env_dir

        monkeypatch.delenv(ENV_KNOWTREE_HOME, raising=False)
        assert resolve_data_dir(None) == DEFAULT_DATA_DIR

    def test_atomic_write_cleans_temp_files_and_preserves_existing_on_failure(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        target = tmp_path / "trees" / "cs_os.json"
        atomic_write_json(target, {"version": 1, "name": "操作系统"})
        assert json.loads(target.read_text(encoding="utf-8")) == {
            "version": 1,
            "name": "操作系统",
        }
        assert list(target.parent.glob("*.tmp")) == []

        def _boom(src: object, dst: object) -> None:
            raise OSError("simulated power loss")

        monkeypatch.setattr("os.replace", _boom)
        with pytest.raises(OSError, match="simulated power loss"):
            atomic_write_json(target, {"version": 2})

        assert json.loads(target.read_text(encoding="utf-8")) == {
            "version": 1,
            "name": "操作系统",
        }
        assert list(target.parent.glob("*.tmp")) == []

    def test_load_config_raises_when_uninitialized(self, tmp_path: Path) -> None:
        store = KnowTreeStore(tmp_path)
        assert store.is_initialized() is False
        with pytest.raises(ConfigNotFoundError):
            store.load_config()


# ---------------------------------------------------------------------------
# 3. Dynamic 6-Level Path Growth, Chinese/ID Matching & Promotion
# ---------------------------------------------------------------------------


class TestDynamicPathGrowthAndMatching:
    def test_dynamic_six_level_path_growth_and_aggregation_consistency(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)

        outcome = store.update_node(
            "操作系统/并发与同步/锁/条件变量/lost wakeup",
            Signal.UNFAMILIAR,
            note="混淆虚假唤醒与丢失唤醒",
            today="2026-12-11",
            now_iso="2026-12-11T20:15:00+08:00",
        )
        assert outcome.resolved_path == "操作系统/并发与同步/锁/条件变量/lost wakeup"
        assert outcome.redirected_from is None
        assert outcome.transition.created_node is True
        assert outcome.transition.after == 20

        reloaded = store.load_course("cs_os")
        conc = next(m for m in reloaded.modules if m.name == "并发与同步")
        assert conc.computed_mastery == 20

        l4_lock = conc.children[0]
        assert isinstance(l4_lock, GroupNode)
        assert l4_lock.computed_mastery == 20
        l5_cv = l4_lock.children[0]
        assert isinstance(l5_cv, GroupNode)
        l6_leaf = l5_cv.children[0]
        assert isinstance(l6_leaf, LeafNode)
        assert l6_leaf.mastery == 20
        # 7 modules: 6 at 60 + 1 at 20 -> round(380 / 7) = 54
        assert reloaded.computed_mastery == 54

        deep = store.update_node(
            "操作系统/并发与同步/锁/条件变量/Linux Futex/内核等待队列",
            Signal.APPLIED,
            today="2026-12-11",
        )
        assert deep.transition.after == 70
        target = store.resolve_path(
            "操作系统/并发与同步/锁/条件变量/Linux Futex/内核等待队列"
        )
        assert target.node_kind == "leaf"
        assert isinstance(target.node, LeafNode)
        assert target.node.mastery == 70

        reloaded2 = store.load_course("cs_os")
        conc2 = next(m for m in reloaded2.modules if m.name == "并发与同步")
        l4_lock2 = conc2.children[0]
        assert isinstance(l4_lock2, GroupNode)
        assert l4_lock2.computed_mastery == 45
        assert conc2.computed_mastery == 45

    def test_missing_l3_module_rejected_by_default_and_allowed_with_flag(
        self,
        tmp_path: Path,
    ) -> None:
        from knowtree.core.models import ERR_MODULE_NOT_FOUND
        from knowtree.core.storage import CourseModuleNotFoundError

        store = _init_os_store(tmp_path, os_rating=30)
        with pytest.raises(CourseModuleNotFoundError) as exc_info:
            store.update_node(
                "操作系统/虚拟化与容器/Namespace",
                Signal.APPLIED,
                today="2026-12-11",
            )
        assert exc_info.value.code == ERR_MODULE_NOT_FOUND
        assert "并发与同步" in exc_info.value.details["available_modules"]
        assert exc_info.value.details["requested_module"] == "虚拟化与容器"

        # Batch pre-validation: a bad L3 in event #2 must NOT leave event #1 half-applied on disk
        logs_before = store.read_changelog()
        with pytest.raises(CourseModuleNotFoundError):
            store.update_batch(
                [
                    {"path": "操作系统/并发与同步/信号量", "signal": "applied"},
                    {"path": "操作系统/不存在的模块/幽灵概念", "signal": "applied"},
                ],
                today="2026-12-11",
            )
        assert len(store.read_changelog()) == len(logs_before)
        assert (
            next(m for m in store.load_course("cs_os").modules if m.name == "并发与同步").children
            == []
        )

        # Batch true atomicity: NonLeafTargetError on event #2 leaves event #1 completely unpersisted
        store.update_node(
            "操作系统/并发与同步/锁/lost wakeup",
            Signal.APPLIED,
            today="2026-12-11",
        )
        logs_before_nl = store.read_changelog()
        with pytest.raises(NonLeafTargetError):
            store.update_batch(
                [
                    {"path": "操作系统/并发与同步/信号量", "signal": "applied"},
                    {
                        "path": "操作系统/并发与同步/锁",
                        "signal": "applied",
                        "non_leaf_policy": "reject",
                    },
                ],
                today="2026-12-11",
            )
        assert len(store.read_changelog()) == len(logs_before_nl)
        conc_names = [
            c.name
            for c in next(
                m for m in store.load_course("cs_os").modules if m.name == "并发与同步"
            ).children
        ]
        assert "信号量" not in conc_names

        # Explicitly passing allow_new_module=True creates the L3 module inheriting initial_rating
        outcome = store.update_node(
            "操作系统/虚拟化与容器/Namespace",
            Signal.APPLIED,
            allow_new_module=True,
            today="2026-12-11",
        )
        assert outcome.transition.before == 30
        assert outcome.transition.after == 40
        reloaded = store.load_course("cs_os")
        new_mod = next(m for m in reloaded.modules if m.name == "虚拟化与容器")
        assert new_mod.prior == 30
        assert new_mod.computed_mastery == 40

    def test_fullwidth_halfwidth_punctuation_matching_and_write_lock(
        self,
        tmp_path: Path,
    ) -> None:

        store = KnowTreeStore(tmp_path)
        la = build_course_from_template(find_template("线性代数"), 60)
        lcc = build_course_from_template(find_template("Learn Claude Code"), 0)
        store.initialize_cold_start(
            user=_make_user(), courses=[la, lcc], today="2026-12-11"
        )

        # ASCII parens `(SVD)` match Chinese fullwidth `（SVD）` without creating a duplicate leaf
        res = store.update_node(
            "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整   SVD",
            Signal.APPLIED,
            today="2026-12-11",
        )
        assert res.transition.created_node is False
        assert res.resolved_path == "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD"
        assert res.transition.after == 70

        # ASCII colon + space (`: `) matches Chinese fullwidth colon (`：`), and en-dash matches `-`
        store.add_course(
            discipline="大模型与系统前沿",
            name="CMU 11-768",
            initial_rating=0,
            modules=["s01 Agent Loop：智能体核心循环"],
            today="2026-12-11",
        )
        res_colon = store.update_node(
            "CMU 11–768/s01 Agent Loop: 智能体核心循环/新机制",
            Signal.APPLIED,
            today="2026-12-11",
        )
        assert res_colon.resolved_path == "CMU 11-768/s01 Agent Loop：智能体核心循环/新机制"
        assert res_colon.transition.after == 10

        # File lock was created and supports reentrant acquisition
        assert (tmp_path / ".knowtree.lock").exists()
        with store._write_lock():
            with store._write_lock():
                assert store.is_initialized() is True

    def test_chinese_id_whitespace_and_case_insensitive_matching(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)

        r1 = store.update_node(
            "  操作系统 / 并发与同步 / 锁 / lost wakeup  ",
            Signal.UNFAMILIAR,
            today="2026-12-11",
        )
        assert r1.transition.created_node is True
        assert r1.resolved_path == "操作系统/并发与同步/锁/lost wakeup"

        r2 = store.update_node(
            "cs_os / 并发与同步 / 锁 /  LOST   WAKEUP ",
            Signal.APPLIED,
            today="2026-12-12",
        )
        assert r2.transition.created_node is False
        assert r2.resolved_path == "操作系统/并发与同步/锁/lost wakeup"
        assert r2.transition.before == 20
        assert r2.transition.after == 30

        resolved = store.resolve_path("cs_os/并发与同步/锁")
        assert resolved.node_kind == "group"
        assert isinstance(resolved.node, GroupNode)
        assert len(resolved.node.children) == 1

    def test_lossless_leaf_to_group_promotion_preserves_history(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)

        r1 = store.update_node(
            "操作系统/并发与同步/锁",
            Signal.MISCONCEPTION,
            note="误以为自旋锁会让出 CPU",
            learned="自旋等待不会主动让出 CPU",
            context="操作系统课",
            today="2026-12-11",
        )
        assert r1.resolved_path == "操作系统/并发与同步/锁"
        assert r1.transition.after == 40

        r2 = store.update_node(
            "操作系统/并发与同步/锁/lost wakeup",
            Signal.APPLIED,
            today="2026-12-12",
        )
        assert r2.resolved_path == "操作系统/并发与同步/锁/lost wakeup"
        assert r2.transition.after == 70

        lock_target = store.resolve_path("操作系统/并发与同步/锁")
        assert lock_target.node_kind == "group"
        assert isinstance(lock_target.node, GroupNode)
        assert [c.name for c in lock_target.node.children] == [
            FALLBACK_LEAF_NAME,
            "lost wakeup",
        ]
        preserved_leaf = lock_target.node.children[0]
        assert isinstance(preserved_leaf, LeafNode)
        assert preserved_leaf.mastery == 40
        assert [e.content for e in preserved_leaf.misconceptions] == ["误以为自旋锁会让出 CPU"]
        assert preserved_leaf.learned_entries[0].content == "自旋等待不会主动让出 CPU"
        assert preserved_leaf.learned_entries[0].context == "操作系统课"
        assert lock_target.node.computed_mastery == 55

    def test_unmeasured_preset_l4_promotes_cleanly_without_ghost_basic_concept(
        self,
        tmp_path: Path,
    ) -> None:
        """Untouched preset L4 leaves promote to GroupNode cleanly (no ghost 基础概念);
        measured L4 leaves preserve their historical mastery in `<L4>/基础概念`.
        """
        store = KnowTreeStore(tmp_path)
        la = build_course_from_template(find_template("线性代数"), 60)
        cs336 = build_course_from_template(find_template("CS336"), 0)
        store.initialize_cold_start(user=_make_user(), courses=[la, cs336], today="2026-12-11")

        # 1. Untouched preset L4 in CS336 (evidence_count=0, no notes) -> clean promotion
        fa_l4_path = "CS336/GPU 与 TPU 硬件体系结构（GPUs & TPUs）/FlashAttention 分块矩阵乘与在线 Softmax 前向算法"
        res1 = store.update_node(
            f"{fa_l4_path}/在线 Softmax 数值重标定",
            Signal.APPLIED,
            today="2026-12-11",
        )
        assert res1.transition.created_node is True
        assert res1.transition.after == 10

        fa_group = store.resolve_path(fa_l4_path).node
        assert isinstance(fa_group, GroupNode)
        # NO ghost `基础概念` child created for an untouched preset L4
        assert [c.name for c in fa_group.children] == ["在线 Softmax 数值重标定"]
        assert fa_group.computed_mastery == 10

        # Adding a second fine-grained L5 child aggregates cleanly (unfamiliar 0 -> 10, day-2 applied on first -> 20)
        res2 = store.update_node(
            f"{fa_l4_path}/反向传播激活重计算",
            Signal.UNFAMILIAR,
            note="忘记反向阶段重算 S/P 矩阵",
            today="2026-12-11",
        )
        assert res2.transition.after == 10
        store.update_node(
            f"{fa_l4_path}/在线 Softmax 数值重标定",
            Signal.APPLIED,
            today="2026-12-12",
        )
        fa_group_after = store.resolve_path(fa_l4_path).node
        assert isinstance(fa_group_after, GroupNode)
        assert [c.name for c in fa_group_after.children] == [
            "在线 Softmax 数值重标定",
            "反向传播激活重计算",
        ]
        # Pure integer half-up mean of [20, 10] = 15
        assert fa_group_after.computed_mastery == 15

        # Targeting the promoted group directly with fallback still creates `基础概念` on demand
        res_fb = store.update_node(fa_l4_path, Signal.APPLIED, today="2026-12-11")
        assert res_fb.resolved_path == f"{fa_l4_path}/{FALLBACK_LEAF_NAME}"
        fa_group_fb = store.resolve_path(fa_l4_path).node
        assert isinstance(fa_group_fb, GroupNode)
        assert [c.name for c in fa_group_fb.children] == [
            "在线 Softmax 数值重标定",
            "反向传播激活重计算",
            FALLBACK_LEAF_NAME,
        ]

        # 2. Measured L4 in Linear Algebra (manual set with history) -> preserves history in `基础概念`
        svd_l4_path = "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD"
        store.set_node(svd_l4_path, value=90, note="熟悉几何意义", today="2026-12-11")
        store.update_node(
            f"{svd_l4_path}/截断 SVD 低秩近似误差界",
            Signal.UNFAMILIAR,
            note="忘记 Frobenius 范数下的误差表达式",
            today="2026-12-12",
        )
        svd_group = store.resolve_path(svd_l4_path).node
        assert isinstance(svd_group, GroupNode)
        assert [c.name for c in svd_group.children] == [
            FALLBACK_LEAF_NAME,
            "截断 SVD 低秩近似误差界",
        ]
        preserved = svd_group.children[0]
        assert isinstance(preserved, LeafNode)
        assert preserved.mastery == 90
        assert preserved.evidence_count == 1
        assert preserved.is_measured is True
        # Pure integer half-up mean of [90, 20] = 55
        assert svd_group.computed_mastery == 55


# ---------------------------------------------------------------------------
# 4. Non-Leaf Protection Policy (`fallback` vs `reject`)
# ---------------------------------------------------------------------------


class TestNonLeafProtectionPolicy:
    def test_fallback_redirects_group_target_to_basic_concepts_without_data_loss(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)
        store.update_node(
            "操作系统/并发与同步/锁/lost wakeup",
            Signal.UNFAMILIAR,
            note="丢失唤醒细节",
            today="2026-12-11",
        )

        res = store.update_node(
            "操作系统/并发与同步/锁",
            Signal.UNFAMILIAR,
            note="锁的基础语义不清晰",
            today="2026-12-11",
            now_iso="2026-12-11T20:20:00+08:00",
        )
        assert res.requested_path == "操作系统/并发与同步/锁"
        assert res.resolved_path == "操作系统/并发与同步/锁/基础概念"
        assert res.redirected_from == "操作系统/并发与同步/锁"
        assert res.transition.created_node is True
        assert res.transition.after == 20

        lock = store.resolve_path("操作系统/并发与同步/锁").node
        assert isinstance(lock, GroupNode)
        assert [c.name for c in lock.children] == ["lost wakeup", FALLBACK_LEAF_NAME]

        res2 = store.update_node(
            "操作系统/并发与同步/锁",
            Signal.APPLIED,
            today="2026-12-12",
        )
        assert res2.transition.created_node is False
        assert res2.transition.after == 30

    def test_reject_policy_raises_err_non_leaf_target_and_does_not_mutate_disk(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)
        store.update_node(
            "操作系统/并发与同步/锁/lost wakeup",
            Signal.UNFAMILIAR,
            today="2026-12-11",
        )
        before_json = store.course_path("cs_os").read_text(encoding="utf-8")
        before_log_count = len(store.read_changelog())

        with pytest.raises(NonLeafTargetError) as exc_info:
            store.update_node(
                "操作系统/并发与同步/锁",
                Signal.APPLIED,
                non_leaf_policy=NonLeafPolicy.REJECT,
                today="2026-12-12",
            )

        err = exc_info.value
        assert err.code == ERR_NON_LEAF_TARGET
        assert err.details["children"] == ["lost wakeup"]
        assert store.course_path("cs_os").read_text(encoding="utf-8") == before_json
        assert len(store.read_changelog()) == before_log_count

    def test_module_level_l3_target_is_always_rejected_and_l4_group_supports_fallback(
        self, tmp_path: Path
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)

        # 2-segment L3 module path is rejected under both reject and fallback policies
        for policy in (NonLeafPolicy.REJECT, NonLeafPolicy.FALLBACK):
            with pytest.raises(NonLeafTargetError) as exc_info:
                store.update_node(
                    "操作系统/并发与同步",
                    Signal.APPLIED,
                    non_leaf_policy=policy,
                    today="2026-12-11",
                )
            assert exc_info.value.code == ERR_NON_LEAF_TARGET
            assert "L3 module" in str(exc_info.value)

        with pytest.raises(NonLeafTargetError) as exc_set:
            store.set_node(
                "操作系统/并发与同步",
                value=80,
                note="用户手动纠偏",
                today="2026-12-11",
            )
        assert exc_set.value.code == ERR_NON_LEAF_TARGET
        assert store.load_course("cs_os").modules[0].children == []

        # L4+ GroupNode still supports fallback to `<L4>/基础概念` for set_node
        store.update_node(
            "操作系统/并发与同步/锁/自旋锁",
            Signal.UNFAMILIAR,
            today="2026-12-11",
        )
        res_set = store.set_node(
            "操作系统/并发与同步/锁",
            value=80,
            note="用户手动纠偏",
            today="2026-12-11",
        )
        assert res_set.resolved_path == "操作系统/并发与同步/锁/基础概念"
        assert res_set.redirected_from == "操作系统/并发与同步/锁"
        assert res_set.changelog_entry.source == ChangeSource.MANUAL
        assert res_set.transition.after == 80

    def test_basic_concepts_is_strictly_leaf_only_and_cannot_be_parent_or_direct_l4(
        self, tmp_path: Path
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)
        # Create a measured L4 `锁` -> promote to GroupNode with terminal leaf `锁/基础概念`
        store.update_node("操作系统/并发与同步/锁", Signal.UNFAMILIAR, today="2026-12-11")
        store.update_node(
            "操作系统/并发与同步/锁/自旋锁", Signal.UNFAMILIAR, today="2026-12-11"
        )
        before_json = store.course_path("cs_os").read_text(encoding="utf-8")

        # Attempting to nest children under `基础概念` (or its id `basic_concepts`) is rejected
        for bad_path in (
            "操作系统/并发与同步/锁/基础概念/重入锁",
            "操作系统/并发与同步/锁/basic_concepts/重入锁",
            "操作系统/并发与同步/基础概念/重入锁",
            "操作系统/并发与同步/基础概念",
            "操作系统/并发与同步/basic_concepts",
        ):
            with pytest.raises(InvalidPathError) as exc_info:
                store.update_node(bad_path, Signal.UNFAMILIAR, today="2026-12-12")
            assert exc_info.value.code == "ERR_INVALID_PATH"
            assert "基础概念" in str(exc_info.value)

        # Suggested sibling path is included when nesting under `基础概念`
        with pytest.raises(InvalidPathError) as exc_nested:
            store.set_node(
                "操作系统/并发与同步/锁/基础概念/重入锁", 30, today="2026-12-12"
            )
        assert "操作系统/并发与同步/锁/重入锁" in str(exc_nested.value)

        # Zero mutations occurred on rejected writes; `锁/基础概念` stays a LeafNode
        assert store.course_path("cs_os").read_text(encoding="utf-8") == before_json
        conc_mod = next(
            m for m in store.load_course("cs_os").modules if m.name == "并发与同步"
        )
        lock_group = next(c for c in conc_mod.children if c.name == "锁")
        assert isinstance(lock_group, GroupNode)
        basic_leaf = next(c for c in lock_group.children if c.name == "基础概念")
        assert isinstance(basic_leaf, LeafNode)

        # Direct update on terminal leaf `锁/基础概念` and sibling `锁/重入锁` both work cleanly
        direct = store.update_node(
            "操作系统/并发与同步/锁/基础概念", Signal.APPLIED, today="2026-12-12"
        )
        sibling = store.update_node(
            "操作系统/并发与同步/锁/重入锁", Signal.UNFAMILIAR, today="2026-12-12"
        )
        assert direct.resolved_path == "操作系统/并发与同步/锁/基础概念"
        assert sibling.resolved_path == "操作系统/并发与同步/锁/重入锁"


# ---------------------------------------------------------------------------
# 5. Changelog Reading, Date Filtering, Batch Updates, Search & Errors
# ---------------------------------------------------------------------------


class TestChangelogSearchAndEdgeCases:
    def test_write_outcome_records_only_nodes_created_by_the_mutation(self, tmp_path: Path) -> None:
        store = KnowTreeStore(tmp_path / "data")
        course = build_custom_course(
            course_id="created_paths", discipline="工程", name="创建路径课程",
            initial_rating=0,
            modules=[{"id": "core", "name": "核心模块", "concepts": ["原有父概念"]}],
            origin=CourseOrigin.ADDED,
        )
        store.initialize_cold_start(
            user=UserProfile(education="研究生", major="计算机"),
            courses=[course], today="2026-12-14",
        )

        expanded = store.update_node(
            "创建路径课程/新模块/新分组/新概念", Signal.UNFAMILIAR,
            allow_new_module=True, today="2026-12-14",
        ).changelog_entry
        assert expanded.created_module is True
        assert expanded.created_paths == [
            "创建路径课程/新模块",
            "创建路径课程/新模块/新分组",
            "创建路径课程/新模块/新分组/新概念",
        ]

        store.update_node("创建路径课程/核心模块/原有父概念", Signal.APPLIED,
                          today="2026-12-14")
        promoted = store.update_node(
            "创建路径课程/核心模块/原有父概念/新增子概念",
            Signal.UNFAMILIAR, today="2026-12-14",
        ).changelog_entry
        assert promoted.created_module is False
        assert promoted.created_paths == [
            "创建路径课程/核心模块/原有父概念/新增子概念",
        ]
        assert all(not path.endswith("/基础概念") for path in promoted.created_paths)

    def test_other_knowledge_category_alias_and_l1_rejection(self, tmp_path: Path) -> None:
        store = KnowTreeStore(tmp_path / "data")
        store.initialize_cold_start(
            user=UserProfile(education="研究生", major="计算机"), courses=[],
            today="2026-12-13",
        )
        # Writing directly to L1 "其他知识" is rejected with a hint listing all 11 L2 categories
        with pytest.raises(CourseNotFoundError) as exc_info:
            store.update_node("其他知识/语言运行时/REPL", Signal.UNFAMILIAR, today="2026-12-13")
        assert exc_info.value.details["available_other_knowledge_courses"] == list(
            OTHER_KNOWLEDGE_COURSE_NAMES
        )

        outcome = store.update_node("CS/语言运行时/REPL", Signal.UNFAMILIAR,
                                    today="2026-12-13")
        assert outcome.course.course_id == "other_cs"
        assert outcome.course.discipline == "其他知识"
        assert outcome.resolved_path == "计算机/语言运行时/REPL"
        assert store.resolve_path("Computer Science/语言运行时/REPL").node.name == "REPL"
        assert store.find_course("CS").course_id == "other_cs"
        init = next(entry for entry in store.read_changelog() if entry.source == ChangeSource.INIT)
        assert init.course_mastery_after == 0

    def test_changelog_parsing_date_filters_and_aggregation_consistency(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)
        store.add_course(
            discipline="前沿科研专题",
            name="大模型架构",
            initial_rating=30,
            modules=["注意力机制"],
            course_id="topic_llm_arch",
            today="2026-12-10",
        )

        store.update_node("操作系统/并发与同步/信号量", Signal.APPLIED, today="2026-12-11")
        store.update_node(
            "大模型架构/注意力机制/KV Cache",
            Signal.MISCONCEPTION,
            note="误以为 KV Cache 存 Query",
            today="2026-12-12",
        )
        store.update_node("操作系统/并发与同步/信号量", Signal.APPLIED, today="2026-12-13")

        dec12 = store.read_changelog(on_date="2026-12-12")
        assert len(dec12) == 1
        assert dec12[0].resolved_path == "大模型架构/注意力机制/KV Cache"

        os_entries = store.read_changelog(course_id="cs_os")
        assert len(os_entries) == 3

        mid_entries = store.read_changelog(
            start_date=date(2026, 12, 11),
            end_date=date(2026, 12, 12),
        )
        assert [e.date for e in mid_entries] == ["2026-12-11", "2026-12-11", "2026-12-12"]

        recent = store.read_changelog(days=2, today="2026-12-13")
        assert [e.date for e in recent] == ["2026-12-12", "2026-12-13"]

        os_course = store.load_course("cs_os")
        conc = next(m for m in os_course.modules if m.name == "并发与同步")
        assert conc.computed_mastery == 80
        assert os_entries[-1].course_mastery_after == os_course.computed_mastery

    def test_update_batch_and_cross_course_search(self, tmp_path: Path) -> None:
        store = _init_os_store(tmp_path, os_rating=60)
        outcomes = store.update_batch(
            [
                {
                    "path": "操作系统/并发与同步/锁/lost wakeup",
                    "signal": "misconception",
                    "note": "混淆条件变量虚假唤醒",
                    "learned": "虚假唤醒需要在循环中重新检查谓词",
                    "context": "OSTEP",
                },
                {"path": "操作系统/并发与同步/锁/lost wakeup", "signal": "applied"},
                {"path": "操作系统/并发与同步/锁/lost wakeup", "signal": "applied"},
            ],
            today="2026-12-11",
        )
        assert [o.transition.after for o in outcomes] == [40, 50, 50]
        assert outcomes[2].transition.status == UpdateStatus.SKIPPED
        assert outcomes[2].transition.skip_reason == SkipReason.DAILY_CAP_REACHED

        assert len(search_nodes(store.list_courses(), "wakeup")) == 1
        assert search_nodes(store.list_courses(), "虚假唤醒")[0].matched_in == "misconception"
        saved = store.load_course("cs_os")
        leaf = next(
            leaf for module in saved.modules for leaf in collect_leaves(module.children)
            if leaf.name == "lost wakeup"
        )
        assert [e.content for e in leaf.misconceptions] == ["混淆条件变量虚假唤醒"]
        assert leaf.learned_entries[0].context == "OSTEP"
        assert store.read_changelog(course_id="cs_os")[1].learned == "虚假唤醒需要在循环中重新检查谓词"
        assert search_nodes(store.list_courses(), "OSTEP")[0].matched_in == "context"
        assert search_nodes(store.list_courses(), "重新检查谓词")[0].matched_in == "learned"

        # Insight persisted via update_node, searchable, and preserved across L4->L5 promotion
        store.update_node(
            "操作系统/并发与同步/自旋锁与互斥锁",
            Signal.APPLIED,
            insight="自旋 vs 休眠本质是延迟与 CPU 占用的权衡",
            today="2026-12-12",
            now_iso="2026-12-12T10:00:00+08:00",
        )
        assert search_nodes(store.list_courses(), "延迟与 CPU 占用")[0].matched_in == "insight"
        assert store.read_changelog(course_id="cs_os")[-1].insight == "自旋 vs 休眠本质是延迟与 CPU 占用的权衡"
        store.update_node(
            "操作系统/并发与同步/自旋锁与互斥锁/退避策略",
            Signal.APPLIED,
            today="2026-12-12",
        )
        promoted = store.resolve_path("操作系统/并发与同步/自旋锁与互斥锁").node
        assert isinstance(promoted, GroupNode)
        basic = promoted.children[0]
        assert isinstance(basic, LeafNode)
        assert [e.to_dict() for e in basic.insights] == [
            {"at": "2026-12-12 10:00", "content": "自旋 vs 休眠本质是延迟与 CPU 占用的权衡"}
        ]

    def test_multi_keyword_search_ranks_joint_matches_and_spreads_courses(self, tmp_path: Path) -> None:
        store = _init_os_store(tmp_path, os_rating=60)
        store.add_course(
            course_id="os_extra", discipline="工程", name="并发工程",
            initial_rating=0, modules=[{"id": "mod", "name": "并发", "concepts": ["幂等性", "compaction"]}],
            today="2026-12-11",
        )
        store.update_node("操作系统/并发与同步/上下文压缩 compaction", Signal.UNFAMILIAR,
                          today="2026-12-11")
        hits = search_nodes(store.list_courses(), ["上下文压缩", "compaction"])
        assert any(hit.course_id == "cs_os" and hit.match_count == 2 for hit in hits)
        assert any(hit.course_id == "os_extra" for hit in hits)
        assert search_nodes(store.list_courses(), ["  ", "\t"]) == []

    def test_other_knowledge_category_creates_l3_modules_on_demand(self, tmp_path: Path) -> None:
        store = _init_os_store(tmp_path, os_rating=60)
        assert "other_cs" not in {course.course_id for course in store.list_courses()}
        outcome = store.update_node(
            "计算机/编程语言与运行时/REPL", Signal.UNFAMILIAR,
            today="2026-12-11",
        )
        assert outcome.resolved_path == "计算机/编程语言与运行时/REPL"
        inbox = store.load_course("other_cs")
        assert inbox.discipline == "其他知识"
        assert [module.name for module in inbox.modules] == ["编程语言与运行时"]
        assert inbox.modules[0].children[0].name == "REPL"
        assert not any("REPL" in hit.path for hit in search_nodes(store.list_courses(), "REPL")
                       if hit.course_id == "cs_os")

    def test_update_batch_handles_multiple_other_knowledge_categories_and_aliases(self, tmp_path: Path) -> None:
        store = KnowTreeStore(tmp_path / "data")
        outcomes = store.update_batch([
            {"path": "计算机/运行时/REPL", "signal": "unfamiliar"},
            {"path": "CS/网络基础/POSIX 信号", "signal": "applied"},
            {"path": "数学/概率论/贝叶斯定理", "signal": "unfamiliar"},
        ], today="2026-12-13")
        assert len(outcomes) == 3
        cs_course = store.load_course("other_cs")
        math_course = store.load_course("other_math")
        assert [module.name for module in cs_course.modules] == ["运行时", "网络基础"]
        assert [module.name for module in math_course.modules] == ["概率论"]
        assert sum(e.course_id == "other_cs" and e.source == ChangeSource.INIT
                   for e in store.read_changelog()) == 1
        assert sum(e.course_id == "other_math" and e.source == ChangeSource.INIT
                   for e in store.read_changelog()) == 1

    def test_nested_basic_concepts_group_is_rejected_as_corrupt_tree(self, tmp_path: Path) -> None:
        store = _init_os_store(tmp_path)
        store.update_node(
            "操作系统/并发与同步/锁/子机制", Signal.UNFAMILIAR,
            today="2026-12-11",
        )
        course = store.load_course("cs_os")
        module = next(m for m in course.modules if m.name == "并发与同步")
        anchor = next(n for n in module.children if isinstance(n, GroupNode) and n.name == "锁")
        anchor.children.append(GroupNode("basic_concepts", "基础概念", children=[]))
        store.save_course(course)
        with pytest.raises(InvalidPathError, match="终端叶子"):
            store.update_node(
                "操作系统/并发与同步/锁", Signal.UNFAMILIAR,
                today="2026-12-12",
            )

    def test_failed_other_knowledge_batch_leaves_no_disk_artifacts(self, tmp_path: Path) -> None:
        store = KnowTreeStore(tmp_path / "fresh")
        with pytest.raises(CourseNotFoundError):
            store.update_batch([
                {"path": "计算机/编程语言与运行时/REPL", "signal": "unfamiliar"},
                {"path": "不存在的课程/模块/另一个", "signal": "applied"},
            ], today="2026-12-13")
        assert not store.course_path("other_cs").exists()
        assert not store.changelog_path.exists()
        assert not store.config_path.exists()

    def test_invalid_paths_and_missing_targets_raise_clear_errors(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path)
        for bad in ("", "   ", "/", "操作系统//并发与同步"):
            with pytest.raises(InvalidPathError):
                parse_path(bad)
        with pytest.raises(InvalidPathError):
            store.update_node("操作系统", Signal.APPLIED, today="2026-12-11")
        with pytest.raises(CourseNotFoundError):
            store.update_node("不存在的课/模块/节点", Signal.APPLIED, today="2026-12-11")
        with pytest.raises(PathNotFoundError):
            store.resolve_path("操作系统/并发与同步/不存在")

    def test_reset_interactions_restores_spec_and_tree_while_keeping_init_graph(
        self,
        tmp_path: Path,
    ) -> None:
        store = KnowTreeStore(tmp_path / "data")
        spec_dir = tmp_path / "specs"
        spec_dir.mkdir()

        # Course 1: imported from archived curriculum spec (ebbinghaus, rating=0)
        spec_a = {
            "course_id": "course_spec",
            "discipline": "工程",
            "name": "系统专项",
            "origin": "added",
            "ceiling_mode": "ebbinghaus",
            "initial_rating": 0,
            "sources": ["https://example.edu/spec"],
            "modules": [
                {"id": "ctx", "name": "上下文管理", "concepts": ["上下文压缩", "前缀缓存"]},
            ],
        }
        (spec_dir / "course_spec.json").write_text(
            json.dumps(spec_a, ensure_ascii=False), encoding="utf-8"
        )
        # Course 2: built-in style without archived spec (cold_start, rating=60)
        course_b = build_custom_course(
            course_id="course_plain",
            discipline="数学",
            name="基础数学",
            initial_rating=60,
            modules=[{"id": "linalg", "name": "矩阵", "concepts": ["SVD", "特征值"]}],
            origin=CourseOrigin.COLD_START,
            ceiling_mode=CeilingMode.FULL,
        )
        # Course 3: untouched course should remain unchanged
        course_c = build_custom_course(
            course_id="course_clean",
            discipline="基础",
            name="干净课程",
            initial_rating=30,
            modules=[{"id": "m1", "name": "模块一", "concepts": ["概念一"]}],
            origin=CourseOrigin.COLD_START,
            ceiling_mode=CeilingMode.FULL,
        )
        course_empty_module = build_custom_course(
            course_id="course_empty_module", discipline="工程", name="空模块课程",
            initial_rating=30, modules=[{"id": "empty", "name": "初始空模块"}],
            origin=CourseOrigin.ADDED,
        )
        store.initialize_cold_start(
            user=UserProfile(education="研究生", major="计算机", focus_topics=["系统"]),
            courses=[course_b, course_c, course_empty_module],
            today="2026-12-10",
        )
        store.import_course_spec(spec_a, today="2026-12-10")

        # Simulate rich user/agent interactions across courses + general inbox
        store.update_node(
            "系统专项/上下文管理/上下文压缩",
            Signal.UNFAMILIAR,
            note="初学压缩",
            today="2026-12-11",
        )
        store.update_node(
            "系统专项/上下文管理/上下文压缩/REPL 变量外部输入",
            Signal.UNFAMILIAR,
            note="动态展开的 L5 子概念",
            today="2026-12-11",
        )
        store.update_node(
            "系统专项/临时扩模块/交互新概念",
            Signal.UNFAMILIAR,
            allow_new_module=True,
            today="2026-12-11",
        )
        store.update_node(
            "基础数学/矩阵/SVD",
            Signal.MISCONCEPTION,
            note="奇异值误解",
            today="2026-12-11",
        )
        store.update_node(
            "基础数学/矩阵/SVD/右奇异向量",
            Signal.UNFAMILIAR,
            today="2026-12-11",
        )
        store.update_node(
            "基础数学/矩阵/动态新增L4",
            Signal.UNFAMILIAR,
            today="2026-12-11",
        )
        store.update_node(
            "基础数学/矩阵/新建父组/新建子概念",
            Signal.UNFAMILIAR,
            today="2026-12-11",
        )
        store.update_node("基础数学/矩阵/交互新父组/首个概念", Signal.UNFAMILIAR,
                          today="2026-12-11")
        store.update_node("基础数学/矩阵/交互新父组", Signal.UNFAMILIAR,
                          today="2026-12-11")
        store.update_node("空模块课程/初始空模块/交互后新增", Signal.UNFAMILIAR,
                          today="2026-12-11")
        store.update_node(
            "基础数学/临时新模块/新模块概念",
            Signal.UNFAMILIAR,
            allow_new_module=True,
            today="2026-12-11",
        )
        store.set_node("基础数学/矩阵/特征值", 90, today="2026-12-11")
        store.update_node(
            "计算机/编程语言与运行时/REPL",
            Signal.UNFAMILIAR,
            today="2026-12-11",
        )

        # Dry-run leaves disk untouched
        dry = reset_interactions(store, spec_dirs=[spec_dir], dry_run=True)
        assert dry["changed"] is True
        assert {c["course_id"] for c in dry["courses_reset"]} == {
            "course_spec", "course_plain", "course_empty_module"
        }
        assert dry["courses_unchanged"] == ["干净课程"]
        assert [c["course_id"] for c in dry["reset_other_courses"]] == ["other_cs"]
        assert dry["changelog_kept"] == 5
        assert dry["changelog_removed"] >= 8
        assert store.course_path("other_cs").exists()

        # Execute actual reset
        done = reset_interactions(store, spec_dirs=[spec_dir], dry_run=False)
        assert done["changed"] is True
        assert store.course_path("other_cs").exists()
        assert store.load_course("other_cs").modules == []
        assert store.load_config().user.major == "计算机"

        # Course 1 (spec restore): back to 1 module, 2 pristine leaves, mastery=0
        reloaded_a = store.load_course("course_spec")
        assert len(reloaded_a.modules) == 1
        assert [c.name for c in reloaded_a.modules[0].children] == ["上下文压缩", "前缀缓存"]
        assert all(isinstance(c, LeafNode) and c.evidence_count == 0 and c.mastery == 0 and not c.misconceptions
                   for c in reloaded_a.modules[0].children)
        assert reloaded_a.computed_mastery == 0

        # Course 2 (tree reset without spec): promoted SVD demoted back to leaf, 动态新增L4 removed
        reloaded_b = store.load_course("course_plain")
        assert [c.name for c in reloaded_b.modules[0].children] == ["SVD", "特征值"]
        assert len(reloaded_b.modules) == 1
        assert all(isinstance(c, LeafNode) and c.evidence_count == 0 and c.mastery == 60 and not c.misconceptions
                   for c in reloaded_b.modules[0].children)
        assert reloaded_b.computed_mastery == 60

        # New groups plus their fallback nodes are removed; the original empty module survives.
        empty_module_course = store.load_course("course_empty_module")
        assert [module.name for module in empty_module_course.modules] == ["初始空模块"]
        assert empty_module_course.modules[0].children == []

        # Changelog keeps only original INIT entries, including Other Knowledge category.
        entries = store.read_changelog()
        assert len(entries) == 5
        assert all(e.source == ChangeSource.INIT for e in entries)
        assert sum(e.course_id == "other_cs" for e in entries) == 1

        # Running reset again is an idempotent no-op
        second = reset_interactions(store, spec_dirs=[spec_dir], dry_run=True)
        assert second["changed"] is False

    def test_reset_interactions_ignores_mismatched_archived_spec(self, tmp_path: Path) -> None:
        store = KnowTreeStore(tmp_path / "data")
        spec_dir = tmp_path / "specs"
        spec_dir.mkdir()
        # Write a different spec sharing the same course_id
        (spec_dir / "cs_demo.json").write_text(
            json.dumps({
                "course_id": "cs_demo",
                "discipline": "工程",
                "name": "示例课",
                "modules": [
                    {"id": "totally_different_mod", "name": "完全不同模块", "concepts": ["A", "B"]},
                ],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        course = build_custom_course(
            course_id="cs_demo",
            discipline="工程",
            name="示例课",
            initial_rating=30,
            modules=[{"id": "original_mod", "name": "原模块", "concepts": ["原概念"]}],
            origin=CourseOrigin.COLD_START,
            ceiling_mode=CeilingMode.FULL,
        )
        store.initialize_cold_start(
            user=UserProfile(education="本科", major="计算机"),
            courses=[course],
            today="2026-12-10",
        )
        store.update_node("示例课/原模块/原概念", Signal.APPLIED, today="2026-12-11")

        result = reset_interactions(store, spec_dirs=[spec_dir], dry_run=False)
        assert result["courses_reset"][0]["restore_source"] == "tree_reset"
        reloaded = store.load_course("cs_demo")
        assert [m.id for m in reloaded.modules] == ["original_mod"]
        assert [c.name for c in reloaded.modules[0].children] == ["原概念"]
        assert reloaded.computed_mastery == 30
