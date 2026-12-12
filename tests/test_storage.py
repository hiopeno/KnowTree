"""Comprehensive unit tests for KnowTree Phase 2 (storage.py & templates.py).

Covers Chapter 2, Chapter 3, Chapter 7, and Chapter 8 (Phase 2) acceptance
criteria from PROJECT_DEV_PLAN.md.
"""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path

import pytest

from knowtree.models import (
    CeilingMode,
    ChangeSource,
    CourseOrigin,
    ERR_NON_LEAF_TARGET,
    FALLBACK_LEAF_NAME,
    GroupNode,
    LeafNode,
    NonLeafPolicy,
    ScoringConfig,
    Signal,
    SkipReason,
    UpdateStatus,
    UserProfile,
)
from knowtree.storage import (
    AlreadyInitializedError,
    ConfigNotFoundError,
    CourseAlreadyExistsError,
    CourseNotFoundError,
    ENV_KNOWTREE_HOME,
    InvalidPathError,
    KnowTreeStore,
    NonLeafTargetError,
    PathNotFoundError,
    atomic_write_json,
    parse_path,
    resolve_data_dir,
)
from knowtree.templates import (
    ALL_BUILTIN_TEMPLATES,
    CS_FOUNDATION_TEMPLATES,
    FRONTIER_TOPIC_TEMPLATES,
    build_cold_start_course,
    build_cold_start_courses,
    build_custom_course,
    find_template,
    get_major_templates,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_user() -> UserProfile:
    return UserProfile(
        education="研究生一年级",
        major="计算机科学与技术",
        focus_topics=["大模型架构", "Agent Harness"],
    )


def _init_os_store(
    tmp_path: Path,
    *,
    os_rating: int = 60,
    prior_weight: int = 3,
) -> KnowTreeStore:
    store = KnowTreeStore(tmp_path)
    os_tpl = find_template("cs_os")
    assert os_tpl is not None
    os_course = build_cold_start_course(os_tpl, os_rating)
    store.initialize_cold_start(
        user=_make_user(),
        courses=[os_course],
        scoring=ScoringConfig(prior_weight=prior_weight),
        today="2026-12-11",
        now_iso="2026-12-11T12:00:00+08:00",
    )
    return store


# ---------------------------------------------------------------------------
# 1. Built-in Templates & Cold-Start Course Generation
# ---------------------------------------------------------------------------


class TestTemplatesAndColdStart:
    def test_builtin_cs_and_frontier_templates_completeness(self) -> None:
        assert len(CS_FOUNDATION_TEMPLATES) == 15
        assert len(FRONTIER_TOPIC_TEMPLATES) == 3
        assert len(ALL_BUILTIN_TEMPLATES) == 18

        # Every template has 6..10 unique L3 modules
        course_ids: set[str] = set()
        for tpl in ALL_BUILTIN_TEMPLATES:
            assert tpl.course_id not in course_ids
            course_ids.add(tpl.course_id)
            assert 6 <= len(tpl.modules) <= 10
            mod_ids = [mid for mid, _ in tpl.modules]
            assert len(mod_ids) == len(set(mod_ids))

        # Required key course IDs from Section 2.1 & Chapter 7
        for cid in ("cs_os", "cs_ds", "math_linear_algebra", "topic_llm_agents"):
            assert find_template(cid) is not None

        # Lookup by Chinese name, English alias, and case-insensitive ID
        assert find_template("操作系统").course_id == "cs_os"  # type: ignore[union-attr]
        assert find_template("CS_OS").course_id == "cs_os"  # type: ignore[union-attr]
        assert find_template("Agent Harness").course_id == "topic_llm_agents"  # type: ignore[union-attr]
        assert find_template("大模型架构（LLM Architecture）").course_id == "topic_llm_arch"  # type: ignore[union-attr]

    def test_get_major_templates_cs_vs_other_major(self) -> None:
        cs_list = get_major_templates(
            "计算机科学与技术",
            focus_topics=["大模型架构", "Agent Harness"],
        )
        cs_ids = [t.course_id for t in cs_list]
        assert "cs_os" in cs_ids
        assert "ai_dl" in cs_ids
        assert "topic_llm_arch" in cs_ids
        assert "topic_llm_agents" in cs_ids
        assert len(cs_ids) == 17

        other_list = get_major_templates("历史学")
        assert len(other_list) == 4
        assert all(not t.course_id.startswith("cs_") for t in other_list)

    def test_cold_start_batch_rating_and_ceiling_100_inheritance(
        self,
        tmp_path: Path,
    ) -> None:
        courses = build_cold_start_courses(
            {
                "操作系统": "熟悉",
                "数据结构与算法": 90,
                "大模型架构": "略有印象",
            }
        )
        assert len(courses) == 3

        store = KnowTreeStore(tmp_path)
        store.initialize_cold_start(
            user=_make_user(),
            courses=courses,
            today="2026-12-11",
            now_iso="2026-12-11T12:00:00+08:00",
        )

        # Verify all cold-start courses have origin=cold_start, ceiling_mode=full, uniform module prior
        os_loaded = store.load_course("cs_os")
        assert os_loaded.origin == CourseOrigin.COLD_START
        assert os_loaded.ceiling_mode == CeilingMode.FULL
        assert os_loaded.initial_rating == 60
        assert os_loaded.computed_mastery == 60
        assert all(m.prior == 60 and m.computed_mastery == 60 for m in os_loaded.modules)

        # Dynamically grown leaf under cold-start course inherits ceiling=100, stage=10
        outcome = store.update_node(
            "操作系统/并发与同步/锁/lost wakeup",
            Signal.UNFAMILIAR,
            note="询问条件变量为何会丢失唤醒",
            today="2026-12-11",
            now_iso="2026-12-11T20:15:00+08:00",
        )
        assert outcome.transition.created_node is True
        assert outcome.transition.before == 60
        assert outcome.transition.after == 20
        assert outcome.transition.ceiling_after == 100
        assert outcome.transition.stage_after == 10

        # Subsequent applied next day increases without A2 cooldown block
        outcome2 = store.update_node(
            "操作系统/并发与同步/锁/lost wakeup",
            Signal.APPLIED,
            today="2026-12-12",
        )
        assert outcome2.transition.status == UpdateStatus.APPLIED
        assert outcome2.transition.after == 30
        assert outcome2.transition.ceiling_after == 100

    def test_add_course_defaults_to_a2_and_inherits_a2_ceiling(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path)
        added = store.add_course(
            discipline="前沿科研专题",
            name="强化学习前沿",
            initial_rating="没有印象",
            modules=["PPO", "GRPO", "Reward Modeling"],
            today="2026-12-11",
        )
        assert added.origin == CourseOrigin.ADDED
        assert added.ceiling_mode == CeilingMode.A2
        assert added.initial_rating == 0
        assert all(m.prior == 0 for m in added.modules)

        # Day 0 applied -> 0 -> 10 (ceiling 10, stage 1)
        r0 = store.update_node(
            "强化学习前沿/GRPO/组内相对优势",
            Signal.APPLIED,
            today="2026-12-11",
        )
        assert r0.transition.after == 10
        assert r0.transition.ceiling_after == 10
        assert r0.transition.stage_after == 1

        # Day 1 applied -> 10 -> 20 (stage 2)
        r1 = store.update_node(
            "强化学习前沿/GRPO/组内相对优势",
            Signal.APPLIED,
            today="2026-12-12",
        )
        assert r1.transition.after == 20
        assert r1.transition.ceiling_after == 20
        assert r1.transition.stage_after == 2

        # Duplicate course_id raises CourseAlreadyExistsError
        with pytest.raises(CourseAlreadyExistsError):
            store.add_course(
                discipline="前沿科研专题",
                name="强化学习前沿",
                initial_rating=0,
                modules=["PPO"],
            )

    def test_init_force_protection_and_custom_course_builder(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path)
        with pytest.raises(AlreadyInitializedError):
            store.initialize_cold_start(user=_make_user(), courses=[])

        custom = build_custom_course(
            discipline="自定义",
            name="Rust 系统编程",
            initial_rating=30,
            modules=["所有权", "生命周期"],
            origin=CourseOrigin.COLD_START,
        )
        assert custom.origin == CourseOrigin.COLD_START
        assert custom.ceiling_mode == CeilingMode.FULL

        # Force re-init replaces stale course JSONs cleanly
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
        assert resolve_data_dir(None) == Path.home() / ".knowtree"

    def test_atomic_write_cleans_temp_files_and_preserves_existing_on_failure(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        target = tmp_path / "courses" / "cs_os.json"
        atomic_write_json(target, {"version": 1, "name": "操作系统"})
        assert json.loads(target.read_text(encoding="utf-8")) == {
            "version": 1,
            "name": "操作系统",
        }
        assert list(target.parent.glob("*.tmp")) == []

        # Simulate crash during os.replace -> original file remains untouched & tmp cleaned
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
        """L1 学科 -> L2 操作系统 -> L3 并发与同步 -> L4 锁 -> L5 条件变量 -> L6 lost wakeup."""
        store = _init_os_store(tmp_path, os_rating=60, prior_weight=3)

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

        # Reload fresh from disk and verify entire 6-level hierarchy + aggregation
        reloaded = store.load_course("cs_os")
        conc = next(m for m in reloaded.modules if m.id == "concurrency")
        # 1 leaf (20) under prior=60, w0=3 -> (180 + 20) / 4 = 50
        assert conc.computed_mastery == 50

        l4_lock = conc.children[0]
        assert isinstance(l4_lock, GroupNode)
        assert l4_lock.name == "锁"
        assert l4_lock.computed_mastery == 20

        l5_cv = l4_lock.children[0]
        assert isinstance(l5_cv, GroupNode)
        assert l5_cv.name == "条件变量"
        assert l5_cv.computed_mastery == 20

        l6_leaf = l5_cv.children[0]
        assert isinstance(l6_leaf, LeafNode)
        assert l6_leaf.name == "lost wakeup"
        assert l6_leaf.mastery == 20
        assert l6_leaf.ceiling == 100
        assert l6_leaf.stage == 10

        # 7 modules: 6 at 60 + 1 at 50 -> round((360 + 50) / 7) = round(410 / 7) = 59
        assert reloaded.computed_mastery == 59
        assert outcome.course_mastery_after == 59

        # Even deeper 7-level path (6 slash segments) works seamlessly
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

        # Re-check reloaded L4/L5/L3 aggregation:
        # Leaves under `条件变量`: [20, 70] -> mean = 45
        reloaded2 = store.load_course("cs_os")
        conc2 = next(m for m in reloaded2.modules if m.id == "concurrency")
        l4_lock2 = conc2.children[0]
        assert isinstance(l4_lock2, GroupNode)
        assert l4_lock2.computed_mastery == 45
        # L3: (3*60 + 20 + 70) / 5 = 270 / 5 = 54
        assert conc2.computed_mastery == 54

    def test_missing_l3_module_auto_created_inheriting_course_initial_rating(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=30)
        outcome = store.update_node(
            "操作系统/虚拟化与容器/Namespace",
            Signal.APPLIED,
            today="2026-12-11",
        )
        assert outcome.transition.before == 30
        assert outcome.transition.after == 40
        reloaded = store.load_course("cs_os")
        new_mod = next(m for m in reloaded.modules if m.name == "虚拟化与容器")
        assert new_mod.prior == 30
        # (3*30 + 40) / 4 = 130 / 4 = 32.5 -> 33
        assert new_mod.computed_mastery == 33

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

        # Address the EXACT same leaf via mixed IDs, uppercase, extra spaces
        r2 = store.update_node(
            "cs_os / CONCURRENCY / 锁 /  LOST   WAKEUP ",
            Signal.APPLIED,
            today="2026-12-12",
        )
        assert r2.transition.created_node is False
        assert r2.resolved_path == "操作系统/并发与同步/锁/lost wakeup"
        assert r2.transition.before == 20
        assert r2.transition.after == 30

        # Ensure no duplicate nodes were created
        resolved = store.resolve_path("cs_os/concurrency/锁")
        assert resolved.node_kind == "group"
        assert isinstance(resolved.node, GroupNode)
        assert len(resolved.node.children) == 1

    def test_lossless_leaf_to_group_promotion_preserves_history(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)

        # Initially `锁` is created directly as a LeafNode
        r1 = store.update_node(
            "操作系统/并发与同步/锁",
            Signal.MISCONCEPTION,
            note="误以为自旋锁会让出 CPU",
            today="2026-12-11",
        )
        assert r1.resolved_path == "操作系统/并发与同步/锁"
        assert r1.transition.after == 10

        # Later a sub-concept `lost wakeup` is added under `锁`
        r2 = store.update_node(
            "操作系统/并发与同步/锁/lost wakeup",
            Signal.APPLIED,
            today="2026-12-12",
        )
        assert r2.resolved_path == "操作系统/并发与同步/锁/lost wakeup"
        assert r2.transition.after == 70

        # `锁` is now a GroupNode preserving the original leaf in `锁/基础概念`
        lock_target = store.resolve_path("操作系统/并发与同步/锁")
        assert lock_target.node_kind == "group"
        assert isinstance(lock_target.node, GroupNode)
        child_names = [c.name for c in lock_target.node.children]
        assert child_names == [FALLBACK_LEAF_NAME, "lost wakeup"]
        preserved_leaf = lock_target.node.children[0]
        assert isinstance(preserved_leaf, LeafNode)
        assert preserved_leaf.mastery == 10
        assert preserved_leaf.notes == ["误以为自旋锁会让出 CPU"]
        # Group mean: (10 + 70) / 2 = 40
        assert lock_target.node.computed_mastery == 40


# ---------------------------------------------------------------------------
# 4. Non-Leaf Protection Policy (`fallback` vs `reject`)
# ---------------------------------------------------------------------------


class TestNonLeafProtectionPolicy:
    def test_fallback_redirects_group_target_to_basic_concepts_without_data_loss(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)

        # Create `锁/lost wakeup` first so `锁` is an existing non-leaf GroupNode
        store.update_node(
            "操作系统/并发与同步/锁/lost wakeup",
            Signal.UNFAMILIAR,
            note="丢失唤醒细节",
            today="2026-12-11",
        )

        # Now update non-leaf `锁` with default `fallback` policy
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

        # Verify changelog captured exact redirection metadata
        assert res.changelog_entry.requested_path == "操作系统/并发与同步/锁"
        assert res.changelog_entry.resolved_path == "操作系统/并发与同步/锁/基础概念"
        assert res.changelog_entry.redirected_from == "操作系统/并发与同步/锁"

        # Original sibling `lost wakeup` is completely preserved
        lock = store.resolve_path("操作系统/并发与同步/锁").node
        assert isinstance(lock, GroupNode)
        assert [c.name for c in lock.children] == ["lost wakeup", FALLBACK_LEAF_NAME]

        # Calling fallback again on next day updates the SAME `基础概念` leaf
        res2 = store.update_node(
            "操作系统/并发与同步/锁",
            Signal.APPLIED,
            today="2026-12-12",
        )
        assert res2.transition.created_node is False
        assert res2.resolved_path == "操作系统/并发与同步/锁/基础概念"
        assert res2.redirected_from == "操作系统/并发与同步/锁"
        assert res2.transition.before == 20
        assert res2.transition.after == 30

        lock_after = store.resolve_path("操作系统/并发与同步/锁").node
        assert isinstance(lock_after, GroupNode)
        assert len(lock_after.children) == 2
        assert lock_after.computed_mastery == 25  # (20 + 30) / 2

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
        assert err.target_path == "操作系统/并发与同步/锁"
        assert err.children == ["lost wakeup"]
        assert "lost wakeup" in str(err)
        assert ERR_NON_LEAF_TARGET in str(err)

        # Disk state and changelog must be 100% untouched
        assert store.course_path("cs_os").read_text(encoding="utf-8") == before_json
        assert len(store.read_changelog()) == before_log_count

    def test_module_level_l3_target_respects_fallback_and_reject(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)

        # Reject on L3 module
        with pytest.raises(NonLeafTargetError) as exc_info:
            store.update_node(
                "操作系统/并发与同步",
                Signal.APPLIED,
                non_leaf_policy=NonLeafPolicy.REJECT,
                today="2026-12-11",
            )
        assert exc_info.value.code == ERR_NON_LEAF_TARGET
        assert exc_info.value.target_path == "操作系统/并发与同步"

        # Fallback on L3 module redirects to `<module>/基础概念`
        res = store.update_node(
            "操作系统/并发与同步",
            Signal.APPLIED,
            non_leaf_policy=NonLeafPolicy.FALLBACK,
            today="2026-12-11",
        )
        assert res.requested_path == "操作系统/并发与同步"
        assert res.resolved_path == "操作系统/并发与同步/基础概念"
        assert res.redirected_from == "操作系统/并发与同步"
        assert res.transition.after == 70

    def test_set_node_respects_fallback_and_reject_and_logs_manual_source(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60)
        store.update_node(
            "操作系统/并发与同步/锁/lost wakeup",
            Signal.UNFAMILIAR,
            today="2026-12-11",
        )

        # Reject on non-leaf group
        with pytest.raises(NonLeafTargetError) as exc_info:
            store.set_node(
                "操作系统/并发与同步/锁",
                value=80,
                non_leaf_policy=NonLeafPolicy.REJECT,
                today="2026-12-11",
            )
        assert exc_info.value.code == ERR_NON_LEAF_TARGET

        # Fallback on non-leaf group creates/sets `<node>/基础概念`
        res = store.set_node(
            "操作系统/并发与同步/锁",
            value=80,
            note="用户手动纠偏",
            today="2026-12-11",
        )
        assert res.resolved_path == "操作系统/并发与同步/锁/基础概念"
        assert res.redirected_from == "操作系统/并发与同步/锁"
        assert res.changelog_entry.source == ChangeSource.MANUAL
        assert res.changelog_entry.signal is None
        assert res.transition.after == 80


# ---------------------------------------------------------------------------
# 5. Changelog Reading, Date Filtering, Batch Updates, Search & Errors
# ---------------------------------------------------------------------------


class TestChangelogSearchAndEdgeCases:
    def test_changelog_parsing_date_filters_and_aggregation_consistency(
        self,
        tmp_path: Path,
    ) -> None:
        store = _init_os_store(tmp_path, os_rating=60, prior_weight=0)
        store.add_course(
            discipline="前沿科研专题",
            name="大模型架构",
            initial_rating=30,
            modules=["注意力机制"],
            course_id="topic_llm_arch",
            today="2026-12-10",
        )

        store.update_node(
            "操作系统/并发与同步/信号量",
            Signal.APPLIED,
            today="2026-12-11",
        )
        store.update_node(
            "大模型架构/注意力机制/KV Cache",
            Signal.MISCONCEPTION,
            note="误以为 KV Cache 存 Query",
            today="2026-12-12",
        )
        store.update_node(
            "操作系统/并发与同步/信号量",
            Signal.APPLIED,
            today="2026-12-13",
        )

        # Exact date filter
        dec12 = store.read_changelog(on_date="2026-12-12")
        assert len(dec12) == 1
        assert dec12[0].resolved_path == "大模型架构/注意力机制/KV Cache"
        assert dec12[0].course_id == "topic_llm_arch"

        # Course filter
        os_entries = store.read_changelog(course_id="cs_os")
        assert len(os_entries) == 3  # 1 init + 2 updates
        assert all(e.course_id == "cs_os" for e in os_entries)

        # Range filter
        mid_entries = store.read_changelog(
            start_date=date(2026, 12, 11),
            end_date=date(2026, 12, 12),
        )
        assert [e.date for e in mid_entries] == ["2026-12-11", "2026-12-11", "2026-12-12"]

        # Last-N-days filter (days=2 anchored at 2026-12-13 -> 2026-12-12..2026-12-13)
        recent = store.read_changelog(days=2, today="2026-12-13")
        assert [e.date for e in recent] == ["2026-12-12", "2026-12-13"]

        # Verify persisted course mastery matches latest changelog `course_mastery_after`
        # AND respected `prior_weight=0` from config.json!
        os_course = store.load_course("cs_os")
        conc = next(m for m in os_course.modules if m.id == "concurrency")
        # With w0=0, single leaf `信号量` at 80 -> module mastery == 80 (not smoothed with 60!)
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
                },
                {
                    "path": "操作系统/并发与同步/锁/lost wakeup",
                    "signal": "applied",
                },
                {
                    "path": "操作系统/并发与同步/锁/lost wakeup",
                    "signal": "applied",
                },
            ],
            today="2026-12-11",
        )
        assert [o.transition.after for o in outcomes] == [10, 20, 20]
        assert outcomes[2].transition.status == UpdateStatus.SKIPPED
        assert outcomes[2].transition.skip_reason == SkipReason.DAILY_CAP_REACHED

        # Search by leaf name
        hits_name = store.search_nodes("wakeup")
        assert len(hits_name) == 1
        assert hits_name[0].path == "操作系统/并发与同步/锁/lost wakeup"
        assert hits_name[0].matched_in == "name"

        # Search by Chinese note content
        hits_note = store.search_nodes("虚假唤醒")
        assert len(hits_note) == 1
        assert hits_note[0].path == "操作系统/并发与同步/锁/lost wakeup"
        assert hits_note[0].matched_in == "note"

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
