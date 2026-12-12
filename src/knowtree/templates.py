"""Built-in cold-start course and L3 module skeleton templates for KnowTree.

Follows Chapter 7 of PROJECT_DEV_PLAN.md:
- Computer Science & Technology (undergraduate + graduate foundation courses)
- Frontier research topic templates (LLM Architecture, AI Agents & Agent Harness,
  Python & Deep Learning Engineering)
- Extensible helper builders for arbitrary majors and custom courses

All cold-start courses default to `origin="cold_start"` and `ceiling_mode="full"`
(ceiling pinned to 100), assigning the single course-level 5-tier self-assessment
rating uniformly to every preset L3 module.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Mapping, Sequence

from knowtree.models import (
    CeilingMode,
    Course,
    CourseOrigin,
)
from knowtree.scoring import resolve_initial_rating


@dataclass(frozen=True)
class CourseTemplate:
    """Preset L2 course + L3 core module skeleton."""

    course_id: str
    discipline: str
    name: str
    modules: tuple[tuple[str, str], ...]
    is_topic: bool = False
    aliases: tuple[str, ...] = ()


CS_FOUNDATION_TEMPLATES: tuple[CourseTemplate, ...] = (
    # 1. 数学基础
    CourseTemplate(
        course_id="math_high_school",
        discipline="数学基础",
        name="高中数学",
        modules=(
            ("functions", "函数与导数"),
            ("sequences", "数列与不等式"),
            ("trigonometry", "三角函数与向量"),
            ("analytic_geometry", "解析几何"),
            ("solid_geometry", "立体几何"),
            ("combinatorics", "排列组合与概率初步"),
        ),
    ),
    CourseTemplate(
        course_id="math_calculus",
        discipline="数学基础",
        name="高等数学",
        modules=(
            ("limits_continuity", "极限与连续"),
            ("single_var_diff", "一元函数微分学"),
            ("single_var_int", "一元函数积分学"),
            ("multivar_diff", "多元函数微分学"),
            ("multivar_int", "重积分与曲线曲面积分"),
            ("series", "无穷级数与泰勒展开"),
            ("ode", "常微分方程"),
        ),
        aliases=("微积分", "Calculus"),
    ),
    CourseTemplate(
        course_id="math_linear_algebra",
        discipline="数学基础",
        name="线性代数",
        modules=(
            ("matrix_ops", "矩阵运算与行列式"),
            ("vector_spaces", "向量空间与线性相关性"),
            ("linear_systems", "线性方程组与秩"),
            ("eigen", "特征值、特征向量与相似对角化"),
            ("inner_product", "内积空间与正交化"),
            ("matrix_decomp", "矩阵分解（SVD/QR/LU）"),
            ("quadratic_forms", "二次型与正定矩阵"),
        ),
        aliases=("线代", "Linear Algebra"),
    ),
    CourseTemplate(
        course_id="math_probability",
        discipline="数学基础",
        name="概率论与数理统计",
        modules=(
            ("prob_basics", "随机事件与条件概率"),
            ("random_vars", "随机变量与常见分布"),
            ("expectation_variance", "数字特征与协方差"),
            ("limit_theorems", "大数定律与中心极限定理"),
            ("estimation", "参数估计（MLE/MAP）"),
            ("hypothesis_testing", "假设检验与置信区间"),
            ("bayesian_stats", "贝叶斯推断基础"),
        ),
        aliases=("概率论", "概率统计", "Probability and Statistics"),
    ),
    CourseTemplate(
        course_id="math_discrete",
        discipline="数学基础",
        name="离散数学",
        modules=(
            ("logic", "命题逻辑与谓词逻辑"),
            ("set_relation", "集合、关系与函数"),
            ("combinatorics", "组合计数与递推关系"),
            ("graph_theory", "图论基础与树"),
            ("algebraic_structures", "代数结构（群环域）"),
            ("number_theory", "初等数论与模运算"),
        ),
        aliases=("Discrete Mathematics",),
    ),
    # 2. 语言与通识
    CourseTemplate(
        course_id="lang_academic_english",
        discipline="语言与通识",
        name="学术英语阅读与写作",
        modules=(
            ("core_grammar", "英语核心语法与长难句分析"),
            ("academic_vocab", "计算机与科研核心词汇"),
            ("paper_reading", "顶会论文精读与速读"),
            ("paper_writing", "英文科技论文写作结构"),
            ("rebuttal_review", "审稿意见理解与 Rebuttal 写作"),
            ("tech_communication", "技术文档与英文口头表达"),
        ),
        aliases=("高中英语", "学术英语", "英语", "Academic English"),
    ),
    # 3. 计算机核心专业课
    CourseTemplate(
        course_id="cs_ds",
        discipline="计算机核心专业课",
        name="数据结构与算法",
        modules=(
            ("complexity", "时间与空间复杂度分析"),
            ("linear_structures", "线性表、栈、队列与哈希表"),
            ("trees_heaps", "树、二叉树与堆"),
            ("graphs", "图遍历、最短路与最小生成树"),
            ("sorting_searching", "排序与二分查找"),
            ("dynamic_programming", "动态规划"),
            ("greedy_backtracking", "贪心、分治与回溯"),
            ("string_advanced", "字符串匹配与高级数据结构"),
        ),
        aliases=("数据结构", "算法", "Data Structures and Algorithms"),
    ),
    CourseTemplate(
        course_id="cs_co",
        discipline="计算机核心专业课",
        name="计算机组成原理",
        modules=(
            ("data_representation", "数值表示、补码与浮点数"),
            ("isa", "指令系统（ISA）与寻址方式"),
            ("cpu_pipeline", "CPU 数据通路与流水线冒险"),
            ("memory_hierarchy", "存储层次结构与 Cache 一致性"),
            ("io_bus", "总线、中断与 I/O 系统"),
            ("parallel_arch", "SIMD、多核与现代处理器微架构"),
        ),
        aliases=("计组", "计算机体系结构", "Computer Organization"),
    ),
    CourseTemplate(
        course_id="cs_os",
        discipline="计算机核心专业课",
        name="操作系统",
        modules=(
            ("process_thread", "进程与线程管理"),
            ("cpu_scheduling", "CPU 调度算法"),
            ("concurrency", "并发与同步"),
            ("deadlock", "死锁预防、避免与检测"),
            ("virtual_memory", "内存管理与虚拟内存"),
            ("file_system", "文件系统与磁盘 I/O"),
            ("linux_kernel_ipc", "系统调用、中断与进程间通信"),
        ),
        aliases=("OS", "Operating Systems"),
    ),
    CourseTemplate(
        course_id="cs_net",
        discipline="计算机核心专业课",
        name="计算机网络",
        modules=(
            ("architecture", "分层体系结构（OSI/TCP-IP）"),
            ("link_layer", "物理层、数据链路层与以太网"),
            ("network_layer", "IP 协议、路由算法与 NAT"),
            ("transport_layer", "TCP 拥塞控制、流量控制与 UDP"),
            ("application_layer", "HTTP/HTTPS、DNS 与 RPC"),
            ("network_security", "TLS/SSL 与网络安全基础"),
        ),
        aliases=("计网", "Computer Networks"),
    ),
    CourseTemplate(
        course_id="cs_db",
        discipline="计算机核心专业课",
        name="数据库系统",
        modules=(
            ("relational_model", "关系模型与 SQL 查询优化"),
            ("storage_index", "存储引擎、B+ 树与 LSM 树索引"),
            ("transactions", "事务 ACID 与隔离级别"),
            ("concurrency_control", "并发控制（锁与 MVCC）"),
            ("recovery_logging", "日志系统（WAL）与故障恢复"),
            ("distributed_db", "分布式数据库、分片与共识基础"),
        ),
        aliases=("数据库", "Database Systems"),
    ),
    CourseTemplate(
        course_id="cs_compiler",
        discipline="计算机核心专业课",
        name="编译原理",
        modules=(
            ("lexical_analysis", "词法分析与自动机"),
            ("syntax_analysis", "语法分析（LL/LR）与 AST"),
            ("semantic_analysis", "语义分析与类型系统"),
            ("ir_ssa", "中间表示（IR）与 SSA 形式"),
            ("code_optimization", "代码优化与数据流分析"),
            ("codegen_runtime", "代码生成、寄存器分配与运行时"),
        ),
        aliases=("编译器", "Compilers"),
    ),
    # 4. AI 与科学智能基础
    CourseTemplate(
        course_id="ai_ml",
        discipline="AI 与科学智能基础",
        name="机器学习基础",
        modules=(
            ("linear_models", "线性回归、逻辑回归与正则化"),
            ("generalization", "偏差-方差权衡与交叉验证"),
            ("svm_kernel", "支持向量机与核方法"),
            ("trees_ensemble", "决策树与集成学习（Bagging/Boosting）"),
            ("unsupervised", "聚类、降维与 PCA"),
            ("probabilistic_ml", "生成模型、EM 算法与概率图模型"),
        ),
        aliases=("机器学习", "Machine Learning"),
    ),
    CourseTemplate(
        course_id="ai_dl",
        discipline="AI 与科学智能基础",
        name="深度学习基础",
        modules=(
            ("mlp_backprop", "多层感知机与反向传播"),
            ("normalization_init", "权重初始化、归一化与残差连接"),
            ("cnn_vision", "卷积神经网络与视觉架构"),
            ("rnn_seq", "序列建模（RNN/LSTM/Seq2Seq）"),
            ("attention_transformer", "注意力机制与标准 Transformer"),
            ("generative_models", "生成模型（VAE/GAN/Diffusion）"),
            ("regularization_training", "训练技巧、学习率调度与泛化"),
        ),
        aliases=("深度学习", "Deep Learning"),
    ),
    CourseTemplate(
        course_id="ai_optimization",
        discipline="AI 与科学智能基础",
        name="最优化方法",
        modules=(
            ("convex_sets_funcs", "凸集、凸函数与凸优化基础"),
            ("kkt_duality", "拉格朗日对偶与 KKT 条件"),
            ("first_order", "梯度下降、动量与自适应优化器（Adam/AdamW）"),
            ("second_order", "牛顿法、拟牛顿法与自然梯度"),
            ("constrained_opt", "约束优化与投影梯度法"),
            ("stochastic_nonconvex", "随机优化（SGD）与非凸优化收敛性"),
        ),
        aliases=("最优化", "凸优化", "Optimization"),
    ),
)

FRONTIER_TOPIC_TEMPLATES: tuple[CourseTemplate, ...] = (
    CourseTemplate(
        course_id="topic_llm_arch",
        discipline="前沿科研专题",
        name="大模型架构",
        modules=(
            ("transformer_variants", "Transformer 变体"),
            ("positional_encoding", "位置编码"),
            ("attention_kv_cache", "注意力优化与 KV Cache"),
            ("backprop_numerics", "反向传播与数值稳定性"),
            ("distributed_training", "分布式训练与显存优化"),
            ("post_training_alignment", "后训练与对齐"),
        ),
        is_topic=True,
        aliases=("大模型架构（LLM Architecture）", "LLM Architecture", "大模型"),
    ),
    CourseTemplate(
        course_id="topic_llm_agents",
        discipline="前沿科研专题",
        name="AI Agents 与 Agent Harness",
        modules=(
            ("planning_reasoning", "规划与推理（ReAct/CoT）"),
            ("tools_protocols", "工具调用与协议（MCP/Skills）"),
            ("memory_state", "记忆与状态管理"),
            ("multi_turn_resilience", "多轮交互与容错"),
            ("eval_benchmark", "评估与 Benchmark"),
            ("sandbox_security", "沙箱与安全控制"),
        ),
        is_topic=True,
        aliases=("Agent Harness", "AI Agents", "Agents"),
    ),
    CourseTemplate(
        course_id="topic_py_dl_eng",
        discipline="前沿科研专题",
        name="Python 与深度学习工程",
        modules=(
            ("pytorch_autograd", "PyTorch 底层与 Autograd"),
            ("cuda_profiling", "CUDA/性能剖析"),
            ("async_concurrency", "异步与并发"),
            ("testing_repro", "测试与可复现工程"),
            ("data_pipeline_io", "数据管线与分布式 I/O"),
            ("packaging_deployment", "打包环境与工程化部署"),
        ),
        is_topic=True,
        aliases=("PyTorch 工程", "深度学习工程", "Python Engineering"),
    ),
)

GENERIC_FOUNDATION_TEMPLATES: tuple[CourseTemplate, ...] = (
    CS_FOUNDATION_TEMPLATES[1],  # 高等数学
    CS_FOUNDATION_TEMPLATES[2],  # 线性代数
    CS_FOUNDATION_TEMPLATES[3],  # 概率论与数理统计
    CS_FOUNDATION_TEMPLATES[5],  # 学术英语阅读与写作
)

ALL_BUILTIN_TEMPLATES: tuple[CourseTemplate, ...] = (
    CS_FOUNDATION_TEMPLATES + FRONTIER_TOPIC_TEMPLATES
)

_CS_MAJOR_KEYWORDS: tuple[str, ...] = (
    "计算机",
    "软件",
    "人工智能",
    "数据科学",
    "智能科学",
    "网络空间",
    "电子信息",
    "computer",
    "cs",
    "software",
    "ai",
    "machine learning",
    "data science",
)

_SAFE_ID_RE = re.compile(r"[^\w]+", flags=re.UNICODE)


def slugify_id(text: str, prefix: str = "node") -> str:
    """Create a filesystem- and JSON-safe identifier from a Chinese or English name."""
    cleaned = text.strip().lower()
    slug = _SAFE_ID_RE.sub("_", cleaned).strip("_")
    if not slug or slug in {".", ".."}:
        digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
        return f"{prefix}_{digest}"
    return slug


def make_unique_id(base_id: str, existing_ids: set[str]) -> str:
    """Ensure an identifier does not collide with `existing_ids`."""
    if base_id not in existing_ids:
        return base_id
    counter = 2
    while f"{base_id}_{counter}" in existing_ids:
        counter += 1
    return f"{base_id}_{counter}"


def _normalize_lookup(text: str) -> str:
    return " ".join(text.strip().casefold().split())


def get_builtin_course_templates() -> list[CourseTemplate]:
    """Return all built-in course and frontier topic templates."""
    return list(ALL_BUILTIN_TEMPLATES)


def get_focus_topic_templates() -> list[CourseTemplate]:
    """Return built-in frontier research topic templates."""
    return list(FRONTIER_TOPIC_TEMPLATES)


def get_major_templates(
    major: str,
    focus_topics: Sequence[str] | None = None,
) -> list[CourseTemplate]:
    """Return recommended cold-start course templates for a user's major and focus topics."""
    normalized_major = _normalize_lookup(major)
    is_cs_like = any(keyword in normalized_major for keyword in _CS_MAJOR_KEYWORDS)
    selected: list[CourseTemplate] = list(
        CS_FOUNDATION_TEMPLATES if is_cs_like else GENERIC_FOUNDATION_TEMPLATES
    )
    seen_ids = {tpl.course_id for tpl in selected}

    for topic in focus_topics or ():
        matched = find_template(topic)
        if matched is not None and matched.course_id not in seen_ids:
            selected.append(matched)
            seen_ids.add(matched.course_id)
    return selected


def find_template(query: str) -> CourseTemplate | None:
    """Find a built-in template by `course_id`, `name`, or alias (case-insensitive)."""
    needle = _normalize_lookup(query)
    if not needle:
        return None
    for tpl in ALL_BUILTIN_TEMPLATES:
        if needle == _normalize_lookup(tpl.course_id) or needle == _normalize_lookup(
            tpl.name
        ):
            return tpl
        if any(needle == _normalize_lookup(alias) for alias in tpl.aliases):
            return tpl
    return None


def build_cold_start_course(
    template: CourseTemplate,
    initial_rating: int | str,
) -> Course:
    """Instantiate a cold-start Course from a template with uniform course-level rating.

    Enforces `origin="cold_start"` and `ceiling_mode="full"` (ceiling pinned to 100).
    """
    rating = resolve_initial_rating(initial_rating)
    return Course.create_cold_start(
        course_id=template.course_id,
        discipline=template.discipline,
        name=template.name,
        initial_rating=rating,
        module_specs=template.modules,
    )


def build_custom_course(
    *,
    discipline: str,
    name: str,
    initial_rating: int | str,
    modules: Sequence[str | tuple[str, str]],
    course_id: str | None = None,
    origin: CourseOrigin | str = CourseOrigin.ADDED,
    ceiling_mode: CeilingMode | str | None = None,
) -> Course:
    """Build a custom Course from module names or `(id, name)` specs.

    Defaults to `ceiling_mode="full"` when `origin="cold_start"` and
    `ceiling_mode="a2"` when `origin="added"`.
    """
    resolved_origin = CourseOrigin(origin)
    resolved_mode = (
        CeilingMode(ceiling_mode)
        if ceiling_mode is not None
        else (
            CeilingMode.FULL
            if resolved_origin == CourseOrigin.COLD_START
            else CeilingMode.A2
        )
    )
    rating = resolve_initial_rating(initial_rating)
    resolved_course_id = (
        course_id.strip()
        if course_id is not None and course_id.strip()
        else slugify_id(name, prefix="course")
    )

    used_mod_ids: set[str] = set()
    module_specs: list[tuple[str, str]] = []
    for item in modules:
        if isinstance(item, tuple):
            raw_id, mod_name = item
            mod_name = mod_name.strip()
            mod_id = make_unique_id(
                raw_id.strip() or slugify_id(mod_name, prefix="mod"),
                used_mod_ids,
            )
        else:
            mod_name = str(item).strip()
            mod_id = make_unique_id(slugify_id(mod_name, prefix="mod"), used_mod_ids)
        if not mod_name:
            raise ValueError("Module name must be non-empty")
        used_mod_ids.add(mod_id)
        module_specs.append((mod_id, mod_name))

    if resolved_origin == CourseOrigin.COLD_START and resolved_mode == CeilingMode.FULL:
        return Course.create_cold_start(
            course_id=resolved_course_id,
            discipline=discipline.strip(),
            name=name.strip(),
            initial_rating=rating,
            module_specs=module_specs,
        )
    if resolved_origin == CourseOrigin.ADDED:
        return Course.create_added(
            course_id=resolved_course_id,
            discipline=discipline.strip(),
            name=name.strip(),
            initial_rating=rating,
            module_specs=module_specs,
            ceiling_mode=resolved_mode,
        )
    from knowtree.models import ModuleNode

    return Course(
        course_id=resolved_course_id,
        discipline=discipline.strip(),
        name=name.strip(),
        origin=resolved_origin,
        ceiling_mode=resolved_mode,
        initial_rating=rating,
        computed_mastery=rating,
        modules=[
            ModuleNode.from_prior(id=mod_id, name=mod_name, prior=rating)
            for mod_id, mod_name in module_specs
        ],
    )


def build_cold_start_courses(
    course_ratings: Mapping[str, int | str],
    *,
    templates: Sequence[CourseTemplate] | None = None,
) -> list[Course]:
    """Batch-build cold-start courses from a `{course_id_or_name: rating}` mapping."""
    pool = list(templates) if templates is not None else list(ALL_BUILTIN_TEMPLATES)
    lookup: dict[str, CourseTemplate] = {}
    for tpl in pool:
        lookup[_normalize_lookup(tpl.course_id)] = tpl
        lookup[_normalize_lookup(tpl.name)] = tpl
        for alias in tpl.aliases:
            lookup[_normalize_lookup(alias)] = tpl

    courses: list[Course] = []
    seen_ids: set[str] = set()
    for key, rating in course_ratings.items():
        tpl = lookup.get(_normalize_lookup(key))
        if tpl is None:
            raise KeyError(f"Unknown course template: {key!r}")
        if tpl.course_id in seen_ids:
            continue
        courses.append(build_cold_start_course(tpl, rating))
        seen_ids.add(tpl.course_id)
    return courses
