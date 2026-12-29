(() => {
  'use strict';

  /* ---------- Dual Theme Switcher (Light: Plan A / Dark: Plan C) ---------- */
  const rootEl = document.documentElement;
  const themeButtons = document.querySelectorAll('[data-set-theme]');
  let transitionTimer = null;

  function syncThemeUI(theme) {
    themeButtons.forEach((btn) => {
      const active = btn.dataset.setTheme === theme;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-pressed', String(active));
    });
  }

  function applyTheme(theme, animate) {
    const next = theme === 'dark' ? 'dark' : 'light';
    if (animate) {
      rootEl.classList.add('theme-transitioning');
      clearTimeout(transitionTimer);
      transitionTimer = setTimeout(() => {
        rootEl.classList.remove('theme-transitioning');
      }, 320);
    }
    rootEl.setAttribute('data-theme', next);
    syncThemeUI(next);
    try {
      localStorage.setItem('onetree-theme', next);
    } catch (_) {}
  }

  syncThemeUI(rootEl.getAttribute('data-theme') || 'light');

  themeButtons.forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = btn.dataset.setTheme;
      if (target !== rootEl.getAttribute('data-theme')) {
        applyTheme(target, true);
      }
    });
  });

  /* ---------- Variant 2: Interactive 3-Act Stacked Paper Deck ---------- */
  const deckWrap = document.querySelector('[data-deck]');
  const deckCards = Array.from(document.querySelectorAll('[data-deck-card]'));
  const deckTabs = document.querySelectorAll('[data-deck-go]');
  const deckExpandBtn = document.querySelector('[data-deck-expand]');
  let deckIndex = 0;

  function renderDeck() {
    if (!deckCards.length) return;
    deckCards.forEach((card, i) => {
      const rel = (i - deckIndex + deckCards.length) % deckCards.length;
      card.classList.remove('pos-front', 'pos-mid', 'pos-back');
      card.classList.add(rel === 0 ? 'pos-front' : rel === 1 ? 'pos-mid' : 'pos-back');
    });
    deckTabs.forEach((tab) => {
      const active = Number(tab.dataset.deckGo) === deckIndex;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', String(active));
    });
  }

  deckCards.forEach((card, i) => {
    const activate = () => {
      if (deckWrap && deckWrap.classList.contains('is-expanded')) return;
      deckIndex = i === deckIndex ? (deckIndex + 1) % deckCards.length : i;
      renderDeck();
    };
    card.addEventListener('click', activate);
    card.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        activate();
      } else if (e.key === 'ArrowRight') {
        deckIndex = (deckIndex + 1) % deckCards.length;
        renderDeck();
      } else if (e.key === 'ArrowLeft') {
        deckIndex = (deckIndex - 1 + deckCards.length) % deckCards.length;
        renderDeck();
      }
    });
  });

  deckTabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      if (deckWrap && deckWrap.classList.contains('is-expanded')) {
        deckWrap.classList.remove('is-expanded');
        if (deckExpandBtn) {
          deckExpandBtn.setAttribute('aria-expanded', 'false');
          deckExpandBtn.textContent = '展开三幕全文';
        }
      }
      deckIndex = Number(tab.dataset.deckGo);
      renderDeck();
    });
  });

  if (deckExpandBtn && deckWrap) {
    deckExpandBtn.addEventListener('click', () => {
      const expanded = deckWrap.classList.toggle('is-expanded');
      deckExpandBtn.setAttribute('aria-expanded', String(expanded));
      deckExpandBtn.textContent = expanded ? '收起' : '展开三幕全文';
    });
  }

  renderDeck();

  /* ---------- Scenarios 1 & 2: Native ChatGPT Thinking & Skill Toggles ---------- */
  document.querySelectorAll('[data-cg-thought-toggle]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const box = btn.closest('[data-cg-thought]');
      if (!box) return;
      const open = box.classList.toggle('is-open');
      btn.setAttribute('aria-expanded', String(open));
    });
  });

  const syncCard = document.querySelector('[data-sync-card]');
  const syncToggle = document.querySelector('[data-sync-toggle]');
  if (syncCard && syncToggle) {
    syncToggle.addEventListener('click', () => {
      const open = syncCard.classList.toggle('is-open');
      syncToggle.setAttribute('aria-expanded', String(open));
    });
  }

  /* ---------- Scenario 2: Native Follow-up Quick Replies ---------- */
  const followupEl = document.querySelector('[data-cg-followup]');
  const suggestionsEl = document.querySelector('[data-cg-suggestions]');
  const resetBtn = document.querySelector('[data-cg-reset]');
  const replyButtons = document.querySelectorAll('[data-cg-reply]');

  const guardrailReplies = {
    adopt: {
      user: '采纳轻量 Trace 方案，开始实施',
      tool: 'OneTree · 更新知识树',
      toolNote: '写入「Agent 轻量 Trace 与快照开销权衡」（0 → 10 · 初次建立判断边界）。',
      answer: '好的，我按「轻量 Span Trace + 异常按需快照」开始接入：主链路仅异步上报每步耗时、Token 与工具名，超过阈值或报错时才抓取最小输入快照；验收指标一并附在 PR 说明里。'
    },
    explain: {
      user: '先展开讲讲这 3 条验收知识',
      tool: 'OneTree · 更新知识树',
      toolNote: '已标记为深入讲解模式，完成后将「Agent 可观测性分层」同步沉淀至知识树。',
      answer: '没问题，核心就一句心法：<strong>性能优化看“汇总计时（Span）”，故障复现看“最小快照（Snapshot）”</strong>。先把两类数据拆开，主链路开销通常能从秒级降到几毫秒，定位瓶颈反而更干净。'
    }
  };

  replyButtons.forEach((btn) => {
    btn.addEventListener('click', () => {
      const data = guardrailReplies[btn.dataset.cgReply];
      if (!data || !followupEl) return;
      followupEl.innerHTML = `
        <div class="cg-turn-user">
          <div class="cg-user-pill">${data.user}</div>
        </div>
        <div class="cg-turn-ai">
          <div class="cg-thought is-open">
            <div class="cg-thought-body" style="display:flex">
              <div class="cg-step">
                <span class="cg-tool-chip">${data.tool}</span>
                <p>${data.toolNote}</p>
              </div>
            </div>
          </div>
          <div class="cg-prose"><p>${data.answer}</p></div>
        </div>
      `;
      followupEl.hidden = false;
      if (suggestionsEl) suggestionsEl.hidden = true;
      if (resetBtn) resetBtn.hidden = false;
    });
  });

  if (resetBtn && followupEl) {
    resetBtn.addEventListener('click', () => {
      followupEl.hidden = true;
      followupEl.innerHTML = '';
      if (suggestionsEl) suggestionsEl.hidden = false;
      resetBtn.hidden = true;
    });
  }

  /* ---------- Scenario 3: GitHub Trending-Style Open Knowledge Tree Plaza ---------- */
  const plazaTrees = [
    {
      id: 'cs336',
      slug: 'cs336-llm-systems',
      title: 'CS 336 知识树',
      tagline: '从 HBM 带宽墙、FlashAttention 到分布式并行，附 31 条一线推理集群踩坑与直觉笔记',
      category: '大模型系统',
      author: 'kylin_sys',
      avatar: 'K',
      edu: '清华大学计算机系硕士',
      exp: '一线大厂 LLM 推理引擎高级研发工程师',
      bio: '按 Stanford CS336 完整跟学并结合线上推理集群调优经验沉淀而成，重点保留了显存带宽、并行切分与算子融合里我亲手踩过的坑与直觉总结。',
      stats: ['128 个节点', '46 条感悟', '31 条误区', '本周 +6 更新'],
      outlineSummary: '4 大模块 · 128 节点',
      likes: 1284,
      downloads: 4620,
      weeklyStars: 486,
      updatedLabel: '2 小时前更新',
      updatedHours: 2,
      trend: [16, 19, 14, 21, 18, 29, 68, 94, 82, 76, 88, 79],
      outline: [
        {
          code: '01',
          name: 'GPU 硬件体系与算子优化',
          count: 34,
          avg: 82,
          items: [
            { name: 'FlashAttention · 在线 Softmax 分块重标定', score: 85, insight: true, mis: true },
            { name: 'HBM 带宽墙与 Roofline 算术强度分析', score: 80, insight: true, mis: false },
            { name: 'Triton 分块加载与算子融合实战', score: 75, insight: false, mis: true }
          ]
        },
        {
          code: '02',
          name: '分布式并行与集合通信',
          count: 32,
          avg: 78,
          items: [
            { name: 'ZeRO-1/2/3 优化器与参数显存切分', score: 85, insight: true, mis: false },
            { name: '张量并行（TP）与 AllReduce 通信瓶颈', score: 75, insight: false, mis: true },
            { name: '流水线并行（PP）与 1F1B 气泡消除', score: 70, insight: true, mis: false }
          ]
        },
        {
          code: '03',
          name: '长上下文架构与高效推理',
          count: 36,
          avg: 84,
          items: [
            { name: 'KV Cache 与 Prefill / Decode 分离部署', score: 90, insight: true, mis: true },
            { name: 'PagedAttention 分页显存块管理', score: 80, insight: true, mis: false },
            { name: '因果编码器—解码器（CED）与 SWA 协作', score: 75, insight: false, mis: false }
          ]
        },
        {
          code: '04',
          name: '预训练数据工程与后训练对齐',
          count: 26,
          avg: 68,
          items: [
            { name: 'Scaling Laws 与最优算力配比', score: 75, insight: true, mis: false },
            { name: '数据去重（MinHash LSH）与质量过滤', score: 65, insight: false, mis: true },
            { name: 'RLHF / DPO / GRPO 奖励优化权衡', score: 60, insight: true, mis: false }
          ]
        }
      ]
    },
    {
      id: 'kaoyan-408',
      slug: 'kaoyan-408-notes',
      title: '408 考研知识树',
      tagline: '数据结构 / 计组 / OS / 计网 15 年真题高频错因库，标注每道大题的致命混淆边界',
      category: '考研 408',
      author: 'charlie_408',
      avatar: 'C',
      edu: '上海交通大学计算机系拟录取硕士',
      exp: '408 统考初试 138 分 · 完整刷透近 15 年真题',
      bio: '覆盖数据结构、计组、操作系统与计网四大板块的高频考点与真题易错陷阱。每个节点都标明了真题踩坑路径，冲刺期拿来查漏补缺效率极高。',
      stats: ['164 个节点', '58 条感悟', '49 条误区', '本周 +9 更新'],
      outlineSummary: '4 大科目 · 164 节点',
      likes: 2390,
      downloads: 8940,
      weeklyStars: 412,
      updatedLabel: '5 小时前更新',
      updatedHours: 5,
      trend: [54, 62, 58, 71, 83, 66, 61, 78, 86, 74, 81, 88],
      outline: [
        {
          code: '01',
          name: '计算机组成原理 · 存储与指令流水线',
          count: 44,
          avg: 88,
          items: [
            { name: '虚拟内存 · 页表、TLB 与 Cache 联动', score: 90, insight: true, mis: true },
            { name: 'IEEE 754 浮点数规格化与舍入边界', score: 85, insight: false, mis: true },
            { name: '五级流水线冒险分类与旁路转发', score: 85, insight: true, mis: false }
          ]
        },
        {
          code: '02',
          name: '数据结构 · 树、图与查找排序',
          count: 46,
          avg: 90,
          items: [
            { name: '红黑树插入调整与 B+ 树磁盘 I/O', score: 90, insight: true, mis: false },
            { name: 'Dijkstra / Floyd 最短路与负权边条件', score: 85, insight: false, mis: true },
            { name: 'KMP 模式匹配与 nextval 推导', score: 80, insight: false, mis: true }
          ]
        },
        {
          code: '03',
          name: '操作系统 · 进程同步与文件管理',
          count: 38,
          avg: 84,
          items: [
            { name: '信号量 PV 操作经典同步与死锁避免', score: 85, insight: true, mis: true },
            { name: '页面置换（LRU / Clock）与抖动控制', score: 80, insight: true, mis: false },
            { name: '索引节点（inode）多级间接寻址计算', score: 85, insight: false, mis: false }
          ]
        },
        {
          code: '04',
          name: '计算机网络 · 传输控制与路由协议',
          count: 36,
          avg: 82,
          items: [
            { name: 'TCP 拥塞控制（慢启动 / 快恢复）', score: 90, insight: true, mis: false },
            { name: 'CIDR 路由聚合与最长前缀匹配', score: 80, insight: false, mis: true },
            { name: 'HTTP/2 多路复用与队头阻塞成因', score: 75, insight: true, mis: false }
          ]
        }
      ]
    },
    {
      id: 'mit-11768',
      slug: 'mit-11768-agents',
      title: 'MIT 11-768 知识树',
      tagline: 'Coding Agents、Harness 权限边界与 SWE-bench 失败归因，紧跟 2026 最新 Agent 工程实践',
      category: 'AI Agent',
      author: '纸箱里的猫',
      avatar: '猫',
      edu: '计算机科学博士在读（专注智能体系统）',
      exp: '曾任头部 AI Lab 研究实习生，负责多步工具调用评测',
      bio: '聚焦智能体核心循环、Harness 边界、评测基准与错误恢复机制。每次读完新论文或复现 SWE-bench 失败案例都会同步更新节点。',
      stats: ['94 个节点', '39 条感悟', '27 条误区', '本周 +5 更新'],
      outlineSummary: '4 大模块 · 94 节点',
      likes: 962,
      downloads: 3410,
      weeklyStars: 358,
      updatedLabel: '40 分钟前更新',
      updatedHours: 0.7,
      trend: [12, 15, 11, 24, 38, 29, 26, 33, 45, 58, 74, 92],
      outline: [
        {
          code: '01',
          name: '智能体核心循环与工具协议',
          count: 26,
          avg: 84,
          items: [
            { name: 'ReAct 推理—行动—观测迭代闭环', score: 90, insight: true, mis: false },
            { name: 'MCP 协议架构与 SEP 规范提案机制', score: 80, insight: true, mis: false },
            { name: '工具调用参数校验与错误自愈重试', score: 75, insight: false, mis: true }
          ]
        },
        {
          code: '02',
          name: 'Harness 工程与权限安全边界',
          count: 24,
          avg: 82,
          items: [
            { name: '智能体 Harness 组成与硬权限隔离', score: 85, insight: true, mis: true },
            { name: '轻量 Span Trace 与异常按需快照权衡', score: 80, insight: true, mis: false },
            { name: '长周期上下文压缩与记忆衰减策略', score: 75, insight: false, mis: true }
          ]
        },
        {
          code: '03',
          name: '评测基准与独立验证体系',
          count: 24,
          avg: 78,
          items: [
            { name: 'SWE-bench Verified 测试床隔离设计', score: 80, insight: true, mis: false },
            { name: '防自评偏差与红队交叉判分机制', score: 75, insight: false, mis: true },
            { name: '轨迹失败归因与回归评测集构建', score: 75, insight: true, mis: false }
          ]
        },
        {
          code: '04',
          name: '多智能体协作与强化学习微调',
          count: 20,
          avg: 66,
          items: [
            { name: 'Supervisor 与 Swarm 去中心化任务路由', score: 70, insight: true, mis: false },
            { name: '过程奖励模型（PRM）与路径搜索', score: 60, insight: false, mis: false }
          ]
        }
      ]
    },
    {
      id: 'calculus',
      slug: 'calculus-intuition',
      title: '高等数学个人感悟树',
      tagline: '不抄教材定义，用 64 条几何直觉与经典反例串通微积分、梯度优化与多元场论',
      category: '大学数学',
      author: 'epsilon_delta',
      avatar: 'ε',
      edu: '浙江大学数学科学学院拔尖班本科',
      exp: '全国大学生数学竞赛一等奖 · 校高数习题课助教',
      bio: '这棵树不抄教材定义，只记录我是怎么把 ε-δ 语言、中值定理、多元微积分与场论串成一张几何直觉网的，大一对照着学少背一半公式。',
      stats: ['112 个节点', '64 条感悟', '22 条误区', '本周 +3 更新'],
      outlineSummary: '4 大模块 · 112 节点',
      likes: 1845,
      downloads: 6190,
      weeklyStars: 264,
      updatedLabel: '昨天更新',
      updatedHours: 22,
      trend: [48, 42, 53, 46, 39, 51, 58, 49, 44, 56, 52, 61],
      outline: [
        {
          code: '01',
          name: '极限、连续与局部逼近思想',
          count: 28,
          avg: 90,
          items: [
            { name: 'ε-δ 语言与误差控制博弈直觉', score: 90, insight: true, mis: false },
            { name: '泰勒展开与局部多项式阶数匹配', score: 95, insight: true, mis: false },
            { name: '洛必达法则失效反例与等价无穷小边界', score: 85, insight: false, mis: true }
          ]
        },
        {
          code: '02',
          name: '多元函数微分与优化几何',
          count: 32,
          avg: 88,
          items: [
            { name: '梯度、方向导数与全微分可微反例', score: 90, insight: true, mis: true },
            { name: '雅可比矩阵与深度学习反向传播贯通', score: 85, insight: true, mis: false },
            { name: '海森矩阵特征值与鞍点二阶判别', score: 85, insight: true, mis: false }
          ]
        },
        {
          code: '03',
          name: '重积分、换元与曲线曲面积分',
          count: 28,
          avg: 82,
          items: [
            { name: '极坐标与球坐标换元雅可比几何缩放', score: 85, insight: true, mis: false },
            { name: '格林公式、高斯散度与斯托克斯统一视角', score: 80, insight: true, mis: true }
          ]
        },
        {
          code: '04',
          name: '无穷级数与傅里叶展开',
          count: 24,
          avg: 78,
          items: [
            { name: '正项级数敛散判别与幂级数收敛域', score: 80, insight: false, mis: true },
            { name: '傅里叶级数的正交函数空间投影本质', score: 75, insight: true, mis: false }
          ]
        }
      ]
    },
    {
      id: 'linear-algebra',
      slug: 'linear-algebra-svd',
      title: '线性代数学习记录树',
      tagline: '按 Strang 几何主线重构四个基本子空间与 SVD，无缝衔接 PCA 与 LoRA 低秩微调',
      category: '线性代数',
      author: '三行四列行列式',
      avatar: '算',
      edu: '复旦大学计算数学硕士',
      exp: 'AI 基础设施团队算法工程师（专攻低秩微调与压缩）',
      bio: '沿着 Gilbert Strang 的几何视角重构整门线代，并把矩阵分解直接连到 PCA、LoRA 与注意力低秩投影等现代 AI 场景。',
      stats: ['86 个节点', '51 条感悟', '19 条误区', '本周 +4 更新'],
      outlineSummary: '4 大模块 · 86 节点',
      likes: 1510,
      downloads: 5280,
      weeklyStars: 219,
      updatedLabel: '6 小时前更新',
      updatedHours: 6,
      trend: [24, 48, 72, 56, 41, 35, 38, 44, 59, 67, 54, 62],
      outline: [
        {
          code: '01',
          name: '向量空间、线性变换与四个子空间',
          count: 24,
          avg: 90,
          items: [
            { name: '矩阵作为空间线性变换的列视角', score: 95, insight: true, mis: false },
            { name: '四个基本子空间的正交补结构', score: 90, insight: true, mis: false },
            { name: '秩—零度定理与信息维度守恒', score: 85, insight: true, mis: false }
          ]
        },
        {
          code: '02',
          name: '正交投影与最小二乘拟合',
          count: 20,
          avg: 84,
          items: [
            { name: '列空间正交投影矩阵的幂等与对称性', score: 85, insight: true, mis: true },
            { name: 'Gram-Schmidt 正交化与 QR 分解', score: 80, insight: false, mis: false }
          ]
        },
        {
          code: '03',
          name: '特征分解、谱定理与二次型',
          count: 22,
          avg: 82,
          items: [
            { name: '特征方向不变性与动力系统演化', score: 85, insight: true, mis: false },
            { name: '实对称矩阵正交对角化与正定判别', score: 80, insight: true, mis: true }
          ]
        },
        {
          code: '04',
          name: '奇异值分解（SVD）与低秩 AI 应用',
          count: 20,
          avg: 88,
          items: [
            { name: 'SVD 旋转—缩放—再旋转几何本质', score: 90, insight: true, mis: true },
            { name: 'Eckart-Young 定理与 LoRA 内在子空间', score: 90, insight: true, mis: true },
            { name: 'Moore-Penrose 伪逆与病态方程求解', score: 80, insight: false, mis: false }
          ]
        }
      ]
    }
  ];

  let activeTreeId = plazaTrees[0].id;
  let plazaSortMode = 'trending';
  let openOutlineMods = new Set();
  const likedSet = new Set();
  const downloadedSet = new Set();

  const plazaListEl = document.querySelector('[data-plaza-list]');
  const plazaSortBtns = document.querySelectorAll('[data-plaza-sort]');
  const plazaPortalBtn = document.querySelector('[data-plaza-portal]');
  const plazaToastEl = document.querySelector('[data-plaza-toast]');
  const authorAvatarEl = document.querySelector('[data-author-avatar]');
  const authorNameEl = document.querySelector('[data-author-name]');
  const repoTitleEl = document.querySelector('[data-repo-title]');
  const plazaTreeSlugEl = document.querySelector('[data-plaza-tree-slug]');
  const authorCredsEl = document.querySelector('[data-author-creds]');
  const authorBioEl = document.querySelector('[data-author-bio]');
  const treeStatsEl = document.querySelector('[data-tree-stats]');
  const plazaLikeBtn = document.querySelector('[data-plaza-like]');
  const plazaStarLabelEl = document.querySelector('[data-plaza-star-label]');
  const plazaLikeCountEl = document.querySelector('[data-plaza-like-count]');
  const plazaDownloadBtn = document.querySelector('[data-plaza-download]');
  const plazaDownloadLabelEl = document.querySelector('[data-plaza-download-label]');
  const plazaDownloadCountEl = document.querySelector('[data-plaza-download-count]');
  const outlineSummaryEl = document.querySelector('[data-outline-summary]');
  const outlineTreeEl = document.querySelector('[data-outline-tree]');
  const outlineToggleAllBtn = document.querySelector('[data-outline-toggle-all]');

  const catDotMap = {
    '大模型系统': 'dot-llm',
    'AI Agent': 'dot-agent',
    '大学数学': 'dot-math',
    '线性代数': 'dot-math',
    '考研 408': 'dot-408'
  };

  function fmtNum(n) {
    return n.toLocaleString('en-US');
  }

  function fmtCompact(n) {
    return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
  }

  function buildTrendSparkSVG(points) {
    const w = 54;
    const h = 16;
    const padX = 2;
    const padY = 2.5;
    const coords = points.map((v, i) => {
      const x = padX + (i / (points.length - 1)) * (w - padX * 2);
      const y = h - padY - (v / 100) * (h - padY * 2);
      return [x, y];
    });
    const d = coords.map((p, i) => `${i === 0 ? 'M' : 'L'}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' ');
    const area = `${d} L${coords[coords.length - 1][0].toFixed(1)} ${h} L${coords[0][0].toFixed(1)} ${h} Z`;
    const last = coords[coords.length - 1];
    return `
      <svg class="hub-spark" viewBox="0 0 ${w} ${h}" fill="none" aria-hidden="true">
        <path d="${area}" fill="var(--accent-soft)" />
        <path d="${d}" stroke="var(--accent-mid)" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
        <circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="1.9" fill="var(--accent)" />
      </svg>
    `;
  }

  function getSortedPlazaTrees() {
    const copy = [...plazaTrees];
    if (plazaSortMode === 'stars') {
      return copy.sort(
        (a, b) => (b.likes + (likedSet.has(b.id) ? 1 : 0)) - (a.likes + (likedSet.has(a.id) ? 1 : 0))
      );
    }
    if (plazaSortMode === 'recent') {
      return copy.sort((a, b) => a.updatedHours - b.updatedHours);
    }
    return copy.sort((a, b) => b.weeklyStars - a.weeklyStars);
  }

  function renderPlazaList() {
    if (!plazaListEl) return;
    const sorted = getSortedPlazaTrees();

    plazaListEl.innerHTML = sorted
      .map((t, idx) => {
        const rank = idx + 1;
        const likes = t.likes + (likedSet.has(t.id) ? 1 : 0);
        const forks = t.downloads + (downloadedSet.has(t.id) ? 1 : 0);
        const active = t.id === activeTreeId;
        const dotCls = catDotMap[t.category] || 'dot-llm';
        return `
          <li>
            <button type="button" class="hub-row ${active ? 'is-active' : ''}" data-tree-id="${t.id}" role="tab" aria-selected="${active}">
              <div class="hub-row-top">
                <div class="hub-row-id">
                  <span class="hub-rank hub-rank-${rank} mono">0${rank}</span>
                  <span class="hub-slug mono">${t.author} / <b>${t.slug}</b></span>
                </div>
                <span class="hub-surge mono">+${t.weeklyStars} ★</span>
              </div>
              <p class="hub-row-desc"><strong>${t.title}</strong>${t.tagline}</p>
              <div class="hub-row-foot">
                <div class="hub-row-meta mono">
                  <span class="hub-lang"><i class="hub-lang-dot ${dotCls}"></i>${t.category}</span>
                  <span>★ ${fmtCompact(likes)}</span>
                  <span>⑂ ${fmtCompact(forks)}</span>
                  <span>${t.updatedLabel}</span>
                </div>
                ${buildTrendSparkSVG(t.trend)}
              </div>
            </button>
          </li>
        `;
      })
      .join('');

    plazaListEl.querySelectorAll('[data-tree-id]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (activeTreeId !== btn.dataset.treeId) {
          activeTreeId = btn.dataset.treeId;
          openOutlineMods = new Set();
          renderPlazaList();
          renderPlazaDetail();
        }
      });
    });
  }

  function renderOutline(tree) {
    if (!outlineTreeEl) return;
    if (outlineSummaryEl) outlineSummaryEl.textContent = tree.outlineSummary;

    outlineTreeEl.innerHTML = tree.outline
      .map((mod, mIdx) => {
        const isOpen = openOutlineMods.has(mIdx);
        return `
          <div class="outline-mod ${isOpen ? 'is-open' : ''}">
            <button type="button" class="outline-mod-head" data-outline-mod="${mIdx}" aria-expanded="${isOpen}">
              <span class="outline-mod-left">
                <svg class="outline-caret" viewBox="0 0 16 16" width="12" height="12" fill="none" aria-hidden="true"><path d="M6 4l4 4-4 4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" /></svg>
                <span class="outline-mod-idx mono">${mod.code}</span>
                <span class="outline-mod-name">${mod.name}</span>
              </span>
              <span class="outline-mod-right mono">
                <span>${mod.count} 节点</span>
                <span class="outline-mod-avg">均分 ${mod.avg}</span>
              </span>
            </button>
            <ul class="outline-children">
              ${mod.items
                .map(
                  (it) => `
                <li class="outline-leaf">
                  <span class="outline-leaf-name">${it.name}</span>
                  <span class="outline-leaf-right">
                    ${it.insight ? '<span class="ol-tag ol-tag-insight">感悟</span>' : ''}
                    ${it.mis ? '<span class="ol-tag ol-tag-mis">误区</span>' : ''}
                    <span class="ol-score mono ${it.score >= 80 ? 'ol-score-high' : ''}">${it.score}</span>
                  </span>
                </li>
              `
                )
                .join('')}
            </ul>
          </div>
        `;
      })
      .join('');

    outlineTreeEl.querySelectorAll('[data-outline-mod]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.dataset.outlineMod);
        if (openOutlineMods.has(idx)) openOutlineMods.delete(idx);
        else openOutlineMods.add(idx);
        renderOutline(tree);
      });
    });

    if (outlineToggleAllBtn) {
      const allOpen = openOutlineMods.size === tree.outline.length;
      outlineToggleAllBtn.textContent = allOpen ? '全部收起' : '展开全部';
    }
  }

  function renderPlazaDetail() {
    const tree = plazaTrees.find((t) => t.id === activeTreeId);
    if (!tree || !authorNameEl) return;

    const isLiked = likedSet.has(tree.id);
    const isDownloaded = downloadedSet.has(tree.id);

    authorAvatarEl.textContent = tree.avatar;
    authorNameEl.textContent = tree.author;
    if (repoTitleEl) repoTitleEl.textContent = tree.title;
    if (plazaTreeSlugEl) plazaTreeSlugEl.textContent = `${tree.author} / ${tree.slug}`;
    if (authorCredsEl) authorCredsEl.textContent = `${tree.edu} · ${tree.exp}`;
    authorBioEl.textContent = tree.bio;
    treeStatsEl.innerHTML = tree.stats
      .map((s) => `<span>${s}</span>`)
      .join('');

    plazaLikeBtn.classList.toggle('is-liked', isLiked);
    plazaLikeBtn.setAttribute('aria-pressed', String(isLiked));
    if (plazaStarLabelEl) plazaStarLabelEl.textContent = isLiked ? 'Starred' : 'Star';
    plazaLikeCountEl.textContent = fmtNum(tree.likes + (isLiked ? 1 : 0));

    plazaDownloadBtn.classList.toggle('is-downloaded', isDownloaded);
    plazaDownloadBtn.setAttribute('aria-pressed', String(isDownloaded));
    plazaDownloadLabelEl.textContent = isDownloaded ? 'Forked ✓' : 'Fork';
    plazaDownloadCountEl.textContent = fmtNum(tree.downloads + (isDownloaded ? 1 : 0));

    renderOutline(tree);
  }

  if (outlineToggleAllBtn) {
    outlineToggleAllBtn.addEventListener('click', () => {
      const tree = plazaTrees.find((t) => t.id === activeTreeId);
      if (!tree) return;
      if (openOutlineMods.size === tree.outline.length) {
        openOutlineMods.clear();
      } else {
        openOutlineMods = new Set(tree.outline.map((_, i) => i));
      }
      renderOutline(tree);
    });
  }

  plazaSortBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      plazaSortMode = btn.dataset.plazaSort;
      plazaSortBtns.forEach((b) => {
        const active = b.dataset.plazaSort === plazaSortMode;
        b.classList.toggle('is-active', active);
        b.setAttribute('aria-selected', String(active));
      });
      const topTree = getSortedPlazaTrees()[0];
      if (topTree) {
        activeTreeId = topTree.id;
        openOutlineMods = new Set();
      }
      renderPlazaList();
      renderPlazaDetail();
    });
  });

  if (plazaLikeBtn) {
    plazaLikeBtn.addEventListener('click', () => {
      if (likedSet.has(activeTreeId)) likedSet.delete(activeTreeId);
      else likedSet.add(activeTreeId);
      renderPlazaList();
      renderPlazaDetail();
    });
  }

  if (plazaDownloadBtn) {
    plazaDownloadBtn.addEventListener('click', () => {
      if (downloadedSet.has(activeTreeId)) downloadedSet.delete(activeTreeId);
      else downloadedSet.add(activeTreeId);
      renderPlazaList();
      renderPlazaDetail();
    });
  }

  if (plazaPortalBtn && plazaToastEl) {
    plazaPortalBtn.addEventListener('click', () => {
      plazaToastEl.hidden = !plazaToastEl.hidden;
    });
  }

  renderPlazaList();
  renderPlazaDetail();

  /* ---------- Scenario 4A: Interactive Horizontal SVG Mastery Tree ---------- */
  const masteryTrees = [
    {
      id: 'cs336',
      tab: 'CS 336 大模型系统',
      rootTitle: 'CS 336',
      rootSub: '大模型系统与训练',
      modules: [
        {
          name: 'GPU 硬件与算子优化',
          leaves: [
            { name: 'FlashAttention · 在线 Softmax', score: 85, updated: '12 月 20 日', meta: '2 条个人感悟 · 1 条已修正误区' },
            { name: 'HBM 带宽墙与 Roofline 模型', score: 80, updated: '12 月 16 日', meta: '1 条个人感悟 · 已通过巩固检验' },
            { name: 'Triton 分块与算子融合', score: 55, updated: '12 月 11 日', meta: '1 条已修正误区 · 来自 CS336 作业' },
            { name: 'FP8 混合精度与动态缩放', score: 25, updated: '12 月 04 日', meta: '初次接触 · 来自 DeepSeek-V3 报告' }
          ]
        },
        {
          name: '分布式并行与通信',
          leaves: [
            { name: 'ZeRO-1/2/3 显存切分策略', score: 80, updated: '12 月 14 日', meta: '2 条个人感悟 · 熟练掌握通信开销' },
            { name: '张量并行（TP）与集合通信', score: 65, updated: '12 月 09 日', meta: '1 条个人感悟 · AllReduce 瓶颈分析' },
            { name: '流水线并行与 1F1B 气泡优化', score: 45, updated: '11 月 28 日', meta: '1 条已修正误区 · 建议本周巩固' },
            { name: 'Expert Parallelism 负载均衡', score: 0, updated: '尚未点亮', meta: '待探索节点 · 建议对照前沿论文学习' }
          ]
        },
        {
          name: '长上下文与高效推理',
          leaves: [
            { name: 'KV Cache 与 Prefill / Decode', score: 90, updated: '12 月 24 日', meta: '2 条个人感悟 · 核心原理透彻' },
            { name: '因果编码器—解码器（CED）', score: 60, updated: '12 月 25 日', meta: '1 条个人感悟 · 来自 DeepSeek-V4.1-Flash' },
            { name: 'PagedAttention 分页显存管理', score: 75, updated: '12 月 02 日', meta: '1 条个人感悟 · 来自 vLLM 论文' },
            { name: '投机采样（Speculative Decoding）', score: 30, updated: '11 月 21 日', meta: '略有印象 · 尚缺工程落地复盘' }
          ]
        }
      ]
    },
    {
      id: 'mit11768',
      tab: 'MIT 11-768 智能体',
      rootTitle: 'MIT 11-768',
      rootSub: '智能体系统前沿',
      modules: [
        {
          name: '核心循环与工具协议',
          leaves: [
            { name: 'ReAct 推理—行动闭环', score: 90, updated: '12 月 10 日', meta: '1 条个人感悟 · 熟练应用' },
            { name: 'MCP 模型上下文协议与 SEP', score: 75, updated: '12 月 14 日', meta: '1 条个人感悟 · 来自官方规范' },
            { name: '工具调用参数校验与自愈重试', score: 60, updated: '12 月 06 日', meta: '1 条已修正误区 · 来自项目实战' },
            { name: '多智能体状态同步与任务路由', score: 20, updated: '11 月 29 日', meta: '略有印象 · 建议结合 Swarm 案例深化' }
          ]
        },
        {
          name: 'Harness 与安全边界',
          leaves: [
            { name: '智能体 Harness 与权限隔离', score: 80, updated: '12 月 22 日', meta: '2 条个人感悟 · 1 条已修正误区' },
            { name: '沙箱执行与最小权限设计', score: 70, updated: '12 月 15 日', meta: '1 条个人感悟 · 硬边界优先于提示词' },
            { name: '长周期上下文压缩与记忆衰减', score: 50, updated: '12 月 03 日', meta: '1 条个人感悟 · 结合实战调优' },
            { name: '轻量 Trace 与异常按需快照', score: 30, updated: '12 月 27 日', meta: '新建立验收判断边界 · 待实操巩固' }
          ]
        },
        {
          name: '评测基准与红队验证',
          leaves: [
            { name: 'SWE-bench 测试床隔离设计', score: 70, updated: '12 月 28 日', meta: '1 条个人感悟 · 来自 Verified 分析' },
            { name: '独立判分与防模型自评偏差', score: 65, updated: '12 月 23 日', meta: '1 条已修正误区 · 红队交叉检验' },
            { name: '轨迹失败归因与回归集构建', score: 35, updated: '12 月 01 日', meta: '略有印象 · 待结合评测脚本复习' },
            { name: '在线奖励建模（Process Reward）', score: 0, updated: '尚未点亮', meta: '待探索节点 · 后续专题补充' }
          ]
        }
      ]
    },
    {
      id: 'calculus',
      tab: '高等数学',
      rootTitle: '高等数学',
      rootSub: '微积分与几何直觉',
      modules: [
        {
          name: '极限与一元微积分',
          leaves: [
            { name: 'ε-δ 语言与局部逼近思想', score: 85, updated: '11 月 12 日', meta: '2 条个人感悟 · 概念扎实' },
            { name: '泰勒展开与局部多项式拟合', score: 90, updated: '11 月 26 日', meta: '2 条个人感悟 · 贯穿优化推导' },
            { name: '中值定理家族的几何联系', score: 70, updated: '10 月 19 日', meta: '1 条个人感悟 · 熟练应用' },
            { name: '反常积分敛散性判别', score: 45, updated: '10 月 08 日', meta: '1 条已修正误区 · 建议考前复盘' }
          ]
        },
        {
          name: '多元微分与梯度优化',
          leaves: [
            { name: '梯度、方向导数与全微分', score: 90, updated: '12 月 05 日', meta: '2 条个人感悟 · 1 条已修正误区' },
            { name: '雅可比矩阵与链式法则推广', score: 80, updated: '12 月 12 日', meta: '1 条个人感悟 · 与反向传播贯通' },
            { name: '海森矩阵与凸优化二阶条件', score: 60, updated: '11 月 30 日', meta: '1 条个人感悟 · 鞍点判别清晰' },
            { name: '拉格朗日乘子法几何直觉', score: 50, updated: '11 月 15 日', meta: '熟悉等高线相切含义' }
          ]
        },
        {
          name: '重积分与场论基础',
          leaves: [
            { name: '极坐标与球坐标换元雅可比', score: 65, updated: '10 月 28 日', meta: '1 条个人感悟 · 面积微元缩放直觉' },
            { name: '格林公式与环量—旋度联系', score: 40, updated: '10 月 14 日', meta: '略有印象 · 边界与内部转化' },
            { name: '高斯散度定理与通量守恒', score: 25, updated: '09 月 29 日', meta: '初次建立物理图像' },
            { name: '斯托克斯公式统一形式', score: 0, updated: '尚未点亮', meta: '待探索节点 · 后续补齐' }
          ]
        }
      ]
    },
    {
      id: 'linalg',
      tab: '线性代数',
      rootTitle: '线性代数',
      rootSub: '空间变换与分解',
      modules: [
        {
          name: '向量空间与线性映射',
          leaves: [
            { name: '矩阵作为空间线性变换', score: 90, updated: '11 月 18 日', meta: '2 条个人感悟 · 几何直觉透彻' },
            { name: '四个基本子空间与正交补', score: 85, updated: '11 月 24 日', meta: '1 条个人感悟 · Strang 主线贯通' },
            { name: '秩—零度定理与信息压缩', score: 80, updated: '11 月 09 日', meta: '1 条个人感悟 · 熟练应用' },
            { name: '最小二乘投影与正规方程', score: 70, updated: '10 月 22 日', meta: '1 条已修正误区 · 投影矩阵性质' }
          ]
        },
        {
          name: '特征分析与二次型',
          leaves: [
            { name: '特征值、特征向量与不变方向', score: 85, updated: '12 月 01 日', meta: '2 条个人感悟 · 动力系统视角' },
            { name: '实对称矩阵正交对角化（谱定理）', score: 75, updated: '11 月 20 日', meta: '1 条个人感悟 · 正交主轴分解' },
            { name: '正定矩阵与能量椭圆面', score: 60, updated: '11 月 06 日', meta: '熟悉判别条件与凸性关联' },
            { name: '若尔当标准型与亏损矩阵', score: 20, updated: '10 月 11 日', meta: '略有印象 · 仅掌握核心概念' }
          ]
        },
        {
          name: '奇异值与低秩近似',
          leaves: [
            { name: '奇异值分解（SVD）几何本质', score: 90, updated: '12 月 18 日', meta: '2 条个人感悟 · 1 条已修正误区' },
            { name: 'Eckart-Young 最优低秩近似', score: 80, updated: '12 月 18 日', meta: '1 条个人感悟 · LoRA 与 PCA 共同底座' },
            { name: 'LoRA 低秩更新与内在子空间', score: 70, updated: '12 月 26 日', meta: '1 条个人感悟 · 1 条已修正误区' },
            { name: '伪逆（Moore-Penrose）求解', score: 30, updated: '11 月 02 日', meta: '略有印象 · 待结合数值计算复习' }
          ]
        }
      ]
    },
    {
      id: 'kaoyan408',
      tab: '408 考研',
      rootTitle: '408 考研',
      rootSub: '计科四大核心基础',
      modules: [
        {
          name: '数据结构与算法',
          leaves: [
            { name: '红黑树与 B+ 树查询复杂度', score: 85, updated: '12 月 13 日', meta: '1 条个人感悟 · 数据库索引贯通' },
            { name: 'Dijkstra 与最短路松弛条件', score: 80, updated: '11 月 27 日', meta: '1 条已修正误区 · 负权边边界' },
            { name: 'KMP 前缀函数与状态转移', score: 60, updated: '11 月 19 日', meta: '1 条已修正误区 · next 数组推导' },
            { name: '外部排序与败者树归并', score: 30, updated: '10 月 25 日', meta: '略有印象 · 建议刷两道真题巩固' }
          ]
        },
        {
          name: '计组与操作系统',
          leaves: [
            { name: '虚拟内存 · 页表与 TLB 命中', score: 90, updated: '12 月 08 日', meta: '2 条个人感悟 · 1 条已修正误区' },
            { name: 'Cache 组相联映射与替换策略', score: 80, updated: '12 月 04 日', meta: '1 条个人感悟 · 局部性原理清晰' },
            { name: '信号量 PV 操作与死锁条件', score: 65, updated: '11 月 22 日', meta: '1 条已修正误区 · 经典同步问题' },
            { name: '五级流水线冒险与转发旁路', score: 45, updated: '11 月 07 日', meta: '熟悉数据冒险与控制冒险区别' }
          ]
        },
        {
          name: '计算机网络协议',
          leaves: [
            { name: 'TCP 拥塞控制与慢启动阈值', score: 85, updated: '12 月 11 日', meta: '1 条个人感悟 · 抓包验证清晰' },
            { name: 'HTTP/2 多路复用与队头阻塞', score: 70, updated: '11 月 29 日', meta: '1 条个人感悟 · 理解 QUIC 动机' },
            { name: '路由聚合（CIDR）与最长前缀匹配', score: 55, updated: '11 月 14 日', meta: '真题正确率稳定' },
            { name: 'BGP 路径向量与自治系统策略', score: 15, updated: '10 月 16 日', meta: '略有印象 · 待考前集中串讲' }
          ]
        }
      ]
    }
  ];

  let activeMasteryTreeId = masteryTrees[0].id;
  let activeLeafKey = '0-0';

  const treeSwitcherEl = document.querySelector('[data-tree-switcher]');
  const masterySummaryEl = document.querySelector('[data-mastery-summary]');
  const masterySvgEl = document.querySelector('[data-mastery-svg]');
  const miBadgeEl = document.querySelector('[data-mi-badge]');
  const miPathEl = document.querySelector('[data-mi-path]');
  const miMetaEl = document.querySelector('[data-mi-meta]');

  function getMasteryTier(score) {
    if (score >= 80) return { tier: 3, label: '掌握' };
    if (score >= 40) return { tier: 2, label: '熟悉' };
    if (score > 0) return { tier: 1, label: '略有印象' };
    return { tier: 0, label: '未接触' };
  }

  function renderMasterySwitcher() {
    if (!treeSwitcherEl) return;
    treeSwitcherEl.innerHTML = masteryTrees
      .map((t) => {
        const active = t.id === activeMasteryTreeId;
        return `<button type="button" class="tree-switch-btn ${active ? 'is-active' : ''}" data-mt-tree="${t.id}" role="tab" aria-selected="${active}">${t.tab}</button>`;
      })
      .join('');

    treeSwitcherEl.querySelectorAll('[data-mt-tree]').forEach((btn) => {
      btn.addEventListener('click', () => {
        activeMasteryTreeId = btn.dataset.mtTree;
        activeLeafKey = '0-0';
        renderMasterySwitcher();
        renderMasteryTree();
      });
    });
  }

  function highlightActiveLeaf(tree) {
    const [selModIdx, selLeafIdx] = activeLeafKey.split('-').map(Number);

    masterySvgEl.querySelectorAll('[data-trunk-mod]').forEach((el) => {
      const active = Number(el.dataset.trunkMod) === selModIdx;
      el.classList.toggle('is-lit', active);
      el.classList.toggle('is-dimmed', !active);
    });

    masterySvgEl.querySelectorAll('[data-mod-idx]').forEach((el) => {
      const active = Number(el.dataset.modIdx) === selModIdx;
      el.classList.toggle('is-selected', active);
      el.classList.toggle('is-dimmed', !active);
      const rect = el.querySelector('.mt-mod-rect');
      if (rect) {
        rect.setAttribute('stroke', active ? 'var(--accent)' : 'var(--mt-mod-stroke)');
        rect.setAttribute('stroke-width', active ? '1.6' : '1');
      }
    });

    masterySvgEl.querySelectorAll('[data-leaf-edge]').forEach((el) => {
      const active = el.dataset.leafEdge === activeLeafKey;
      el.classList.toggle('is-lit', active);
      el.classList.toggle('is-dimmed', !active);
    });

    masterySvgEl.querySelectorAll('[data-leaf-key]').forEach((el) => {
      const active = el.dataset.leafKey === activeLeafKey;
      el.classList.toggle('is-selected', active);
      el.classList.toggle('is-dimmed', !active);
    });

    const selMod = tree.modules[selModIdx] || tree.modules[0];
    const selLeaf = selMod.leaves[selLeafIdx] || selMod.leaves[0];
    const selInfo = getMasteryTier(selLeaf.score);
    if (miBadgeEl) miBadgeEl.textContent = `${selInfo.label} · ${selLeaf.score}`;
    if (miPathEl) miPathEl.textContent = `${tree.rootTitle} › ${selMod.name} › ${selLeaf.name}`;
    if (miMetaEl) miMetaEl.textContent = `最近更新 ${selLeaf.updated} · ${selLeaf.meta}`;
  }

  function renderMasteryTree() {
    const tree = masteryTrees.find((t) => t.id === activeMasteryTreeId);
    if (!tree || !masterySvgEl) return;

    const allLeaves = tree.modules.flatMap((m) => m.leaves);
    const avgScore = Math.round(allLeaves.reduce((s, l) => s + l.score, 0) / allLeaves.length);
    const litCount = allLeaves.filter((l) => l.score > 0).length;

    if (masterySummaryEl) {
      masterySummaryEl.textContent = `综合掌握 ${avgScore} · 已点亮 ${litCount} / ${allLeaves.length} 节点`;
    }

    // Geometry constants inside viewBox 980 x 392
    const rootX = 14;
    const rootW = 166;
    const rootH = 74;
    const rootCY = 196;
    const rootRight = rootX + rootW;

    const modX = 266;
    const modW = 186;
    const modH = 54;
    const modRight = modX + modW;
    const modCenters = [71, 197, 323];

    const leafX = 546;
    const leafW = 418;
    const leafH = 24;
    const groupBaseY = [26, 152, 278];
    const leafStepY = 30;

    let edgesSvg = '';
    let nodesSvg = '';

    // 1. Trunk -> Module curves & Module cards
    tree.modules.forEach((mod, mIdx) => {
      const modAvg = Math.round(mod.leaves.reduce((s, l) => s + l.score, 0) / mod.leaves.length);
      const modTier = getMasteryTier(modAvg).tier;
      const my = modCenters[mIdx];

      const c1x = rootRight + 44;
      const c2x = modX - 44;
      const trunkWidth = (1.8 + (modAvg / 100) * 1.1).toFixed(1);
      edgesSvg += `<path class="mt-edge" data-trunk-mod="${mIdx}" d="M ${rootRight} ${rootCY} C ${c1x} ${rootCY}, ${c2x} ${my}, ${modX} ${my}" stroke="var(--mt-t${modTier}-edge)" stroke-width="${trunkWidth}" />`;

      // Module -> Leaf curves & Leaf pills
      mod.leaves.forEach((leaf, lIdx) => {
        const ly = groupBaseY[mIdx] + lIdx * leafStepY;
        const { tier, label } = getMasteryTier(leaf.score);
        const key = `${mIdx}-${lIdx}`;

        const lc1x = modRight + 40;
        const lc2x = leafX - 40;
        const dashAttr = tier === 0 ? 'stroke-dasharray="4 4"' : '';
        const edgeW = tier === 3 ? 2.2 : 1.6;
        edgesSvg += `<path class="mt-edge" data-leaf-edge="${key}" d="M ${modRight} ${my} C ${lc1x} ${my}, ${lc2x} ${ly}, ${leafX} ${ly}" stroke="var(--mt-t${tier}-edge)" stroke-width="${edgeW}" ${dashAttr} />`;

        const barW = 46;
        const fillW = Math.round((leaf.score / 100) * barW);
        const barBg = tier === 3 ? 'rgba(255,255,255,0.22)' : 'var(--border)';
        const barFill = tier === 3 ? '#FAF8F4' : `var(--mt-t${tier}-edge)`;
        const scoreColor = tier === 3 ? 'var(--mt-t3-ink)' : 'var(--ink-secondary)';

        nodesSvg += `
          <g class="mt-leaf-group" data-leaf-key="${key}" tabindex="0" role="button" aria-label="${leaf.name}，${label} ${leaf.score}">
            <rect class="mt-leaf-rect" x="${leafX}" y="${ly - leafH / 2}" width="${leafW}" height="${leafH}" rx="12" fill="var(--mt-t${tier}-bg)" stroke="var(--mt-t${tier}-stroke)" stroke-width="1" />
            <circle cx="${leafX + 14}" cy="${ly}" r="3.6" fill="${tier === 3 ? '#6EE7B7' : `var(--mt-t${tier}-edge)`}" />
            <text x="${leafX + 26}" y="${ly + 4}" font-size="11.8" font-weight="${tier >= 2 ? 600 : 500}" fill="var(--mt-t${tier}-ink)">${leaf.name}</text>
            <rect x="${leafX + leafW - 102}" y="${ly - 2.5}" width="${barW}" height="5" rx="2.5" fill="${barBg}" />
            ${fillW > 0 ? `<rect x="${leafX + leafW - 102}" y="${ly - 2.5}" width="${fillW}" height="5" rx="2.5" fill="${barFill}" />` : ''}
            <text x="${leafX + leafW - 14}" y="${ly + 3.8}" text-anchor="end" font-size="11" font-weight="700" font-family="var(--font-mono)" fill="${scoreColor}">${leaf.score}</text>
          </g>
        `;
      });

      // Module Card
      const modBarW = modW - 28;
      const modFillW = Math.round((modAvg / 100) * modBarW);
      nodesSvg += `
        <g class="mt-mod-group" data-mod-idx="${mIdx}">
          <rect class="mt-mod-rect" x="${modX}" y="${my - modH / 2}" width="${modW}" height="${modH}" rx="14" fill="var(--mt-mod-bg)" stroke="var(--mt-mod-stroke)" stroke-width="1" />
          <text x="${modX + 14}" y="${my - 4}" font-size="12.5" font-weight="700" fill="var(--ink)">${mod.name}</text>
          <text x="${modX + modW - 14}" y="${my - 4}" text-anchor="end" font-size="11" font-weight="700" font-family="var(--font-mono)" fill="var(--accent)">${modAvg}</text>
          <rect x="${modX + 14}" y="${my + 9}" width="${modBarW}" height="5" rx="2.5" fill="var(--border)" />
          <rect x="${modX + 14}" y="${my + 9}" width="${modFillW}" height="5" rx="2.5" fill="var(--mt-t${modTier}-edge)" />
        </g>
      `;
    });

    // Root Course Card
    const rootBarW = rootW - 28;
    const rootFillW = Math.round((avgScore / 100) * rootBarW);
    nodesSvg += `
      <g class="mt-root-group">
        <rect x="${rootX}" y="${rootCY - rootH / 2}" width="${rootW}" height="${rootH}" rx="16" fill="var(--mt-root-bg)" stroke="var(--accent-border)" stroke-width="1.2" />
        <text x="${rootX + 14}" y="${rootCY - 12}" font-size="15.5" font-weight="700" font-family="var(--font-serif)" fill="var(--mt-root-ink)">${tree.rootTitle}</text>
        <text x="${rootX + 14}" y="${rootCY + 6}" font-size="11" fill="var(--mt-root-sub)">${tree.rootSub}</text>
        <rect x="${rootX + 14}" y="${rootCY + 17}" width="${rootBarW}" height="5" rx="2.5" fill="rgba(255,255,255,0.18)" />
        <rect x="${rootX + 14}" y="${rootCY + 17}" width="${rootFillW}" height="5" rx="2.5" fill="#6EE7B7" />
      </g>
    `;

    masterySvgEl.innerHTML = `<g class="mt-edges">${edgesSvg}</g><g class="mt-nodes">${nodesSvg}</g>`;

    // Bind in-place smooth hover / click / keyboard focus on every leaf
    masterySvgEl.querySelectorAll('[data-leaf-key]').forEach((el) => {
      const selectLeaf = () => {
        if (activeLeafKey === el.dataset.leafKey) return;
        activeLeafKey = el.dataset.leafKey;
        highlightActiveLeaf(tree);
      };
      el.addEventListener('mouseenter', selectLeaf);
      el.addEventListener('click', selectLeaf);
      el.addEventListener('focus', selectLeaf);
    });

    highlightActiveLeaf(tree);
  }

  renderMasterySwitcher();
  renderMasteryTree();

  /* ---------- Scenario 4B: Range Switcher + 365-Day Heatmap + Month Timeline ---------- */
  const rangeData = {
    year: {
      nodes: '312',
      reviews: '486',
      sources: '255',
      breakdown: '42 篇论文 · 68 篇博客 · 15 本书籍 · 130 个网页',
      activeDays: 365
    },
    month: {
      nodes: '34',
      reviews: '62',
      sources: '29',
      breakdown: '6 篇论文 · 9 篇博客 · 2 本书籍 · 12 个网页',
      activeDays: 30
    },
    week: {
      nodes: '9',
      reviews: '19',
      sources: '8',
      breakdown: '2 篇论文 · 3 篇博客 · 1 本书籍 · 2 个网页',
      activeDays: 7
    }
  };

  const allTimelineItems = [
    /* 12 月 */
    {
      month: 12,
      inWeek: true,
      kind: '论文',
      date: '12 月 28 日',
      tree: 'MIT 11-768',
      venue: 'arXiv · 评测分析',
      gain: '巩固 +15 · 含感悟',
      title: '《SWE-bench Verified: Human-Validated Evaluation for Coding Agents》',
      note: '拆解了代码智能体评测里的测试床隔离设计，厘清了为何不能用同一模型既生成样本又当裁判。',
      tags: ['SWE-bench 测试床隔离设计', '独立判分与防模型自评偏差']
    },
    {
      month: 12,
      inWeek: true,
      kind: '博客',
      date: '12 月 27 日',
      tree: 'MIT 11-768',
      venue: 'blog.langchain.dev',
      gain: '新增 1 节点 · +10',
      title: 'LangSmith Engineering · 《Observability Overhead in Multi-Step Agents》',
      note: '对比逐 Step 全量快照与轻量 Span Trace 的延迟开销，建立性能优化场景的验收判断边界。',
      tags: ['轻量 Trace 与异常按需快照', '轨迹失败归因与回归集构建']
    },
    {
      month: 12,
      inWeek: true,
      kind: '论文',
      date: '12 月 26 日',
      tree: '线性代数',
      venue: 'ICLR · Hu et al.',
      gain: '感悟 +1 · 误区 +1',
      title: '《LoRA: Low-Rank Adaptation of Large Language Models》',
      note: '悟透任务更新量 ΔW 落在低维内在子空间并自带结构正则化，纠正了线上推理必变慢的误区。',
      tags: ['LoRA 低秩更新与内在子空间', 'Eckart-Young 最优低秩近似']
    },
    {
      month: 12,
      inWeek: true,
      kind: '论文',
      date: '12 月 25 日',
      tree: 'CS 336',
      venue: 'DeepSeek AI 技术报告',
      gain: '新增 2 节点 · +20',
      title: '《DeepSeek-V4.1-Flash 技术报告》第 2.2 节',
      note: '精读因果编码器—解码器在 Prefill 与 Decode 阶段的分工，理解全局 KV 与局部 SWA 如何协同压缩显存。',
      tags: ['因果编码器—解码器（CED）', 'KV Cache 与 Prefill / Decode']
    },
    {
      month: 12,
      inWeek: true,
      kind: '博客',
      date: '12 月 24 日',
      tree: 'CS 336',
      venue: 'thinkingmachines.ai',
      gain: '巩固 +10 · 含感悟',
      title: 'Thinking Machines Lab · 《Disaggregated Prefill and Decode》',
      note: '结合算术强度重新梳理 Prefill（算力受限）与 Decode（显存带宽受限）分离部署的底层动机。',
      tags: ['KV Cache 与 Prefill / Decode', 'HBM 带宽墙与 Roofline 模型']
    },
    {
      month: 12,
      inWeek: true,
      kind: '网页',
      date: '12 月 23 日',
      tree: 'CS 336',
      venue: 'stanford-cs336.github.io',
      gain: '巩固 +10',
      title: 'Stanford CS336 Course Notes · Lecture 8 Distributed Parallelism',
      note: '复盘张量并行中 AllReduce 通信量估算与 ZeRO-3 参数分片的显存换通信权衡。',
      tags: ['张量并行（TP）与集合通信', 'ZeRO-1/2/3 显存切分策略']
    },
    {
      month: 12,
      inWeek: true,
      kind: '书籍',
      date: '12 月 23 日',
      tree: '408 考研',
      venue: '王道计算机组成原理 · 第 3 章',
      gain: '巩固 +10',
      title: '《王道计算机组成原理》存储系统综合复盘',
      note: '串讲 Cache 组相联地址划分、TLB 命中率计算与缺页异常处理时序。',
      tags: ['虚拟内存 · 页表与 TLB 命中', 'Cache 组相联映射与替换策略']
    },
    {
      month: 12,
      inWeek: false,
      kind: '博客',
      date: '12 月 22 日',
      tree: 'MIT 11-768',
      venue: 'anthropic.com/engineering',
      gain: '修正误区 · +15',
      title: 'Anthropic Engineering · 《Building Effective Agent Harnesses》',
      note: '修正了“靠系统提示词就能约束高风险操作”的误区，建立工具层最小权限与沙箱硬隔离原则。',
      tags: ['智能体 Harness 与权限隔离', '沙箱执行与最小权限设计']
    },
    {
      month: 12,
      inWeek: false,
      kind: '论文',
      date: '12 月 20 日',
      tree: 'CS 336',
      venue: 'NeurIPS · Tri Dao et al.',
      gain: '掌握度 85 · 含感悟',
      title: '《FlashAttention: Fast and Memory-Efficient Exact Attention with IO-Awareness》',
      note: '推导在线 Softmax 指数差重标定，彻底分清 HBM 带宽墙与理论 FLOPs 的主次矛盾。',
      tags: ['FlashAttention · 在线 Softmax', 'HBM 带宽墙与 Roofline 模型']
    },
    {
      month: 12,
      inWeek: false,
      kind: '书籍',
      date: '12 月 18 日',
      tree: '线性代数',
      venue: 'Gilbert Strang · 第 7 章',
      gain: '掌握度 90 · 含感悟',
      title: '《Introduction to Linear Algebra》（Fifth Edition）',
      note: '从正交旋转与主轴缩放打通 SVD 几何本质，并串联到 Eckart-Young 最优低秩近似。',
      tags: ['奇异值分解（SVD）几何本质', 'Eckart-Young 最优低秩近似']
    },
    {
      month: 12,
      inWeek: false,
      kind: '网页',
      date: '12 月 14 日',
      tree: 'MIT 11-768',
      venue: 'modelcontextprotocol.io',
      gain: '巩固 +10',
      title: '模型上下文协议（MCP）官方规范与 SEP 提案目录',
      note: '查阅 Streamable HTTP 传输规范与工具调用权限边界，梳理 MCP Server 与客户端解耦方式。',
      tags: ['MCP 模型上下文协议与 SEP', '工具调用参数校验与自愈重试']
    },
    {
      month: 12,
      inWeek: false,
      kind: '书籍',
      date: '12 月 08 日',
      tree: '408 考研',
      venue: 'Randal E. Bryant · 第 9 章',
      gain: '修正误区 · 掌握 90',
      title: '《深入理解计算机系统（CSAPP）》虚拟内存专题',
      note: '结合 408 历年大题彻底区分 TLB 缺失与缺页异常，将存储层次统一为局部性缓存结构。',
      tags: ['虚拟内存 · 页表与 TLB 命中', 'Cache 组相联映射与替换策略']
    },

    /* 11 月 */
    {
      month: 11,
      inWeek: false,
      kind: '网页',
      date: '11 月 29 日',
      tree: '408 考研',
      venue: 'RFC 5681 & MDN Docs',
      gain: '巩固 +15',
      title: 'TCP 拥塞控制规范与 HTTP/2 多路复用技术文档',
      note: '对照抓包实验复习慢启动阈值变化规律，并理解应用层多路复用为何仍受底层 TCP 队头阻塞限制。',
      tags: ['TCP 拥塞控制与慢启动阈值', 'HTTP/2 多路复用与队头阻塞']
    },
    {
      month: 11,
      inWeek: false,
      kind: '书籍',
      date: '11 月 26 日',
      tree: '高等数学',
      venue: '同济大学数学系 · 第三章',
      gain: '掌握度 90 · 含感悟',
      title: '《高等数学（第八版）》泰勒展开与二阶近似专题',
      note: '把一元泰勒多项式与多元海森矩阵局部二次近似串联，彻底看清梯度下降与牛顿法的步长来源。',
      tags: ['泰勒展开与局部多项式拟合', '海森矩阵与凸优化二阶条件']
    },
    {
      month: 11,
      inWeek: false,
      kind: '博客',
      date: '11 月 19 日',
      tree: 'CS 336',
      venue: 'pytorch.org/blog',
      gain: '新增 1 节点 · +15',
      title: 'PyTorch Dev Blog · 《Accelerating Attention with Triton Block Kernels》',
      note: '跟着教程拆解 Triton 分块加载与算子融合技巧，理解减少中间张量写回的关键收益。',
      tags: ['Triton 分块与算子融合', 'HBM 带宽墙与 Roofline 模型']
    },
    {
      month: 11,
      inWeek: false,
      kind: '论文',
      date: '11 月 14 日',
      tree: 'CS 336',
      venue: 'SOSP · vLLM Team',
      gain: '掌握度 75 · 含感悟',
      title: '《Efficient Memory Management for LLM Serving with PagedAttention》',
      note: '将操作系统虚拟内存分页思想迁移到 KV Cache 显存块管理，消除长短句混排下的显存碎片。',
      tags: ['PagedAttention 分页显存管理', 'KV Cache 与 Prefill / Decode']
    },

    /* 10 月 */
    {
      month: 10,
      inWeek: false,
      kind: '书籍',
      date: '10 月 28 日',
      tree: '高等数学',
      venue: '同济大学数学系 · 第九章',
      gain: '修正误区 · 掌握 90',
      title: '《高等数学（第八版）》多元函数微分学与反例选讲',
      note: '通过反例厘清“各方向导数存在”并不等价于“可微”，把雅可比矩阵与反向传播链式法则打通。',
      tags: ['梯度、方向导数与全微分', '雅可比矩阵与链式法则推广']
    },
    {
      month: 10,
      inWeek: false,
      kind: '网页',
      date: '10 月 22 日',
      tree: '线性代数',
      venue: 'ocw.mit.edu · MIT 18.06',
      gain: '修正误区 · +15',
      title: 'MIT 18.06 Lecture Notes · Projections & Least Squares',
      note: '从列空间正交投影重新推导正规方程，理解投影矩阵的幂等性与对称性几何含义。',
      tags: ['最小二乘投影与正规方程', '四个基本子空间与正交补']
    },
    {
      month: 10,
      inWeek: false,
      kind: '博客',
      date: '10 月 14 日',
      tree: 'MIT 11-768',
      venue: 'lilianweng.github.io',
      gain: '新增 2 节点 · +20',
      title: 'Lil’Log · 《LLM Powered Autonomous Agents》',
      note: '系统梳理任务规划、工具调用与长期记忆三大模块，明确 ReAct 循环与外部记忆检索的边界。',
      tags: ['ReAct 推理—行动闭环', '长周期上下文压缩与记忆衰减']
    },
    {
      month: 10,
      inWeek: false,
      kind: '论文',
      date: '10 月 08 日',
      tree: 'CS 336',
      venue: 'SC · Microsoft DeepSpeed',
      gain: '掌握度 80 · 含感悟',
      title: '《ZeRO: Memory Optimizations Toward Training Trillion Parameter Models》',
      note: '手算优化器状态、梯度与参数三阶段切分的显存收益与通信增量，建立分布式训练估算直觉。',
      tags: ['ZeRO-1/2/3 显存切分策略', '张量并行（TP）与集合通信']
    },

    /* 9 月 */
    {
      month: 9,
      inWeek: false,
      kind: '博客',
      date: '09 月 27 日',
      tree: '高等数学',
      venue: '3blue1brown.com',
      gain: '含 2 条感悟',
      title: '3Blue1Brown · 《Essence of Calculus & Multivariable Gradients》',
      note: '建立泰勒展开局部多项式逼近与海森矩阵鞍点判别的直观几何图像。',
      tags: ['泰勒展开与局部多项式拟合', '海森矩阵与凸优化二阶条件']
    },
    {
      month: 9,
      inWeek: false,
      kind: '网页',
      date: '09 月 19 日',
      tree: 'CS 336',
      venue: 'stanford-cs336.github.io',
      gain: '新增 2 节点 · +20',
      title: 'Stanford CS336 Lecture 5 · GPU Hardware & Memory Hierarchy',
      note: '初次梳理 GPU 计算单元、片上 SRAM 与高带宽显存 HBM 的带宽量级差异。',
      tags: ['FlashAttention · 在线 Softmax', 'HBM 带宽墙与 Roofline 模型']
    },
    {
      month: 9,
      inWeek: false,
      kind: '书籍',
      date: '09 月 11 日',
      tree: '408 考研',
      venue: '王道数据结构 · 第 7 章',
      gain: '巩固 +15',
      title: '《王道数据结构考研复习指导》平衡树与 B+ 树专题',
      note: '对比红黑树旋转代价与 B+ 树多路扇出对磁盘 I/O 次数的影响，打通数据库索引结构。',
      tags: ['红黑树与 B+ 树查询复杂度', 'Dijkstra 与最短路松弛条件']
    },

    /* 6 月 */
    {
      month: 6,
      inWeek: false,
      kind: '书籍',
      date: '06 月 18 日',
      tree: '408 考研',
      venue: '王道计算机组成原理 · 第 5 章',
      gain: '巩固 +15',
      title: '《王道计算机组成原理》CPU 五级流水线与冒险处理',
      note: '系统区分结构冒险、数据冒险与控制冒险，弄清旁路转发与分支预测如何减少流水线停顿。',
      tags: ['五级流水线冒险与转发旁路', '信号量 PV 操作与死锁条件']
    },
    {
      month: 6,
      inWeek: false,
      kind: '网页',
      date: '06 月 12 日',
      tree: '线性代数',
      venue: 'ocw.mit.edu · MIT 18.06',
      gain: '巩固 +20',
      title: 'MIT OpenCourseWare 18.06 · Four Fundamental Subspaces 讲义',
      note: '系统梳理行空间、列空间、零空间与左零空间的正交补关系，补齐秩—零度定理的几何图像。',
      tags: ['四个基本子空间与正交补', '秩—零度定理与信息压缩']
    },
    {
      month: 6,
      inWeek: false,
      kind: '论文',
      date: '06 月 06 日',
      tree: 'CS 336',
      venue: 'NeurIPS · Vaswani et al.',
      gain: '巩固 +15',
      title: '《Attention Is All You Need》多头注意力与缩放因子复盘',
      note: '重推点积缩放系数 1/√d 防止 Softmax 梯度饱和的方差证明，衔接后续长上下文演进。',
      tags: ['KV Cache 与 Prefill / Decode', 'FlashAttention · 在线 Softmax']
    }
  ];

  let currentRange = 'year';
  let currentMonth = '12';
  let currentFilter = 'all';
  let timelineExpanded = false;

  const kpiNodesEl = document.querySelector('[data-kpi-nodes]');
  const kpiReviewsEl = document.querySelector('[data-kpi-reviews]');
  const kpiSourcesEl = document.querySelector('[data-kpi-sources]');
  const kpiBreakdownEl = document.querySelector('[data-kpi-breakdown]');
  const timelineListEl = document.querySelector('[data-timeline-list]');
  const timelineMoreWrapEl = document.querySelector('[data-timeline-more-wrap]');
  const timelineMoreBtnEl = document.querySelector('[data-timeline-more]');
  const heatmapGridEl = document.querySelector('[data-heatmap-grid]');
  const heatmapMonthsEl = document.querySelector('[data-heatmap-months]');
  const heatmapSummaryEl = document.querySelector('[data-heatmap-summary]');
  const inspectDateEl = document.querySelector('[data-inspect-date]');
  const inspectDetailEl = document.querySelector('[data-inspect-detail]');

  /* Realistic deterministic PRNG (Mulberry32) — zero artificial sine-wave stripes */
  function mulberry32(seed) {
    let a = seed >>> 0;
    return () => {
      a |= 0;
      a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  const rand = mulberry32(20261229);
  const weekdayNames = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
  const realisticSources = [
    '《DeepSeek-V4.1-Flash 技术报告》',
    '《FlashAttention: IO-Awareness》',
    'Anthropic Engineering · Building Effective Agents',
    '《Introduction to Linear Algebra》',
    'Stanford CS336 课程讲义',
    '模型上下文协议（MCP）官方规范',
    '《CSAPP》第九章虚拟内存',
    'Thinking Machines Lab 工程博客',
    '《猜想与反驳》',
    'SWE-bench Verified 评测分析',
    'MIT 18.06 线性代数讲义',
    'vLLM PagedAttention 论文精读',
    '《统计学习方法》贝叶斯章节',
    'Lil’Log · LLM Powered Agents',
    'PyTorch 算子融合官方文档',
    '《同济高等数学》多元微分学',
    '《王道计算机组成原理》',
    '算法博弈论机制设计导读'
  ];

  // Build exact 365-day real calendar ending Tuesday Dec 29, 2026, aligned to Sunday top row
  const endDate = new Date(2026, 11, 29);
  const startDate = new Date(endDate);
  startDate.setDate(endDate.getDate() - 364);
  const leadingBlankDays = startDate.getDay(); // 0=Sun..6=Sat

  // Realistic human annual rhythm (quiet holidays, semester study bursts, natural rest days)
  function getPhaseActivity(month, day, dow, offset) {
    // Final 21-day active streak (Dec 9 - Dec 29)
    if (offset < 21) return { prob: 1.0, heat: 0.62 };
    // Chinese New Year & winter break lull (Jan 24 - Feb 16)
    if ((month === 1 && day >= 24) || (month === 2 && day <= 16)) return { prob: 0.22, heat: 0.2 };
    // Mid-June finals / paper sprint
    if (month === 6 && day >= 5 && day <= 24) return { prob: 0.84, heat: 0.68 };
    // Summer break relaxed pace (Jul 10 - Aug 18) with a mini sprint in early Aug
    if (month === 8 && day >= 3 && day <= 12) return { prob: 0.82, heat: 0.56 };
    if ((month === 7 && day >= 10) || (month === 8 && day <= 22)) return { prob: 0.36, heat: 0.28 };
    // National Day holiday pause (Oct 1 - Oct 6)
    if (month === 10 && day >= 1 && day <= 6) return { prob: 0.2, heat: 0.18 };
    // Fall semester ramp-up (Sep - Nov)
    if (month >= 9 && month <= 11) return { prob: dow === 0 || dow === 6 ? 0.56 : 0.72, heat: 0.5 };
    // Spring semester steady rhythm (Mar - May)
    return { prob: dow === 0 || dow === 6 ? 0.48 : 0.64, heat: 0.42 };
  }

  const heatDays = [];
  let momentum = 0; // slight streak clustering like real study habits
  let activeTotalCount = 0;

  for (let i = 0; i < 365; i++) {
    const offset = 364 - i;
    const d = new Date(startDate);
    d.setDate(startDate.getDate() + i);
    const year = d.getFullYear();
    const month = d.getMonth() + 1;
    const day = d.getDate();
    const dow = d.getDay();
    const label = `${year} 年 ${month} 月 ${day} 日（${weekdayNames[dow]}）`;

    const phase = getPhaseActivity(month, day, dow, offset);
    const effectiveProb = Math.min(0.96, Math.max(0.08, phase.prob + momentum * 0.12));
    const isActive = offset === 21 ? false : offset < 21 ? true : rand() < effectiveProb;

    let level = 0;
    if (isActive) {
      activeTotalCount += 1;
      momentum = Math.min(1.5, momentum + 0.35);
      const r = rand();
      const boost = phase.heat;
      if (r < 0.05 + boost * 0.08) level = 4;
      else if (r < 0.18 + boost * 0.18) level = 3;
      else if (r < 0.48 + boost * 0.22) level = 2;
      else level = 1;
    } else {
      momentum = Math.max(-1.0, momentum - 0.55);
    }

    // Make key real dates coherent with the Timeline showcase
    const isDec25 = year === 2026 && month === 12 && day === 25;
    const isDec22 = year === 2026 && month === 12 && day === 22;
    const isDec18 = year === 2026 && month === 12 && day === 18;
    const isDec14 = year === 2026 && month === 12 && day === 14;
    if (isDec25) level = 4;
    else if (isDec22) level = 3;
    else if (isDec18) level = 3;
    else if (isDec14) level = 2;

    const newCount =
      level === 0 ? 0 : level === 1 ? (rand() < 0.6 ? 1 : 0) : level === 2 ? 1 + (rand() < 0.45 ? 1 : 0) : level === 3 ? 2 + (rand() < 0.5 ? 1 : 0) : 3 + (rand() < 0.4 ? 1 : 0);
    const reviewCount =
      level === 0 ? 0 : level === 1 ? 1 + (rand() < 0.35 ? 1 : 0) : level === 2 ? 2 + (rand() < 0.4 ? 1 : 0) : level === 3 ? 3 + (rand() < 0.5 ? 1 : 0) : 4 + (rand() < 0.5 ? 1 : 0);
    const src = realisticSources[Math.floor(rand() * realisticSources.length)];

    let detail;
    if (isDec25) {
      detail = '新增 3 个知识点 · 巩固提分 4 次 · 来自《DeepSeek-V4.1-Flash 技术报告》';
    } else if (isDec22) {
      detail = '新增 2 个知识点 · 巩固提分 3 次 · 来自 Anthropic Engineering';
    } else if (isDec18) {
      detail = '新增 2 个知识点 · 巩固提分 3 次 · 来自《Introduction to Linear Algebra》';
    } else if (isDec14) {
      detail = '新增 2 个知识点 · 巩固提分 2 次 · 来自模型上下文协议（MCP）官方规范';
    } else if (level === 0) {
      detail = '当日无新增记录 · 休息放空';
    } else if (newCount === 0) {
      detail = `巩固复习 ${reviewCount} 个旧知识点 · 来自${src}`;
    } else {
      detail = `新增 ${newCount} 个知识点 · 巩固提分 ${reviewCount} 次 · 来自${src}`;
    }

    heatDays.push({
      index: i,
      offset,
      month,
      day,
      label,
      level,
      detail
    });
  }

  if (heatmapSummaryEl) {
    heatmapSummaryEl.textContent = `全年累计点亮 ${activeTotalCount} 天 · 悬停或点击查看当日记录`;
  }

  // Render aligned Month Header Row
  const totalSlots = leadingBlankDays + heatDays.length;
  const totalWeeks = Math.ceil(totalSlots / 7);
  if (heatmapMonthsEl) {
    const monthLabels = new Array(totalWeeks).fill('');
    let lastMonth = -1;
    heatDays.forEach((d, idx) => {
      const col = Math.floor((leadingBlankDays + idx) / 7);
      if (d.month !== lastMonth) {
        // Avoid crowded label right at column 0 if only 1-2 days of previous year remain
        if (!(col === 0 && d.day > 20)) {
          monthLabels[col] = `${d.month}月`;
        }
        lastMonth = d.month;
      }
    });
    heatmapMonthsEl.innerHTML = monthLabels
      .map((lbl) => `<span class="hm-month-lbl">${lbl}</span>`)
      .join('');
  }

  let selectedHeatIndex = heatDays.findIndex((d) => d.month === 12 && d.day === 25);
  if (selectedHeatIndex < 0) selectedHeatIndex = heatDays.length - 1;

  function renderHeatmap() {
    if (!heatmapGridEl) return;
    const activeWindow = rangeData[currentRange].activeDays;
    heatmapGridEl.innerHTML = '';
    const frag = document.createDocumentFragment();

    // Leading invisible spacers so row 0 is always Sunday
    for (let p = 0; p < leadingBlankDays; p++) {
      const pad = document.createElement('span');
      pad.className = 'hm-cell-pad';
      pad.setAttribute('aria-hidden', 'true');
      frag.appendChild(pad);
    }

    heatDays.forEach((d) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `hm-cell lv-${d.level}`;
      if (d.offset >= activeWindow) btn.classList.add('is-dimmed');
      if (d.index === selectedHeatIndex) btn.classList.add('is-selected');
      btn.setAttribute('aria-label', `${d.label}：${d.detail}`);

      const selectCell = () => {
        selectedHeatIndex = d.index;
        inspectDateEl.textContent = d.label;
        inspectDetailEl.textContent = d.detail;
        heatmapGridEl.querySelectorAll('.hm-cell.is-selected').forEach((el) => el.classList.remove('is-selected'));
        btn.classList.add('is-selected');
      };

      btn.addEventListener('mouseenter', selectCell);
      btn.addEventListener('click', selectCell);
      btn.addEventListener('focus', selectCell);
      frag.appendChild(btn);
    });

    heatmapGridEl.appendChild(frag);
    const current = heatDays[selectedHeatIndex];
    if (current) {
      inspectDateEl.textContent = current.label;
      inspectDetailEl.textContent = current.detail;
    }
  }

  function getMonthPool() {
    if (currentRange === 'week' && currentMonth === '12') {
      return allTimelineItems.filter((it) => it.inWeek);
    }
    if (currentMonth === 'all') {
      return allTimelineItems;
    }
    const targetMonth = Number(currentMonth);
    return allTimelineItems.filter((it) => it.month === targetMonth);
  }

  function updateFilterCounts(pool) {
    document.querySelectorAll('[data-filter]').forEach((btn) => {
      const f = btn.dataset.filter;
      const count = f === 'all' ? pool.length : pool.filter((it) => it.kind === f).length;
      const base = f === 'all' ? '全部' : f;
      btn.textContent = `${base} (${count})`;
    });
  }

  function syncMonthChips() {
    document.querySelectorAll('[data-month]').forEach((btn) => {
      const active = btn.dataset.month === currentMonth;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', String(active));
    });
  }

  function renderTimeline() {
    if (!timelineListEl) return;
    const pool = getMonthPool();
    const filtered = pool.filter((item) => currentFilter === 'all' || item.kind === currentFilter);
    updateFilterCounts(pool);
    syncMonthChips();

    if (!filtered.length) {
      timelineListEl.innerHTML =
        '<li class="timeline-entry"><span class="tl-date-col mono">—</span><span class="tl-rail-col"><span class="tl-node-dot"></span></span><article class="timeline-item"><p class="timeline-source-title">该月份下暂无此分类记录，试试切换为「全部」或其他月份。</p></article></li>';
      if (timelineMoreWrapEl) timelineMoreWrapEl.hidden = true;
      return;
    }

    const previewLimit = 2;
    const shouldClamp = !timelineExpanded && filtered.length > previewLimit;
    const visible = shouldClamp ? filtered.slice(0, previewLimit) : filtered;

    timelineListEl.innerHTML = visible
      .map(
        (item) => `
      <li class="timeline-entry">
        <span class="tl-date-col mono">${item.date}</span>
        <span class="tl-rail-col" aria-hidden="true">
          <span class="tl-node-dot tl-dot-${item.kind}"></span>
        </span>
        <article class="timeline-item">
          <div class="timeline-meta">
            <div class="timeline-meta-left">
              <span class="kind-badge kind-${item.kind}">${item.kind}</span>
              <span class="tl-tree-pill">${item.tree}</span>
              <span class="tl-venue">${item.venue}</span>
            </div>
            <span class="tl-gain mono">${item.gain}</span>
          </div>
          <h4 class="timeline-source-title">${item.title}</h4>
          <p class="tl-note">${item.note}</p>
          <div class="timeline-tags">
            ${item.tags.map((t) => `<span class="timeline-tag">${t}</span>`).join('')}
          </div>
        </article>
      </li>
    `
      )
      .join('');

    if (timelineMoreWrapEl && timelineMoreBtnEl) {
      if (filtered.length > previewLimit) {
        timelineMoreWrapEl.hidden = false;
        const remain = filtered.length - previewLimit;
        timelineMoreBtnEl.textContent = timelineExpanded
          ? '收起其余记录 ↑'
          : `展开其余 ${remain} 条足迹 ↓`;
      } else {
        timelineMoreWrapEl.hidden = true;
      }
    }
  }

  if (timelineMoreBtnEl) {
    timelineMoreBtnEl.addEventListener('click', () => {
      timelineExpanded = !timelineExpanded;
      renderTimeline();
    });
  }

  function renderRange() {
    const data = rangeData[currentRange];
    if (!data) return;
    timelineExpanded = false;
    kpiNodesEl.textContent = data.nodes;
    kpiReviewsEl.textContent = data.reviews;
    kpiSourcesEl.textContent = data.sources;
    kpiBreakdownEl.textContent = data.breakdown;

    document.querySelectorAll('[data-range]').forEach((btn) => {
      const active = btn.dataset.range === currentRange;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', String(active));
    });

    renderHeatmap();
    renderTimeline();
  }

  document.querySelectorAll('[data-range]').forEach((btn) => {
    btn.addEventListener('click', () => {
      currentRange = btn.dataset.range;
      if (currentRange === 'week' || currentRange === 'month') {
        currentMonth = '12';
      }
      renderRange();
    });
  });

  document.querySelectorAll('[data-month]').forEach((btn) => {
    btn.addEventListener('click', () => {
      currentMonth = btn.dataset.month;
      timelineExpanded = false;
      if (currentMonth !== '12' && currentRange !== 'year') {
        currentRange = 'year';
        renderRange();
      } else {
        renderTimeline();
      }
    });
  });

  document.querySelectorAll('[data-filter]').forEach((btn) => {
    btn.addEventListener('click', () => {
      currentFilter = btn.dataset.filter;
      timelineExpanded = false;
      document.querySelectorAll('[data-filter]').forEach((b) => {
        b.classList.toggle('is-active', b.dataset.filter === currentFilter);
      });
      renderTimeline();
    });
  });

  renderRange();

  /* ---------- Section 5: Copy Prompt Button ---------- */
  const copyBtn = document.querySelector('[data-copy-prompt]');
  const copyTextEl = document.querySelector('[data-copy-text]');
  const promptTextEl = document.querySelector('[data-prompt-text]');

  if (copyBtn && copyTextEl && promptTextEl) {
    let resetTimer = null;
    copyBtn.addEventListener('click', async () => {
      const text = promptTextEl.textContent.trim();
      let copied = false;
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(text);
          copied = true;
        }
      } catch (_) {
        copied = false;
      }

      if (!copied) {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        try {
          document.execCommand('copy');
        } catch (_) {}
        document.body.removeChild(ta);
      }

      copyBtn.classList.add('is-copied');
      copyTextEl.textContent = '已复制，去发给 AI 助手吧';
      clearTimeout(resetTimer);
      resetTimer = setTimeout(() => {
        copyBtn.classList.remove('is-copied');
        copyTextEl.textContent = '复制口令';
      }, 2600);
    });
  }
})();
