"""Built-in course templates and anti-drift curriculum spec builder for KnowTree.

Built-in templates are intentionally minimal and high-signal:
- Cold-start default (`origin="cold_start", ceiling_mode="full"`):
  - `线性代数` (`math_linear_algebra`) — 7 L3 modules, 40 L4 leaf concepts
- Elective / self-selected default (`origin="added", ceiling_mode="a2"`):
  - `CS336` (`cs336_llm_scratch`, Stanford CS336: Language Modeling from Scratch) —
    8 L3 modules, 48 L4 leaf concepts

All other courses are designed to be researched online by the
`knowtree-curriculum` sub-skill and imported deterministically via
`knowtree import-course --spec <file>`. Every preset L4 concept is created
directly as a `LeafNode` initialized at the course-level 5-tier rating with
`evidence_count=0` (`is_measured=False`) until touched in real dialogue.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Any, Mapping, Sequence

from knowtree.models import (
    CeilingMode,
    Course,
    CourseOrigin,
    LeafNode,
    ModuleNode,
)
from knowtree.scoring import initial_ceiling_and_stage, resolve_initial_rating

MAX_SPEC_MODULES: int = 12
MAX_CONCEPTS_PER_MODULE: int = 12
MAX_TOTAL_CONCEPTS: int = 100
MAX_CONCEPT_NAME_LEN: int = 48

_CHRONOLOGICAL_MODULE_RE = re.compile(
    r"(?:^|\b)(?:week\s*\d+|lecture\s*\d+|lec\s*\d+|assignment\s*\d+|homework\s*\d+|hw\s*\d+|"
    r"midterm|final\s*exam|guest\s*lecture|course\s*logistics|syllabus)(?:\b|$)|"
    r"第\s*[0-9一二三四五六七八九十]+\s*[周讲课次]|期中|期末|作业\s*\d+",
    flags=re.IGNORECASE,
)

_SAFE_ID_RE = re.compile(r"[^\w]+", flags=re.UNICODE)


@dataclass(frozen=True)
class ModuleTemplate:
    """Preset L3 core module with canonical L4 leaf concepts."""

    id: str
    name: str
    concepts: tuple[str, ...]


@dataclass(frozen=True)
class CourseTemplate:
    """Preset L2 course skeleton containing L3 modules and L4 leaf concepts."""

    course_id: str
    discipline: str
    name: str
    modules: tuple[ModuleTemplate, ...]
    default_origin: CourseOrigin = CourseOrigin.COLD_START
    default_ceiling_mode: CeilingMode = CeilingMode.FULL
    aliases: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()

    @property
    def is_topic(self) -> bool:
        return self.default_origin == CourseOrigin.ADDED


LINEAR_ALGEBRA_TEMPLATE = CourseTemplate(
    course_id="math_linear_algebra",
    discipline="数学基础",
    name="线性代数",
    default_origin=CourseOrigin.COLD_START,
    default_ceiling_mode=CeilingMode.FULL,
    aliases=("线代", "Linear Algebra", "MIT 18.06"),
    sources=(
        "https://ocw.mit.edu/courses/18-06-linear-algebra-spring-2010/",
        "https://linear.axler.net/",
    ),
    modules=(
        ModuleTemplate(
            id="linear_systems",
            name="线性方程组与矩阵运算",
            concepts=(
                "高斯消元法",
                "矩阵乘法与分块矩阵",
                "逆矩阵与初等变换",
                "行阶梯形与矩阵的秩",
                "LU 分解",
                "行列式与几何意义",
            ),
        ),
        ModuleTemplate(
            id="vector_spaces",
            name="向量空间与基本子空间",
            concepts=(
                "向量空间与子空间",
                "线性无关、基与维数",
                "列空间与零空间",
                "行空间与左零空间",
                "四个基本子空间与秩-零度定理",
                "线性变换与基变换",
            ),
        ),
        ModuleTemplate(
            id="orthogonality",
            name="内积、正交性与最小二乘",
            concepts=(
                "内积与向量范数",
                "正交向量与正交子空间",
                "正交投影与投影矩阵",
                "最小二乘法",
                "Gram-Schmidt 正交化",
                "QR 分解",
            ),
        ),
        ModuleTemplate(
            id="eigen",
            name="特征值与特征向量",
            concepts=(
                "特征值与特征向量",
                "特征多项式与迹/行列式关系",
                "矩阵相似与对角化",
                "实对称矩阵与谱定理",
                "幂迭代与马尔可夫矩阵",
                "矩阵指数与微分方程应用",
            ),
        ),
        ModuleTemplate(
            id="svd_decomp",
            name="奇异值分解与矩阵分解",
            concepts=(
                "奇异值分解（SVD）",
                "低秩近似与 Eckart-Young 定理",
                "主成分分析（PCA）",
                "伪逆（Moore-Penrose）",
                "矩阵条件数与数值稳定性",
                "Cholesky 分解",
            ),
        ),
        ModuleTemplate(
            id="positive_definite",
            name="二次型与正定矩阵",
            concepts=(
                "二次型与对称矩阵表示",
                "正定与半正定矩阵判定",
                "惯性定理与合同变换",
                "瑞利商（Rayleigh Quotient）",
                "海森矩阵与凸优化联系",
            ),
        ),
        ModuleTemplate(
            id="canonical_forms",
            name="高级线性代数与张量基础",
            concepts=(
                "Jordan 标准型",
                "Cayley-Hamilton 定理",
                "双线性型与对偶空间",
                "张量积与高阶张量基础",
                "矩阵微积分基础",
            ),
        ),
    ),
)

CS336_TEMPLATE = CourseTemplate(
    course_id="cs336_llm_scratch",
    discipline="大模型与系统前沿",
    name="CS336",
    default_origin=CourseOrigin.ADDED,
    default_ceiling_mode=CeilingMode.A2,
    aliases=(
        "Stanford CS336",
        "CS336: Language Modeling from Scratch",
        "Language Modeling from Scratch",
        "cs336",
    ),
    sources=(
        "https://cs336.stanford.edu/",
        "https://github.com/stanford-cs336/lectures",
    ),
    modules=(
        ModuleTemplate(
            id="foundations_tokenization",
            name="基础与分词（Tokenization）",
            concepts=(
                "语言建模目标与交叉熵损失",
                "算力与显存资源估算（FLOPs / Memory Accounting）",
                "字节级 BPE（Byte-Pair Encoding）",
                "预分词与正则切分（Pre-tokenization）",
                "词表大小权衡与压缩率",
                "Unicode / UTF-8 字节编码边界处理",
            ),
        ),
        ModuleTemplate(
            id="transformer_architecture",
            name="Transformer 核心架构与演进",
            concepts=(
                "Pre-Norm 与 RMSNorm",
                "旋转位置编码（RoPE）",
                "门控前馈网络（SwiGLU）",
                "因果自注意力与多头注意力（MHA）",
                "分组查询注意力（GQA）与多头潜在注意力（MLA）",
                "混合专家模型（MoE）与路由负载均衡",
            ),
        ),
        ModuleTemplate(
            id="training_optimization",
            name="训练动力学与优化器",
            concepts=(
                "AdamW 优化器与权重衰减解耦",
                "学习率调度（Warmup 与 Cosine Decay）",
                "梯度裁剪与数值稳定性",
                "混合精度训练（FP16 / BF16 / FP8）",
                "激活检查点（Activation Checkpointing）",
                "权重初始化与 μP 参数化",
            ),
        ),
        ModuleTemplate(
            id="gpu_kernels_triton",
            name="GPU 硬件、内存层次与 Triton 算子",
            concepts=(
                "GPU 架构（SM / Warp / Tensor Core）",
                "HBM 与 SRAM 内存层次及 Roofline 模型",
                "算子融合（Operator Fusion）与内存瓶颈",
                "Triton 编程模型与分块计算（Tiling）",
                "FlashAttention 在线 Softmax 与 IO 感知分块",
                "性能剖析与 Benchmarking（Nsight / PyTorch Profiler）",
            ),
        ),
        ModuleTemplate(
            id="distributed_parallelism",
            name="分布式训练与并行策略",
            concepts=(
                "集合通信原语（AllReduce / AllGather / ReduceScatter）",
                "数据并行（DDP）",
                "零冗余优化器（ZeRO-1/2/3 与 FSDP）",
                "张量并行（Tensor Parallelism）",
                "流水线并行（Pipeline Parallelism / 1F1B）",
                "序列并行与上下文并行（SP / CP）",
            ),
        ),
        ModuleTemplate(
            id="scaling_laws",
            name="Scaling Laws 与超参预测",
            concepts=(
                "Kaplan 与 Chinchilla Scaling Laws",
                "计算最优分配（D ≈ 20N）与 IsoFLOP 曲线",
                "损失外推与下游涌现评估",
                "Batch Size 缩放与临界批大小",
                "小模型代理实验与超参迁移",
                "数据受限场景的重复训练规律",
            ),
        ),
        ModuleTemplate(
            id="data_engineering",
            name="预训练数据工程与质量治理",
            concepts=(
                "Common Crawl 抓取与 HTML 文本抽取",
                "启发式规则过滤与语言识别",
                "模型驱动质量分类器（Quality Filtering）",
                "精确去重与 MinHash LSH 近似去重",
                "数据配比与多领域混合（Data Mixing）",
                "去污（Decontamination）与合成数据",
            ),
        ),
        ModuleTemplate(
            id="inference_alignment",
            name="推理系统、评测与后训练对齐",
            concepts=(
                "Prefill 与 Decode 阶段瓶颈分析",
                "KV Cache 显存管理与 PagedAttention",
                "模型量化与投机解码（Speculative Decoding）",
                "大模型评测体系与基准污染防控",
                "监督微调（SFT）与指令微调",
                "偏好对齐与强化学习（RLHF / DPO / PPO / GRPO）",
            ),
        ),
    ),
)

COLD_START_TEMPLATES: tuple[CourseTemplate, ...] = (LINEAR_ALGEBRA_TEMPLATE,)
ELECTIVE_TEMPLATES: tuple[CourseTemplate, ...] = (CS336_TEMPLATE,)
ALL_BUILTIN_TEMPLATES: tuple[CourseTemplate, ...] = (
    COLD_START_TEMPLATES + ELECTIVE_TEMPLATES
)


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
    """Return all built-in templates (cold-start + elective)."""
    return list(ALL_BUILTIN_TEMPLATES)


def get_cold_start_templates() -> list[CourseTemplate]:
    """Return default cold-start course templates (`线性代数`)."""
    return list(COLD_START_TEMPLATES)


def get_elective_templates() -> list[CourseTemplate]:
    """Return default self-selected/elective course templates (`CS336`)."""
    return list(ELECTIVE_TEMPLATES)


def get_focus_topic_templates() -> list[CourseTemplate]:
    """Alias for default self-selected/elective templates."""
    return list(ELECTIVE_TEMPLATES)


def get_major_templates(
    major: str = "",
    focus_topics: Sequence[str] | None = None,
) -> list[CourseTemplate]:
    """Return default cold-start course templates plus any explicitly requested electives."""
    selected: list[CourseTemplate] = list(COLD_START_TEMPLATES)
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


def _build_preset_leaf(
    leaf_id: str,
    name: str,
    *,
    initial_rating: int,
    ceiling_mode: CeilingMode,
) -> LeafNode:
    ceiling, stage = initial_ceiling_and_stage(initial_rating, ceiling_mode)
    return LeafNode(
        id=leaf_id,
        name=name,
        mastery=initial_rating,
        ceiling=ceiling,
        stage=stage,
        last_applied_date=None,
        last_seen_at=None,
        evidence_count=0,
        notes=[],
        related_ids=[],
    )


def build_course_from_template(
    template: CourseTemplate,
    initial_rating: int | str,
    *,
    origin: CourseOrigin | str | None = None,
    ceiling_mode: CeilingMode | str | None = None,
) -> Course:
    """Instantiate a Course from a template, directly creating all preset L4 LeafNodes."""
    rating = resolve_initial_rating(initial_rating)
    resolved_origin = (
        CourseOrigin(origin) if origin is not None else template.default_origin
    )
    resolved_mode = (
        CeilingMode(ceiling_mode)
        if ceiling_mode is not None
        else (
            CeilingMode.FULL
            if resolved_origin == CourseOrigin.COLD_START
            else template.default_ceiling_mode
        )
    )

    modules: list[ModuleNode] = []
    for mod_tpl in template.modules:
        used_leaf_ids: set[str] = set()
        leaves: list[LeafNode] = []
        for concept in mod_tpl.concepts:
            leaf_id = make_unique_id(slugify_id(concept, prefix="leaf"), used_leaf_ids)
            used_leaf_ids.add(leaf_id)
            leaves.append(
                _build_preset_leaf(
                    leaf_id,
                    concept,
                    initial_rating=rating,
                    ceiling_mode=resolved_mode,
                )
            )
        modules.append(
            ModuleNode(
                id=mod_tpl.id,
                name=mod_tpl.name,
                prior=rating,
                computed_mastery=rating,
                children=leaves,
            )
        )

    return Course(
        course_id=template.course_id,
        discipline=template.discipline,
        name=template.name,
        origin=resolved_origin,
        ceiling_mode=resolved_mode,
        initial_rating=rating,
        computed_mastery=rating,
        modules=modules,
        sources=list(template.sources),
    )


def build_cold_start_course(
    template: CourseTemplate,
    initial_rating: int | str,
) -> Course:
    """Instantiate a cold-start Course (`origin='cold_start', ceiling_mode='full'`)."""
    return build_course_from_template(
        template,
        initial_rating,
        origin=CourseOrigin.COLD_START,
        ceiling_mode=CeilingMode.FULL,
    )


def build_elective_course(
    template: CourseTemplate,
    initial_rating: int | str,
    *,
    ceiling_mode: CeilingMode | str = CeilingMode.A2,
) -> Course:
    """Instantiate an elective/added Course (`origin='added', ceiling_mode='a2'`)."""
    return build_course_from_template(
        template,
        initial_rating,
        origin=CourseOrigin.ADDED,
        ceiling_mode=ceiling_mode,
    )


def build_custom_course(
    *,
    discipline: str,
    name: str,
    initial_rating: int | str,
    modules: Sequence[str | tuple[str, str] | Mapping[str, Any]],
    course_id: str | None = None,
    origin: CourseOrigin | str = CourseOrigin.ADDED,
    ceiling_mode: CeilingMode | str | None = None,
    sources: Sequence[str] = (),
) -> Course:
    """Build a custom Course from module names, `(id, name)` specs, or `{id, name, concepts}` dicts.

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
    built_modules: list[ModuleNode] = []
    for item in modules:
        concepts: Sequence[str] = ()
        if isinstance(item, Mapping):
            mod_name = str(item["name"]).strip()
            raw_id = str(item.get("id", "")).strip()
            concepts = [str(c).strip() for c in item.get("concepts", [])]
            mod_id = make_unique_id(
                raw_id or slugify_id(mod_name, prefix="mod"),
                used_mod_ids,
            )
        elif isinstance(item, tuple):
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

        used_leaf_ids: set[str] = set()
        leaves: list[LeafNode] = []
        for concept in concepts:
            if not concept:
                raise ValueError(f"Empty concept under module {mod_name!r}")
            leaf_id = make_unique_id(slugify_id(concept, prefix="leaf"), used_leaf_ids)
            used_leaf_ids.add(leaf_id)
            leaves.append(
                _build_preset_leaf(
                    leaf_id,
                    concept,
                    initial_rating=rating,
                    ceiling_mode=resolved_mode,
                )
            )

        built_modules.append(
            ModuleNode(
                id=mod_id,
                name=mod_name,
                prior=rating,
                computed_mastery=rating,
                children=leaves,
            )
        )

    return Course(
        course_id=resolved_course_id,
        discipline=discipline.strip(),
        name=name.strip(),
        origin=resolved_origin,
        ceiling_mode=resolved_mode,
        initial_rating=rating,
        computed_mastery=rating,
        modules=built_modules,
        sources=list(sources),
    )


def validate_and_build_course_spec(
    spec: Mapping[str, Any],
    *,
    rating_override: int | str | None = None,
    origin_override: CourseOrigin | str | None = None,
    ceiling_mode_override: CeilingMode | str | None = None,
) -> Course:
    """Strictly validate a web-researched course curriculum spec and build a Course.

    Anti-drift guardrails enforced deterministically in Python:
    - 1..12 conceptual L3 modules (rejects chronological Week/Lecture/Assignment names)
    - 1..12 atomic L4 concepts per module, <= 100 concepts per course, <= 48 chars each
    - Cross-module MECE deduplication (no duplicate concept names across modules)
    - Course-level 5-tier rating only (0/10/30/60/90; rejects 100/精通)
    """
    if not isinstance(spec, Mapping):
        raise ValueError("Course spec must be a JSON object")

    name = str(spec.get("name", "")).strip()
    discipline = str(spec.get("discipline", "")).strip()
    if not name:
        raise ValueError("Course spec requires non-empty 'name'")
    if "/" in name:
        raise ValueError(f"Course name {name!r} cannot contain '/'")
    if not discipline:
        raise ValueError("Course spec requires non-empty 'discipline'")
    if "/" in discipline:
        raise ValueError(f"Discipline {discipline!r} cannot contain '/'")

    raw_course_id = spec.get("course_id")
    if raw_course_id is not None:
        cid_str = str(raw_course_id).strip()
        if "/" in cid_str or "\\" in cid_str or ".." in cid_str:
            raise ValueError(f"Invalid course_id {cid_str!r}: unsafe path characters")

    raw_rating = (
        rating_override
        if rating_override is not None
        else spec.get("initial_rating", spec.get("rating"))
    )
    if raw_rating is None:
        raise ValueError("Course spec requires 'initial_rating' (0/10/30/60/90)")
    rating = resolve_initial_rating(raw_rating)

    raw_origin = (
        origin_override
        if origin_override is not None
        else spec.get("origin", CourseOrigin.ADDED.value)
    )
    origin = CourseOrigin(raw_origin)

    raw_mode = (
        ceiling_mode_override
        if ceiling_mode_override is not None
        else spec.get(
            "ceiling_mode",
            CeilingMode.FULL.value
            if origin == CourseOrigin.COLD_START
            else CeilingMode.A2.value,
        )
    )
    ceiling_mode = CeilingMode(raw_mode)

    raw_modules = spec.get("modules")
    if not isinstance(raw_modules, list) or not raw_modules:
        raise ValueError("Course spec requires a non-empty 'modules' list")
    if len(raw_modules) > MAX_SPEC_MODULES:
        raise ValueError(
            f"Too many L3 modules ({len(raw_modules)} > {MAX_SPEC_MODULES}); "
            "consolidate into 5~10 conceptual themes"
        )

    seen_module_names: set[str] = set()
    seen_concepts: dict[str, str] = {}
    total_concepts = 0
    normalized_modules: list[dict[str, Any]] = []

    for idx, mod in enumerate(raw_modules):
        if not isinstance(mod, Mapping):
            raise ValueError(f"modules[{idx}] must be an object with 'name' and 'concepts'")
        mod_name = str(mod.get("name", "")).strip()
        if not mod_name:
            raise ValueError(f"modules[{idx}] missing non-empty 'name'")
        if "/" in mod_name:
            raise ValueError(f"Module name {mod_name!r} cannot contain '/'")
        if _CHRONOLOGICAL_MODULE_RE.search(mod_name):
            raise ValueError(
                f"Module name {mod_name!r} looks chronological/administrative "
                "(e.g. Week/Lecture/Assignment). Reorganize by conceptual theme."
            )
        mod_key = _normalize_lookup(mod_name)
        if mod_key in seen_module_names:
            raise ValueError(f"Duplicate L3 module name: {mod_name!r}")
        seen_module_names.add(mod_key)

        raw_concepts = mod.get("concepts")
        if not isinstance(raw_concepts, list) or not raw_concepts:
            raise ValueError(f"Module {mod_name!r} must include a non-empty 'concepts' list")
        if len(raw_concepts) > MAX_CONCEPTS_PER_MODULE:
            raise ValueError(
                f"Module {mod_name!r} has {len(raw_concepts)} concepts "
                f"(max {MAX_CONCEPTS_PER_MODULE}); keep 4~8 atomic core concepts per module"
            )

        clean_concepts: list[str] = []
        for concept in raw_concepts:
            c_name = " ".join(str(concept).strip().split())
            if not c_name:
                raise ValueError(f"Empty concept in module {mod_name!r}")
            if "/" in c_name:
                raise ValueError(
                    f"Concept {c_name!r} in module {mod_name!r} cannot contain '/'"
                )
            if len(c_name) > MAX_CONCEPT_NAME_LEN:
                raise ValueError(
                    f"Concept {c_name!r} exceeds {MAX_CONCEPT_NAME_LEN} chars; "
                    "use concise atomic terminology instead of full sentences"
                )
            c_key = _normalize_lookup(c_name)
            if c_key in seen_concepts:
                raise ValueError(
                    f"Duplicate concept {c_name!r} across modules "
                    f"({seen_concepts[c_key]!r} vs {mod_name!r}); keep concepts MECE"
                )
            seen_concepts[c_key] = mod_name
            clean_concepts.append(c_name)
            total_concepts += 1

        normalized_modules.append(
            {
                "id": str(mod.get("id", "")).strip(),
                "name": mod_name,
                "concepts": clean_concepts,
            }
        )

    if total_concepts > MAX_TOTAL_CONCEPTS:
        raise ValueError(
            f"Course has {total_concepts} concepts (max {MAX_TOTAL_CONCEPTS}); "
            "trim to 25~65 high-signal core concepts"
        )

    raw_sources = spec.get("sources", [])
    if not isinstance(raw_sources, list):
        raise ValueError("'sources' must be a list of URLs or references")
    sources: list[str] = []
    for raw_src in raw_sources:
        cleaned_src = str(raw_src).strip()
        if not cleaned_src:
            continue
        if "grounding-api-redirect" in cleaned_src:
            raise ValueError(
                f"Source URL {cleaned_src!r} is a search redirect link; "
                "use the canonical original URL instead"
            )
        sources.append(cleaned_src)

    return build_custom_course(
        course_id=spec.get("course_id"),
        discipline=discipline,
        name=name,
        initial_rating=rating,
        modules=normalized_modules,
        origin=origin,
        ceiling_mode=ceiling_mode,
        sources=sources,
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
