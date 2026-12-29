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

  /* ---------- Scenario 3: Knowledge Tree Plaza & Learning Trajectory ---------- */
  const plazaTrees = [
    {
      id: 'cs336',
      title: 'CS 336 知识树',
      category: '大模型系统',
      author: 'kylin_sys',
      avatar: 'K',
      shortAuthor: '清华硕 · 推理引擎研发',
      edu: '清华大学计算机系硕士',
      exp: '一线大厂 LLM 推理引擎高级研发工程师',
      bio: '按 Stanford CS336 完整跟学并结合线上推理集群调优经验沉淀而成，重点保留了显存带宽、并行切分与算子融合里我亲手踩过的坑与直觉总结，适合想打通模型到底层硬件的同学。',
      stats: ['128 个知识点', '46 条个人感悟', '31 条踩坑误区'],
      likes: 1284,
      downloads: 4620,
      node: {
        path: 'CS 336 › GPU 硬件与算子优化',
        title: 'FlashAttention · 在线 Softmax',
        mastery: '作者掌握度 · 85',
        steps: [
          {
            type: 'learn',
            date: '2026-09-14',
            channel: '课程初学',
            source: 'Stanford CS336 Lecture 5',
            jump: '0 → 20',
            badge: '初次习得',
            text: '初次学到标准注意力必须把完整注意力矩阵写回 HBM，而片上 SRAM 带宽高出一个数量级；分块计算（Tiling）正是为了把中间结果留在 SRAM 内完成融合计算。'
          },
          {
            type: 'misconception',
            date: '2026-10-03',
            channel: '论文复盘',
            source: 'FlashAttention 原论文 Section 3.1',
            jump: '20 → 55',
            badge: '暴露误区 · 已修正',
            text: '初学时误以为 FlashAttention 靠减少理论 FLOPs 提速；精读论文推导后才发现反向传播甚至因重算略微增加了 FLOPs，真正提速的核心在于大幅削减 HBM 访存 I/O。'
          },
          {
            type: 'insight',
            date: '2026-11-19',
            channel: '博客深化',
            source: 'GPU 算子优化实战手记',
            jump: '55 → 85',
            badge: '个人感悟',
            text: '「在线 Softmax 本质上和流式计算方差如出一辙——都是把原本需要全局扫描一遍的归一化，拆解成可合并的在线标量状态更新。」'
          }
        ]
      }
    },
    {
      id: 'mit-11768',
      title: 'MIT 11-768 知识树',
      category: 'AI Agent',
      author: '纸箱里的猫',
      avatar: '猫',
      shortAuthor: '博二在读 · Coding Agents',
      edu: '计算机科学博士在读（专注智能体系统）',
      exp: '曾任头部 AI Lab 研究实习生，负责多步工具调用评测',
      bio: '聚焦智能体核心循环、Harness 边界、评测基准与错误恢复机制。每次读完新论文或复现 SWE-bench 失败案例都会同步更新节点，帮你少走大量重复造轮子的弯路。',
      stats: ['94 个知识点', '39 条个人感悟', '27 条踩坑误区'],
      likes: 962,
      downloads: 3410,
      node: {
        path: 'MIT 11-768 › 智能体架构与评测',
        title: '智能体 Harness 与权限边界',
        mastery: '作者掌握度 · 80',
        steps: [
          {
            type: 'learn',
            date: '2026-08-22',
            channel: '课程初学',
            source: '11-768 Coding Agents Seminar',
            jump: '0 → 25',
            badge: '初次习得',
            text: '建立核心框架：决定智能体真实可用上限的不仅是基座模型参数，还包括外围的上下文管理、工具协议、沙箱隔离与测试反馈回路（Harness）。'
          },
          {
            type: 'misconception',
            date: '2026-10-11',
            channel: '论文复盘',
            source: 'SWE-bench Verified 失败归因报告',
            jump: '25 → 55',
            badge: '暴露误区 · 已修正',
            text: '曾以为在系统提示词里反复强调“禁止破坏性操作”就能保证安全；复现越权案例后才意识到提示词只是软约束，高风险边界必须在工具执行层做硬隔离。'
          },
          {
            type: 'insight',
            date: '2026-12-06',
            channel: '博客深化',
            source: 'Anthropic Engineering · Effective Harnesses',
            jump: '55 → 80',
            badge: '个人感悟',
            text: '「强模型像高马力发动机，但真正决定能不能安全开上高速的，是 Harness 这套底盘、刹车和仪表盘。」'
          }
        ]
      }
    },
    {
      id: 'calculus',
      title: '高等数学个人感悟树',
      category: '大学数学',
      author: 'epsilon_delta',
      avatar: 'ε',
      shortAuthor: '浙大数学拔尖班 · 国赛一等奖',
      edu: '浙江大学数学科学学院拔尖班本科',
      exp: '全国大学生数学竞赛一等奖 · 校高数习题课助教',
      bio: '这棵树不抄教材定义，只记录我是怎么把 ε-δ 语言、中值定理、多元微积分与场论串成一张几何直觉网的。大一新生拿去对照着学，可以少死记硬背一半公式。',
      stats: ['112 个知识点', '64 条个人感悟', '22 条踩坑误区'],
      likes: 1845,
      downloads: 6190,
      node: {
        path: '高等数学 › 多元函数微分学',
        title: '梯度、方向导数与全微分',
        mastery: '作者掌握度 · 90',
        steps: [
          {
            type: 'learn',
            date: '2026-04-08',
            channel: '书籍精读',
            source: '《同济高等数学》第九章',
            jump: '0 → 30',
            badge: '初次习得',
            text: '掌握偏导数、方向导数与梯度向量的计算式，理解梯度指向函数值局部增长最快的方向。'
          },
          {
            type: 'misconception',
            date: '2026-05-19',
            channel: '习题复盘',
            source: '数学分析反例选讲',
            jump: '30 → 60',
            badge: '暴露误区 · 已修正',
            text: '曾把“各方向导数都存在”当成“函数可微”的充分条件；在反例里踩坑后彻底分清：可微要求曲面局部能被同一张切平面线性逼近，而非仅沿直线切开有斜率。'
          },
          {
            type: 'insight',
            date: '2026-09-27',
            channel: '博客深化',
            source: '3Blue1Brown 几何直觉札记',
            jump: '60 → 90',
            badge: '个人感悟',
            text: '「偏导只看坐标轴方向，全微分是把局部曲面拉平为线性映射，而梯度就是这个线性映射在空间里最紧凑的法向量坐标。」'
          }
        ]
      }
    },
    {
      id: 'linear-algebra',
      title: '线性代数学习记录树',
      category: '线性代数',
      author: '三行四列行列式',
      avatar: '算',
      shortAuthor: '复旦计算数学硕 · 算法工程师',
      edu: '复旦大学计算数学硕士',
      exp: 'AI 基础设施团队算法工程师（专攻低秩微调与压缩）',
      bio: '沿着 Gilbert Strang 的几何视角重构整门线代，并把矩阵分解直接连到 PCA、LoRA 与注意力低秩投影等现代 AI 场景，帮你从“算行列式”跃迁到“看懂空间变换”。',
      stats: ['86 个知识点', '51 条个人感悟', '19 条踩坑误区'],
      likes: 1510,
      downloads: 5280,
      node: {
        path: '线性代数 › 矩阵分解与低秩近似',
        title: '奇异值分解（SVD）几何本质',
        mastery: '作者掌握度 · 85',
        steps: [
          {
            type: 'learn',
            date: '2026-03-16',
            channel: '书籍精读',
            source: '《Introduction to Linear Algebra》第 7 章',
            jump: '0 → 30',
            badge: '初次习得',
            text: '初次理解任意实矩阵都可拆解为“正交旋转 → 沿主轴缩放 → 再次正交旋转”三步几何动作。'
          },
          {
            type: 'misconception',
            date: '2026-06-04',
            channel: '课程复盘',
            source: 'MIT 18.06 讲义复习',
            jump: '30 → 60',
            badge: '暴露误区 · 已修正',
            text: '曾把 SVD 与特征值分解混为一谈；重新对照方阵与非方阵条件后厘清：SVD 适用于任意长方形矩阵，且左右奇异向量天然正交，数值稳定性远胜一般对角化。'
          },
          {
            type: 'insight',
            date: '2026-10-29',
            channel: '论文深化',
            source: 'LoRA: Low-Rank Adaptation 精读',
            jump: '60 → 85',
            badge: '个人感悟',
            text: '「奇异值大小就是矩阵在各个正交方向上的信息含金量——截断 SVD 和 LoRA 做的其实是同一件事：只保留真正承载变化的主干子空间。」'
          }
        ]
      }
    },
    {
      id: 'kaoyan-408',
      title: '408 考研知识树',
      category: '考研 408',
      author: 'charlie_408',
      avatar: 'C',
      shortAuthor: '上交计科拟录取 · 408 138分',
      edu: '上海交通大学计算机系拟录取硕士',
      exp: '408 统考初试 138 分 · 完整刷透近 15 年真题',
      bio: '覆盖数据结构、计组、操作系统与计网四大板块的高频考点与真题易错陷阱。每个节点都标明了我是从哪道真题踩坑后彻底悟透的，冲刺期拿来查漏补缺效率极高。',
      stats: ['164 个知识点', '58 条个人感悟', '49 条踩坑误区'],
      likes: 2390,
      downloads: 8940,
      node: {
        path: '408 统考 › 计算机组成原理 › 存储系统',
        title: '虚拟内存 · 页表与 TLB 命中流程',
        mastery: '作者掌握度 · 90',
        steps: [
          {
            type: 'learn',
            date: '2026-05-10',
            channel: '书籍初学',
            source: '《王道计算机组成原理》存储系统',
            jump: '0 → 25',
            badge: '初次习得',
            text: '梳理清楚虚拟地址经 TLB 快表、多级页表查物理页框，再到 Cache 组相联访存的完整地址翻译链路。'
          },
          {
            type: 'misconception',
            date: '2026-08-14',
            channel: '真题复盘',
            source: '408 历年统考大题（Cache-TLB 联动）',
            jump: '25 → 60',
            badge: '暴露误区 · 已修正',
            text: '做大题时把“TLB 缺失”和“缺页异常”混成一回事；错题复盘后彻底分清：TLB 缺失只是快表没缓存映射，页表本身仍在内存里；缺页才是页面尚未调入主存。'
          },
          {
            type: 'insight',
            date: '2026-11-05',
            channel: '博客深化',
            source: 'CSAPP 第 9 章虚拟内存串讲',
            jump: '60 → 90',
            badge: '个人感悟',
            text: '「TLB 是页表的 Cache，主存是磁盘的 Cache——把整个存储层次看成一层套一层的局部性加速，所有 408 访存计算题立刻贯通。」'
          }
        ]
      }
    }
  ];

  let activeTreeId = plazaTrees[0].id;
  const likedSet = new Set();
  const downloadedSet = new Set();

  const plazaCardsEl = document.querySelector('[data-plaza-cards]');
  const plazaPortalBtn = document.querySelector('[data-plaza-portal]');
  const plazaToastEl = document.querySelector('[data-plaza-toast]');
  const authorAvatarEl = document.querySelector('[data-author-avatar]');
  const authorNameEl = document.querySelector('[data-author-name]');
  const authorTagEl = document.querySelector('[data-author-tag]');
  const plazaTreeTitleEl = document.querySelector('[data-plaza-tree-title]');
  const authorEduEl = document.querySelector('[data-author-edu]');
  const authorExpEl = document.querySelector('[data-author-exp]');
  const authorBioEl = document.querySelector('[data-author-bio]');
  const treeStatsEl = document.querySelector('[data-tree-stats]');
  const plazaLikeBtn = document.querySelector('[data-plaza-like]');
  const plazaLikeCountEl = document.querySelector('[data-plaza-like-count]');
  const plazaDownloadBtn = document.querySelector('[data-plaza-download]');
  const plazaDownloadLabelEl = document.querySelector('[data-plaza-download-label]');
  const plazaDownloadCountEl = document.querySelector('[data-plaza-download-count]');
  const tracePathEl = document.querySelector('[data-trace-path]');
  const traceNodeEl = document.querySelector('[data-trace-node]');
  const traceMasteryEl = document.querySelector('[data-trace-mastery]');
  const traceTimelineEl = document.querySelector('[data-trace-timeline]');

  function fmtNum(n) {
    return n.toLocaleString('en-US');
  }

  function renderPlazaCards() {
    if (!plazaCardsEl) return;
    plazaCardsEl.innerHTML = plazaTrees
      .map((t) => {
        const likes = t.likes + (likedSet.has(t.id) ? 1 : 0);
        const downloads = t.downloads + (downloadedSet.has(t.id) ? 1 : 0);
        const active = t.id === activeTreeId;
        return `
          <button type="button" class="plaza-card ${active ? 'is-active' : ''}" data-tree-id="${t.id}" role="tab" aria-selected="${active}">
            <div>
              <span class="plaza-card-cat">${t.category}</span>
              <span class="plaza-card-title">${t.title}</span>
              <span class="plaza-card-author">${t.author} · ${t.shortAuthor}</span>
            </div>
            <div class="plaza-card-metrics mono">
              <span class="plaza-metric" title="点赞">♥ ${fmtNum(likes)}</span>
              <span class="plaza-metric" title="下载">↓ ${fmtNum(downloads)}</span>
            </div>
          </button>
        `;
      })
      .join('');

    plazaCardsEl.querySelectorAll('[data-tree-id]').forEach((btn) => {
      btn.addEventListener('click', () => {
        activeTreeId = btn.dataset.treeId;
        renderPlazaCards();
        renderPlazaDetail();
      });
    });
  }

  function renderPlazaDetail() {
    const tree = plazaTrees.find((t) => t.id === activeTreeId);
    if (!tree || !authorNameEl) return;

    const isLiked = likedSet.has(tree.id);
    const isDownloaded = downloadedSet.has(tree.id);

    authorAvatarEl.textContent = tree.avatar;
    authorNameEl.textContent = tree.author;
    authorTagEl.textContent = tree.category;
    plazaTreeTitleEl.textContent = tree.title;
    authorEduEl.textContent = tree.edu;
    authorExpEl.textContent = tree.exp;
    authorBioEl.textContent = tree.bio;
    treeStatsEl.innerHTML = tree.stats
      .map((s) => `<span class="tree-stat-pill">${s}</span>`)
      .join('');

    plazaLikeBtn.classList.toggle('is-liked', isLiked);
    plazaLikeBtn.setAttribute('aria-pressed', String(isLiked));
    plazaLikeCountEl.textContent = fmtNum(tree.likes + (isLiked ? 1 : 0));

    plazaDownloadBtn.classList.toggle('is-downloaded', isDownloaded);
    plazaDownloadBtn.setAttribute('aria-pressed', String(isDownloaded));
    plazaDownloadLabelEl.textContent = isDownloaded ? '已导入参考树 ✓' : '下载此知识树';
    plazaDownloadCountEl.textContent = fmtNum(tree.downloads + (isDownloaded ? 1 : 0));

    tracePathEl.textContent = tree.node.path;
    traceNodeEl.textContent = tree.node.title;
    traceMasteryEl.textContent = tree.node.mastery;

    traceTimelineEl.innerHTML = tree.node.steps
      .map((step) => {
        const pillCls =
          step.type === 'misconception'
            ? 'pill-mis'
            : step.type === 'insight'
              ? 'pill-insight'
              : 'pill-learn';
        return `
          <li class="trace-step trace-step-${step.type}">
            <span class="trace-dot" aria-hidden="true"></span>
            <div class="trace-card">
              <div class="trace-meta">
                <div class="trace-meta-left">
                  <span class="trace-date mono">${step.date}</span>
                  <span class="trace-channel">${step.channel}</span>
                  <span class="trace-source">${step.source}</span>
                </div>
                <span class="trace-jump mono">${step.jump}</span>
              </div>
              <div class="trace-tag-row">
                <span class="trace-event-pill ${pillCls}">${step.badge}</span>
              </div>
              <p class="trace-text">${step.text}</p>
            </div>
          </li>
        `;
      })
      .join('');
  }

  if (plazaLikeBtn) {
    plazaLikeBtn.addEventListener('click', () => {
      if (likedSet.has(activeTreeId)) likedSet.delete(activeTreeId);
      else likedSet.add(activeTreeId);
      renderPlazaCards();
      renderPlazaDetail();
    });
  }

  if (plazaDownloadBtn) {
    plazaDownloadBtn.addEventListener('click', () => {
      if (downloadedSet.has(activeTreeId)) downloadedSet.delete(activeTreeId);
      else downloadedSet.add(activeTreeId);
      renderPlazaCards();
      renderPlazaDetail();
    });
  }

  if (plazaPortalBtn && plazaToastEl) {
    plazaPortalBtn.addEventListener('click', () => {
      plazaToastEl.hidden = !plazaToastEl.hidden;
    });
  }

  renderPlazaCards();
  renderPlazaDetail();

  /* ---------- Scenario 4: Range Switcher + 365-Day Heatmap + Timeline ---------- */
  const rangeData = {
    year: {
      nodes: '312',
      reviews: '486',
      sources: '255',
      breakdown: '42 篇论文 · 68 篇博客 · 15 本书籍 · 130 个网页',
      activeDays: 365,
      timeline: [
        {
          kind: '论文',
          date: '12 月 25 日',
          title: '《DeepSeek-V4.1-Flash 技术报告》',
          tags: ['因果编码器—解码器（CED）', '全局 KV 逐层投影']
        },
        {
          kind: '博客',
          date: '12 月 22 日',
          title: 'Anthropic Engineering',
          tags: ['智能体 Harness 边界', '权限隔离原则']
        },
        {
          kind: '书籍',
          date: '12 月 18 日',
          title: '《Introduction to Linear Algebra》',
          tags: ['奇异值分解（SVD）几何直觉', '低秩近似']
        },
        {
          kind: '网页',
          date: '12 月 14 日',
          title: '模型上下文协议（MCP）官方规范',
          tags: ['规范提案机制（SEP）', '工具调用边界']
        }
      ]
    },
    month: {
      nodes: '34',
      reviews: '62',
      sources: '29',
      breakdown: '6 篇论文 · 9 篇博客 · 2 本书籍 · 12 个网页',
      activeDays: 30,
      timeline: [
        {
          kind: '论文',
          date: '12 月 25 日',
          title: '《DeepSeek-V4.1-Flash 技术报告》',
          tags: ['因果编码器—解码器（CED）', '全局 KV 逐层投影']
        },
        {
          kind: '博客',
          date: '12 月 22 日',
          title: 'Anthropic Engineering',
          tags: ['智能体 Harness 边界', '权限隔离原则']
        },
        {
          kind: '论文',
          date: '12 月 20 日',
          title: '《FlashAttention: IO-Awareness》',
          tags: ['在线 Softmax 重标定', 'HBM 访存瓶颈']
        },
        {
          kind: '书籍',
          date: '12 月 18 日',
          title: '《Introduction to Linear Algebra》',
          tags: ['奇异值分解（SVD）几何直觉', '低秩近似']
        }
      ]
    },
    week: {
      nodes: '9',
      reviews: '19',
      sources: '8',
      breakdown: '2 篇论文 · 3 篇博客 · 1 本书籍 · 2 个网页',
      activeDays: 7,
      timeline: [
        {
          kind: '论文',
          date: '12 月 28 日',
          title: '《SWE-bench Verified 评测分析》',
          tags: ['测试床隔离设计', '独立验证依据']
        },
        {
          kind: '论文',
          date: '12 月 25 日',
          title: '《DeepSeek-V4.1-Flash 技术报告》',
          tags: ['因果编码器—解码器（CED）', '全局 KV 逐层投影']
        },
        {
          kind: '博客',
          date: '12 月 24 日',
          title: 'Thinking Machines Lab · 推理系统札记',
          tags: ['Prefill 与 Decode 分离', '显存带宽墙']
        },
        {
          kind: '网页',
          date: '12 月 23 日',
          title: 'Stanford CS336 课程讲义',
          tags: ['张量并行通信开销', '算子融合']
        }
      ]
    }
  };

  let currentRange = 'year';
  let currentFilter = 'all';

  const kpiNodesEl = document.querySelector('[data-kpi-nodes]');
  const kpiReviewsEl = document.querySelector('[data-kpi-reviews]');
  const kpiSourcesEl = document.querySelector('[data-kpi-sources]');
  const kpiBreakdownEl = document.querySelector('[data-kpi-breakdown]');
  const timelineListEl = document.querySelector('[data-timeline-list]');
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

  function renderTimeline() {
    if (!timelineListEl) return;
    const items = rangeData[currentRange].timeline.filter(
      (item) => currentFilter === 'all' || item.kind === currentFilter
    );
    if (!items.length) {
      timelineListEl.innerHTML = '<div class="timeline-item"><p class="timeline-source-title">当前时间范围下暂无该分类记录，试试切换到「全部」或「近一年」。</p></div>';
      return;
    }
    timelineListEl.innerHTML = items
      .map(
        (item) => `
      <article class="timeline-item">
        <div class="timeline-meta">
          <span class="kind-badge kind-${item.kind}">${item.kind}</span>
          <span class="mono">${item.date}</span>
        </div>
        <h4 class="timeline-source-title">${item.title}</h4>
        <div class="timeline-tags">
          ${item.tags.map((t) => `<span class="timeline-tag">${t}</span>`).join('')}
        </div>
      </article>
    `
      )
      .join('');
  }

  function renderRange() {
    const data = rangeData[currentRange];
    if (!data) return;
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
      renderRange();
    });
  });

  document.querySelectorAll('[data-filter]').forEach((btn) => {
    btn.addEventListener('click', () => {
      currentFilter = btn.dataset.filter;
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
