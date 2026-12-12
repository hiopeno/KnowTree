"""Built-in course templates and anti-drift curriculum spec builder for KnowTree.

Built-in templates are intentionally minimal and high-signal:
- Cold-start default (`origin="cold_start", ceiling_mode="full"`):
  - `线性代数` (`math_linear_algebra`) — 7 L3 modules, 40 L4 leaf concepts
- Elective / self-selected defaults (`origin="added", ceiling_mode="a2"`):
  - `CS336` (`cs336_llm_scratch`, Stanford CS336: Language Modeling from Scratch) —
    8 L3 modules, 48 L4 leaf concepts
  - `Learn Claude Code` (`learn_claude_code`, shareAI-lab/learn-claude-code) —
    17 L3 modules (`s01`–`s17`), 69 L4 leaf concepts
  - `CMU 11-768` (`cmu_11768_ai_agents`, CMU 11-768: AI Agents) —
    22 L3 modules (official Fall 2026 topics), 88 L4 leaf concepts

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

MAX_SPEC_MODULES: int = 30
MAX_CONCEPTS_PER_MODULE: int = 12
MAX_TOTAL_CONCEPTS: int = 200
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

LEARN_CLAUDE_CODE_TEMPLATE = CourseTemplate(
    course_id="learn_claude_code",
    discipline="大模型与系统前沿",
    name="Learn Claude Code",
    default_origin=CourseOrigin.ADDED,
    default_ceiling_mode=CeilingMode.A2,
    aliases=(
        "learn claude code",
        "learn-claude-code",
        "shareAI-lab/learn-claude-code",
        "LCC",
    ),
    sources=(
        "https://github.com/shareAI-lab/learn-claude-code",
        "https://learn.shareai.run/",
    ),
    modules=(
        ModuleTemplate(
            id="s01_agent_loop",
            name="s01 智能体核心循环（Agent Loop）",
            concepts=(
                "单一主循环与模型驱动哲学（Model + Harness）",
                "停止原因判定（stop_reason 与 tool_use 分支）",
                "消息历史追加与工具结果回灌（tool_result）",
                "极简 Bash 工具执行与输出截断控制",
            ),
        ),
        ModuleTemplate(
            id="s02_tool_use",
            name="s02 工具调用与分发（Tool Use）",
            concepts=(
                "统一工具分发映射表（TOOL_HANDLERS）",
                "循环不变性与增量工具注册扩展模式",
                "原生文件读写与精确编辑工具原语",
                "工具参数校验与工作区路径安全解析",
            ),
        ),
        ModuleTemplate(
            id="s03_permission",
            name="s03 权限边界与审批（Permission）",
            concepts=(
                "工具权限规则表与分级放行策略（PermissionRule）",
                "双层权限校验闸门（路径边界与高危命令拦截）",
                "敏感操作人工审批流程（Approval Gate）",
                "只读约束与最小权限边界设计",
            ),
        ),
        ModuleTemplate(
            id="s04_hooks",
            name="s04 生命周期钩子（Hooks）",
            concepts=(
                "外围挂钩与主循环零侵入设计原则",
                "工具调用前后回调（PreToolUse 与 PostToolUse）",
                "钩子按注册顺序链式执行与短路拦截",
                "基于钩子的日志审计与输入输出校验注入",
            ),
        ),
        ModuleTemplate(
            id="s05_todo_write",
            name="s05 显式待办规划（TodoWrite）",
            concepts=(
                "显式待办清单（TodoWrite）与防注意力漂移",
                "任务状态机与单进行中约束（in_progress）",
                "未更新计划自动提醒机制（Nag Reminder）",
                "先规划后执行的渐进式步骤推进",
            ),
        ),
        ModuleTemplate(
            id="s06_subagent",
            name="s06 子智能体与上下文隔离（Subagent）",
            concepts=(
                "子智能体独立消息数组与上下文隔离",
                "探索型子任务委派与最终摘要单条回传",
                "父子智能体工具集裁剪与递归深度控制",
                "主上下文抗污染与子对话生命周期回收",
            ),
        ),
        ModuleTemplate(
            id="s07_skill_loading",
            name="s07 技能按需加载（Skill Loading）",
            concepts=(
                "两层按需技能加载架构（目录索引与正文分离）",
                "SKILL.md 与 YAML Frontmatter 元数据扫描",
                "工具结果注入式知识按需挂载",
                "系统提示词瘦身与领域能力动态扩展",
            ),
        ),
        ModuleTemplate(
            id="s08_context_compact",
            name="s08 上下文压缩（Context Compact）",
            concepts=(
                "单条工具输出预算控制（tool_result_budget）",
                "结构锚点保留式历史裁剪（snip_compact）",
                "轮前静默微压缩（micro_compact 占位替换）",
                "阈值触发自动摘要压缩与完整转录落盘",
            ),
        ),
        ModuleTemplate(
            id="s09_memory",
            name="s09 跨会话持久记忆（Memory）",
            concepts=(
                "会话外文件化持久记忆与索引目录设计",
                "相关记忆按需检索与选择性召回（Selection）",
                "交互事实抽取与偏好沉淀（Extraction）",
                "记忆去重、过期淘汰与定期整合（Consolidation）",
            ),
        ),
        ModuleTemplate(
            id="s10_task_system",
            name="s10 持久化任务图系统（Task System）",
            concepts=(
                "文件持久化任务记录（TaskRecord）与 CRUD 操作",
                "有向任务依赖图（blockedBy 与 blocks 关系）",
                "任务负责人归属（owner）与状态流转持久化",
                "前置任务完成后下游依赖自动解锁",
            ),
        ),
        ModuleTemplate(
            id="s11_background_tasks",
            name="s11 后台异步任务（Background Tasks）",
            concepts=(
                "耗时命令守护线程化与非阻塞并发执行",
                "线程安全后台任务状态表与输出捕获",
                "异步完成通知队列（Notification Queue）",
                "新一轮推理前自动排空通知并注入上下文",
            ),
        ),
        ModuleTemplate(
            id="s12_cron_scheduler",
            name="s12 定时任务调度器（Cron Scheduler）",
            concepts=(
                "进程内五段 Cron 表达式解析与时间触发",
                "持久化定时计划队列与会话级触发上限",
                "空闲窗口安全唤醒与提示词自动注入主循环",
                "定时作业生命周期管理（创建、列举与取消）",
            ),
        ),
        ModuleTemplate(
            id="s13_agent_teams",
            name="s13 多智能体团队协同（Agent Teams）",
            concepts=(
                "持久化团队成员（Teammate）与角色分工拓扑",
                "基于 JSONL 收件箱（Inbox）的异步消息总线",
                "类型化协商协议（优雅关闭与计划审批握手）",
                "空闲轮询与基于任务看板的原子任务认领",
                "任务标识绑定 Git Worktree 的并行目录隔离",
            ),
        ),
        ModuleTemplate(
            id="s14_mcp_plugin",
            name="s14 模型上下文协议与插件（MCP Plugin）",
            concepts=(
                "MCP 客户端接入与外部服务器工具动态发现",
                "多服务命名空间隔离与工具名冲突消解",
                "外部工具统一汇入工具池与权限钩子复用",
                "插件化能力封装与多传输通道路由",
            ),
        ),
        ModuleTemplate(
            id="s15_integrated_harness",
            name="s15 统一集成框架（Integrated Harness）",
            concepts=(
                "多子系统收束于单一主循环的集成架构",
                "统一运行时上下文（Runtime Context）状态装配",
                "权限、钩子、压缩、记忆与任务协同调度",
                "团队、定时任务与 MCP 工具端到端闭环运转",
            ),
        ),
        ModuleTemplate(
            id="s16_workflow_runtime",
            name="s16 工作流运行时（Workflow Runtime）",
            concepts=(
                "代码化固定编排与模型单步决策职责解耦",
                "工作流生命周期事件与进度可观测机制",
                "可持久化执行日志（Journal）与断点恢复",
                "面向服务化与后台宿主的可嵌入运行时接口",
            ),
        ),
        ModuleTemplate(
            id="s17_goal_loop",
            name="s17 目标收口循环（Goal Loop）",
            concepts=(
                "单轮停机与任务目标真正达成之差异辨析",
                "会话级停机钩子（Stop Hook）与目标闸门",
                "独立评估器（Evaluator）对话审查与自动续跑",
                "目标达成清空、不可达判定与失败超限止损",
            ),
        ),
    ),
)

CMU_11768_TEMPLATE = CourseTemplate(
    course_id="cmu_11768_ai_agents",
    discipline="大模型与系统前沿",
    name="CMU 11-768",
    default_origin=CourseOrigin.ADDED,
    default_ceiling_mode=CeilingMode.A2,
    aliases=(
        "CMU 11768",
        "CMU 11-768",
        "11-768",
        "11768",
        "CMU AI Agents",
        "cmu-agents",
    ),
    sources=(
        "https://www.cmu-agents.com/",
        "https://github.com/cmu-agents",
    ),
    modules=(
        ModuleTemplate(
            id="agent_foundations_and_loop",
            name="智能体基础与执行循环（What Is an Agent）",
            concepts=(
                "智能体定义与环境状态观测动作奖励建模",
                "ReAct 观察推理行动循环与终止条件",
                "模型训练路径与执行框架工程（Harness）权衡",
                "智能体系统栈（执行框架、沙箱与评测器）",
            ),
        ),
        ModuleTemplate(
            id="tool_use",
            name="语言模型工具调用（Tool Use）",
            concepts=(
                "函数调用接口定义与结构化参数解析",
                "语法约束解码与工具调用格式可靠性",
                "OpenAPI 规范、REST 接口与命令行工具封装",
                "模型上下文协议（MCP）宿主与服务器集成",
            ),
        ),
        ModuleTemplate(
            id="context_management",
            name="长上下文建模与上下文管理（Context Management）",
            concepts=(
                "多步轨迹上下文膨胀与长程注意力退化",
                "KV 缓存前缀复用与长上下文推理效率",
                "上下文压缩（Compaction）与历史轨迹摘要",
                "稀疏注意力、线性注意力与窗口预算管理",
            ),
        ),
        ModuleTemplate(
            id="skills_and_memory",
            name="记忆架构与可复用技能（Skills & Memory）",
            concepts=(
                "短期工作记忆与跨任务长期记忆分层",
                "程序化技能封装（说明书、脚本与参考文档）",
                "渐进式披露（Progressive Disclosure）按需加载",
                "经验归纳与自演化智能体技能自主编写",
            ),
        ),
        ModuleTemplate(
            id="planning_and_decomposition",
            name="任务规划、分解与协同（Planning & Decomposition）",
            concepts=(
                "显式可修订计划（文本、代码与依赖图表示）",
                "目标层级分解与规划器执行器解耦架构",
                "基于环境反馈的动态重规划与错误恢复",
                "子任务委派与多角色工作流协调机制",
            ),
        ),
        ModuleTemplate(
            id="coding_agents",
            name="软件工程与编程智能体（Coding Agents）",
            concepts=(
                "多文件代码库理解与定位编辑验证闭环",
                "终端交互、补丁生成与自动化单元测试回归",
                "编程模型中训练（代码填充与跨文件长上下文）",
                "只读规划模式（Plan Mode）与人工审查执行流",
            ),
        ),
        ModuleTemplate(
            id="computer_use_gui_agents",
            name="计算机操作与 GUI 智能体（Computer Use Agents）",
            concepts=(
                "视觉语言界面感知与 GUI 元素坐标接地",
                "屏幕截图、无障碍树与混合观测空间表示",
                "跨应用鼠标键盘动作空间与操作系统级控制",
                "长时程桌面网页任务状态追踪与恢复",
            ),
        ),
        ModuleTemplate(
            id="deep_research_agents",
            name="深度研究智能体（Deep Research Agents）",
            concepts=(
                "开放域复杂问题分解与多轮迭代网络检索",
                "跨网页多文档阅读、证据提取与信息去重",
                "不确定性感知与自适应查询改写策略",
                "长篇研究报告结构化综合与细粒度引文溯源",
            ),
        ),
        ModuleTemplate(
            id="agent_evaluation",
            name="智能体评测与验证器设计（Agent Evaluation）",
            concepts=(
                "交互式环境基准打包与可复现任务封装（Harbor）",
                "确定性规则验证器与模型裁判（LLM-as-a-Judge）",
                "多模态结果产物校验与轨迹错误家族归因",
                "评测对齐指标与马修斯相关系数（MCC）",
            ),
        ),
        ModuleTemplate(
            id="supervised_fine_tuning",
            name="智能体监督微调（Supervised Fine-Tuning）",
            concepts=(
                "多步轨迹示范数据构建与动作观测序列格式化",
                "拒绝采样与成功轨迹过滤合成微调数据",
                "行为克隆中的分布偏移与曝光偏差问题",
                "仅对助手动作词元计算损失的掩码微调",
            ),
        ),
        ModuleTemplate(
            id="rl_basics",
            name="智能体强化学习基础（RL Basics）",
            concepts=(
                "从离线监督微调到在线策略强化学习的演进",
                "策略梯度估计器（REINFORCE）与基线方差缩减",
                "强化自训练（ReST）与迭代离线在线采样",
                "群组相对策略优化（GRPO）基础目标与优势估计",
            ),
        ),
        ModuleTemplate(
            id="advanced_rl_algorithms",
            name="进阶智能体强化学习算法（Advanced RL）",
            concepts=(
                "稀疏任务结果奖励与稠密过程信用分配",
                "多轮工具轨迹的 PPO 价值函数与策略更新",
                "奖励黑客、探索坍缩与在线分布漂移防治",
                "重要性采样裁剪、课程学习与在线策略蒸馏",
            ),
        ),
        ModuleTemplate(
            id="rl_systems",
            name="强化学习训练系统与基础设施（RL Systems）",
            concepts=(
                "推理采样引擎与策略训练引擎解耦架构",
                "群组采样前缀共享（RadixAttention 与 APC）",
                "迭代级连续批处理与异步环境并行采样",
                "动态策略下的投机解码衰减与激活检查点权衡",
            ),
        ),
        ModuleTemplate(
            id="safety_sandboxing_credentials",
            name="智能体安全、沙箱与凭证管理（Safety & Sandboxing）",
            concepts=(
                "直接与间接提示词注入攻击面与防御边界",
                "容器与微虚拟机（Firecracker）执行隔离沙箱",
                "最小权限凭证代理与作用域令牌安全管理",
                "运行时动作护栏与高风险操作人工审批触发器",
            ),
        ),
        ModuleTemplate(
            id="openhands_framework",
            name="OpenHands 智能体平台与架构实践",
            concepts=(
                "事件流架构与动作观测异步状态机设计",
                "可插拔容器化运行时与多工具执行沙箱集成",
                "OpenHands 智能体执行循环与工程落地教训",
                "基于 OpenHands 的开放安全评测（OpenAgentSafety）",
            ),
        ),
        ModuleTemplate(
            id="langgraph_framework",
            name="LangGraph 状态图编排框架",
            concepts=(
                "有向图节点边建模与显式状态机工作流",
                "条件分支路由与有界循环控制流编排",
                "状态检查点持久化、断点续跑与时间回溯",
                "图执行中断机制与人机协同状态恢复",
            ),
        ),
        ModuleTemplate(
            id="observability_and_monitoring",
            name="可观测性与在线监控（Observability & Monitoring）",
            concepts=(
                "多步智能体轨迹全链路追踪与结构化遥测",
                "词元成本、延迟瓶颈与工具调用失败剖析",
                "在线异常行为检测与生产级运行监控告警",
                "线上失败轨迹回放、错误聚类与迭代调试",
            ),
        ),
        ModuleTemplate(
            id="agents_and_future_of_work",
            name="智能体与未来工作形态（Future of Work）",
            concepts=(
                "真实职场任务基准与实验室评测差距（TheAgentCompany）",
                "工作流自动化替代与人机能力增强边界",
                "知识工作任务可委派性评估与组织流程重构",
                "智能体大规模部署的经济效率与劳动力影响",
            ),
        ),
        ModuleTemplate(
            id="multi_agent_interaction",
            name="多智能体交互与博弈（Multi-Agent Interaction）",
            concepts=(
                "多智能体通信协议与信息共享拓扑结构",
                "合作、竞争与混合动机下的策略博弈动态",
                "多智能体辩论、交叉审查与集体推理增益",
                "群体交互中的级联误差与涌现协调行为",
            ),
        ),
        ModuleTemplate(
            id="human_agent_interaction",
            name="人机协同与交互范式（Human-Agent Interaction）",
            concepts=(
                "混合主动交互与不确定场景下的主动澄清",
                "人在回路（Human-in-the-Loop）干预与控制权交接",
                "用户意图对齐、偏好学习与实时反馈融合",
                "智能体自主权分级、可解释性与委托信任校准",
            ),
        ),
        ModuleTemplate(
            id="reranking_and_critic_models",
            name="候选重排序与评判模型（Reranking & Critic Models）",
            concepts=(
                "测试时算力缩放与多轨迹重复采样策略",
                "结果验证器与过程评判模型（Critic）设计",
                "多候选轨迹重排序与最佳样本选择（Best-of-N）",
                "过程奖励模型与步级轨迹打分校准",
            ),
        ),
        ModuleTemplate(
            id="tree_search",
            name="推理时树搜索（Tree Search for Agents）",
            concepts=(
                "基于环境状态建模的智能体搜索空间构建",
                "最佳优先搜索与蒙特卡洛树搜索（MCTS）",
                "思维树（ToT）与搜索流（Stream of Search）",
                "价值函数引导的分支扩展、回溯与剪枝策略",
            ),
        ),
    ),
)

COLD_START_TEMPLATES: tuple[CourseTemplate, ...] = (LINEAR_ALGEBRA_TEMPLATE,)
ELECTIVE_TEMPLATES: tuple[CourseTemplate, ...] = (
    CS336_TEMPLATE,
    LEARN_CLAUDE_CODE_TEMPLATE,
    CMU_11768_TEMPLATE,
)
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
    """Return default self-selected/elective course templates (`CS336`, `Learn Claude Code`, `CMU 11-768`)."""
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
    - 1..30 L3 modules faithfully aligned to the course's official directory (rejects
      calendar/administrative noise like Week/Lecture/Assignment/Midterm)
    - 1..12 atomic L4 concepts per module, <= 200 concepts per course, <= 48 chars each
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
            "follow the course's official chapter/session directory within 30 modules"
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
            "keep concise high-signal core concepts per module"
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
