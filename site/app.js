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

  /* ---------- Scenario 1: Ambient Sync Card Toggle ---------- */
  const syncCard = document.querySelector('[data-sync-card]');
  const syncToggle = document.querySelector('[data-sync-toggle]');
  if (syncCard && syncToggle) {
    syncToggle.addEventListener('click', () => {
      const open = syncCard.classList.toggle('is-open');
      syncToggle.setAttribute('aria-expanded', String(open));
    });
  }

  /* ---------- Scenario 2: Active Recall Card ---------- */
  const recallQuestions = [
    {
      counter: '今日巩固 · 第 10 / 10 题',
      bar: '100%',
      title: 'CED 架构的 Prefill 阶段',
      body: 'Prefill 时，底部编码器层、上半部全局 KV 与上半部滑动窗口注意力（SWA）分别怎样协作？',
      anchor: '回忆 · 12 月 25 日 · DeepSeek-V4.1-Flash 第 2.2 节',
      correctBadge: '理解准确 · 掌握度 10 → 20',
      correctNote: '准确抓住了职责分工：底部编码器一次产出共享表示，上半部由全局 KV 锚定远距依赖、SWA 高效处理局部上下文，避免重复投影。',
      misBadge: '已记入误区本 · 明日再巩固',
      misNote: '容易混淆的一点：并非把全局 KV 和 SWA 串行叠加，而是共用底部编码器表示后，在上半部按分工协同处理长短程依赖。'
    },
    {
      counter: '加练巩固 · 第 1 / 5 题',
      bar: '20%',
      title: 'FlashAttention 提速的真正瓶颈',
      body: '为什么 FlashAttention 在反向传播里宁愿重算部分注意力矩阵、略微增加理论 FLOPs，端到端速度反而快得多？',
      anchor: '回忆 · 12 月 20 日 · FlashAttention 原论文第 3 节',
      correctBadge: '理解准确 · 掌握度 60 → 70',
      correctNote: '抓住了硬件本质：现代 GPU 的主要瓶颈在于 HBM 带宽而非算力，用少量片上 SRAM 重算换取 HBM 读写大幅下降，端到端反而更快。',
      misBadge: '已记入误区本 · 明日再巩固',
      misNote: '注意不要用理论 FLOPs 估算墙钟时间——注意力算子是典型的 Memory-Bound，决定速度的是 HBM 访存量而非纯浮点运算次数。'
    }
  ];

  let recallIndex = 0;
  let recallMode = 'correct';

  const recallCounterEl = document.querySelector('[data-recall-counter]');
  const recallBarEl = document.querySelector('[data-recall-bar]');
  const recallTitleEl = document.querySelector('[data-recall-title]');
  const recallBodyEl = document.querySelector('[data-recall-body]');
  const recallAnchorEl = document.querySelector('[data-recall-anchor-text]');
  const recallFeedbackEl = document.querySelector('[data-recall-feedback]');
  const feedbackBadgeEl = document.querySelector('[data-feedback-badge]');
  const feedbackNoteEl = document.querySelector('[data-feedback-note]');
  const modeButtons = document.querySelectorAll('[data-recall-mode]');
  const nextQBtn = document.querySelector('[data-recall-next]');

  function renderRecall() {
    const q = recallQuestions[recallIndex];
    if (!q || !recallTitleEl) return;
    recallCounterEl.textContent = q.counter;
    recallBarEl.style.width = q.bar;
    recallTitleEl.textContent = q.title;
    recallBodyEl.textContent = q.body;
    recallAnchorEl.textContent = q.anchor;

    const isCorrect = recallMode === 'correct';
    recallFeedbackEl.classList.toggle('is-correct', isCorrect);
    recallFeedbackEl.classList.toggle('is-misconception', !isCorrect);
    feedbackBadgeEl.textContent = isCorrect ? q.correctBadge : q.misBadge;
    feedbackNoteEl.textContent = isCorrect ? q.correctNote : q.misNote;

    modeButtons.forEach((btn) => {
      const active = btn.dataset.recallMode === recallMode;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', String(active));
    });
  }

  modeButtons.forEach((btn) => {
    btn.addEventListener('click', () => {
      recallMode = btn.dataset.recallMode;
      renderRecall();
    });
  });

  if (nextQBtn) {
    nextQBtn.addEventListener('click', () => {
      recallIndex = (recallIndex + 1) % recallQuestions.length;
      recallMode = 'correct';
      renderRecall();
    });
  }

  /* ---------- Scenario 3: Interactive Knowledge Forest + Cognitive Dossier ---------- */
  const forestGroups = [
    {
      domain: '大模型与系统前沿',
      avg: 64,
      nodes: [
        {
          id: 'flash-attn',
          name: 'FlashAttention · 在线 Softmax',
          level: '掌握',
          score: 80,
          tier: 'high',
          trail: [10, 30, 60, 80],
          points: [
            '分块遍历时流式维护最大值与归一化分母，读入新块时统一指数重标定，数学上与全局 Softmax 等价。',
            '核心加速来自减少高带宽显存（HBM）的读写访存次数，而非降低理论浮点计算量。'
          ],
          insight: '「本质上和流式计算方差一样，都是把原本需要全局扫描的归一化，拆解成可合并的在线状态更新。」',
          misconception: '曾误以为 FlashAttention 主要靠减少理论 FLOPs 提速，实际瓶颈在于 HBM 访存 I/O。',
          sources: ['FlashAttention 原论文', 'Stanford CS336 讲义']
        },
        {
          id: 'ced',
          name: '因果编码器—解码器（CED）',
          level: '熟悉',
          score: 60,
          tier: 'mid',
          trail: [10, 20, 40, 60],
          points: [
            '底部共享编码器层一次提取表征，上半部将全局 KV 与局部滑动窗口注意力按层分工协作。',
            '在长上下文推理中显著压缩 KV Cache 显存占用，同时保留远距离信息检索能力。'
          ],
          insight: '「把‘看全局’和‘看局部’分层解耦，就像读书时先通览目录结构，再逐段细读。」',
          misconception: '曾以为滑动窗口会直接丢失早期关键信息，忽略了上半部稀疏全局 KV 的跨距锚定作用。',
          sources: ['DeepSeek-V4.1-Flash 技术报告', '长上下文架构笔记']
        },
        {
          id: 'harness',
          name: '智能体 Harness 与权限边界',
          level: '熟悉',
          score: 70,
          tier: 'mid',
          trail: [10, 30, 50, 70],
          points: [
            '模型能力之外，任务拆解、工具接口、沙箱权限与观测反馈构成的 Harness 往往决定真实可用上限。',
            '高风险动作必须通过最小权限与显式确认边界隔离，避免把提示词约束当成安全边界。'
          ],
          insight: '「好模型像强劲的发动机，Harness 才是底盘、刹车和仪表盘。」',
          misconception: '曾过度依赖在系统提示词里反复叮嘱模型“不要误操作”，忽视了工具层硬边界的必要性。',
          sources: ['Anthropic Engineering', 'MCP 官方规范']
        }
      ]
    },
    {
      domain: '数学与方法论',
      avg: 78,
      nodes: [
        {
          id: 'svd',
          name: '奇异值分解（SVD）与低秩近似',
          level: '掌握',
          score: 85,
          tier: 'high',
          trail: [30, 50, 70, 85],
          points: [
            '任意实矩阵都可分解为正交旋转、沿主轴缩放与再旋转三步几何变换。',
            '截断前 k 个最大奇异值即可在 Frobenius 范数下得到最优的秩 k 近似，是 LoRA 与主成分分析的共同底座。'
          ],
          insight: '「奇异值大小就是矩阵在各个正交方向上的‘信息含金量’，低秩近似本质上是只保留主干。」',
          misconception: '曾把 SVD 与特征值分解混为一谈，忽略了 SVD 适用于任意长方形矩阵且左右奇异向量始终正交。',
          sources: ['《Introduction to Linear Algebra》', 'LoRA 论文精读']
        },
        {
          id: 'bayes',
          name: '贝叶斯推断与先验更新',
          level: '熟悉',
          score: 70,
          tier: 'mid',
          trail: [20, 40, 55, 70],
          points: [
            '后验分布正比于先验信念与观测似然的乘积，随着证据累积，先验权重会自然退让给数据。',
            '正则化项在概率视角下对应对参数施加特定先验分布（如 L2 对应高斯先验）。'
          ],
          insight: '「先验不是偏见，而是把你过去积累的经验显式写进公式，再接受新证据的持续修正。」',
          misconception: '曾觉得选了先验就带有主观随意性，实际在样本稀缺时合理先验反而是防止过拟合的关键护栏。',
          sources: ['概率图模型课程笔记', '《统计学习方法》']
        }
      ]
    },
    {
      domain: '跨学科与通识',
      avg: 52,
      nodes: [
        {
          id: 'mechanism-design',
          name: '博弈论 · 机制设计',
          level: '较为了解',
          score: 50,
          tier: 'low',
          trail: [10, 20, 35, 50],
          points: [
            '机制设计被称为“逆向博弈论”：先设定希望达成的社会或系统目标，再倒推激励相容的规则。',
            '维克里二价拍卖通过让胜者支付次高价，使“说真话”成为每个参与者的占优策略。'
          ],
          insight: '「好的制度不靠要求每个人都大公无私，而是让理性自利的选择自然导向整体最优。」',
          misconception: '曾把机制设计等同于事后惩罚违规，其实精髓在于事前对齐激励结构。',
          sources: ['经济学通识讲义', '算法博弈论导读']
        },
        {
          id: 'falsifiability',
          name: '科学哲学 · 可证伪性',
          level: '熟悉',
          score: 60,
          tier: 'mid',
          trail: [10, 30, 45, 60],
          points: [
            '波普尔提出科学命题的核心划界标准并非“总能找到佐证”，而是“能够给出可能推翻它的观测条件”。',
            '在实验设计与论文消融中，可证伪性要求先明确什么反例会否定自己的假设。'
          ],
          insight: '「一个什么结果都能自圆其说的理论，其实什么也没预测。」',
          misconception: '曾以为被证伪一次就彻底否定整个研究纲领，后来理解实际科研中还涉及辅助假设与拉卡托斯保护带。',
          sources: ['《猜想与反驳》', '科研方法论 seminar']
        }
      ]
    }
  ];

  const allNodes = forestGroups.flatMap((g) => g.nodes.map((n) => ({ ...n, domain: g.domain })));
  let activeNodeId = 'flash-attn';

  const forestListEl = document.querySelector('[data-forest-list]');
  const dossierDomainEl = document.querySelector('[data-dossier-domain]');
  const dossierTitleEl = document.querySelector('[data-dossier-title]');
  const dossierBadgeEl = document.querySelector('[data-dossier-badge]');
  const dossierSparkEl = document.querySelector('[data-dossier-spark]');
  const dossierTrailEl = document.querySelector('[data-dossier-trail]');
  const dossierPointsEl = document.querySelector('[data-dossier-points]');
  const dossierInsightEl = document.querySelector('[data-dossier-insight]');
  const dossierMisEl = document.querySelector('[data-dossier-misconception]');
  const dossierSourcesEl = document.querySelector('[data-dossier-sources]');

  function buildSparklineSVG(trail) {
    const w = 116;
    const h = 30;
    const padX = 6;
    const padY = 5;
    const coords = trail.map((v, i) => {
      const x = padX + (i / (trail.length - 1)) * (w - padX * 2);
      const y = h - padY - (v / 100) * (h - padY * 2);
      return [x, y];
    });
    const d = coords.map((p, i) => `${i === 0 ? 'M' : 'L'}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' ');
    const area = `${d} L${coords[coords.length - 1][0].toFixed(1)} ${h} L${coords[0][0].toFixed(1)} ${h} Z`;
    const dots = coords
      .map((p, i) => {
        const last = i === coords.length - 1;
        return `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="${last ? 3.2 : 2.1}" fill="${last ? 'var(--spark-dot-end)' : 'var(--spark-dot)'}" />`;
      })
      .join('');
    return `
      <path d="${area}" fill="var(--spark-fill)" />
      <path d="${d}" stroke="var(--spark-stroke)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" fill="none" />
      ${dots}
    `;
  }

  function renderForestList() {
    if (!forestListEl) return;
    forestListEl.innerHTML = forestGroups
      .map(
        (group) => `
        <div class="forest-group">
          <div class="forest-group-head">
            <span class="forest-group-name">${group.domain}</span>
            <span class="forest-group-avg mono">整体掌握 ${group.avg}</span>
          </div>
          <div class="forest-nodes">
            ${group.nodes
              .map(
                (n) => `
              <button type="button" class="forest-node-btn ${n.id === activeNodeId ? 'is-active' : ''}" data-node-id="${n.id}">
                <span class="node-left">
                  <span class="leaf-dot leaf-${n.tier}"></span>
                  <span class="node-name">${n.name}</span>
                </span>
                <span class="node-score mono">${n.level} · ${n.score}</span>
              </button>
            `
              )
              .join('')}
          </div>
        </div>
      `
      )
      .join('');

    forestListEl.querySelectorAll('[data-node-id]').forEach((btn) => {
      btn.addEventListener('click', () => {
        activeNodeId = btn.dataset.nodeId;
        renderForestList();
        renderDossier();
      });
    });
  }

  function renderDossier() {
    const node = allNodes.find((n) => n.id === activeNodeId);
    if (!node || !dossierTitleEl) return;
    dossierDomainEl.textContent = node.domain;
    dossierTitleEl.textContent = node.name;
    dossierBadgeEl.textContent = `${node.level} · ${node.score}`;
    dossierSparkEl.innerHTML = buildSparklineSVG(node.trail);
    dossierTrailEl.textContent = node.trail.join(' → ');
    dossierPointsEl.innerHTML = node.points.map((p) => `<li>${p}</li>`).join('');
    dossierInsightEl.textContent = node.insight;
    dossierMisEl.textContent = node.misconception;
    dossierSourcesEl.innerHTML = node.sources
      .map((s) => `<span class="dossier-source-chip">${s}</span>`)
      .join('');
  }

  renderForestList();
  renderDossier();

  /* ---------- Scenario 4: Range Switcher + 365-Day Heatmap + Timeline ---------- */
  const rangeData = {
    year: {
      nodes: '312',
      reviews: '486',
      sources: '255',
      breakdown: '42 篇论文 · 68 篇博客 · 15 本书籍 · 130 个网页',
      activeDays: 364,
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
  const inspectDateEl = document.querySelector('[data-inspect-date]');
  const inspectDetailEl = document.querySelector('[data-inspect-detail]');

  const sampleSources = [
    '《DeepSeek-V4.1-Flash 技术报告》',
    '《FlashAttention 原论文》',
    'Anthropic Engineering',
    '《Introduction to Linear Algebra》',
    'Stanford CS336 课程讲义',
    '模型上下文协议（MCP）官方规范',
    '《猜想与反驳》',
    '算法博弈论导读'
  ];

  const totalDays = 364;
  const endDate = new Date(2026, 11, 29);
  const heatDays = [];

  for (let i = 0; i < totalDays; i++) {
    const offset = totalDays - 1 - i;
    const d = new Date(endDate);
    d.setDate(endDate.getDate() - offset);
    const month = d.getMonth() + 1;
    const day = d.getDate();
    const label = `${month} 月 ${day} 日`;

    const wave = Math.sin(i * 0.21) + Math.cos(i * 0.085) + Math.sin(i * 0.63) * 0.5;
    let level = 0;
    if (offset < 21) {
      level = ((i * 7 + offset * 3) % 3) + 2;
      if (offset === 4) level = 4;
    } else if (wave > 1.25) {
      level = 4;
    } else if (wave > 0.45) {
      level = 3;
    } else if (wave > -0.25) {
      level = 2;
    } else if (wave > -0.95) {
      level = 1;
    } else {
      level = 0;
    }

    const newCount = level === 0 ? 0 : Math.max(1, Math.min(4, level));
    const reviewCount = level === 0 ? 0 : level + ((i % 2) ? 1 : 0);
    const src = sampleSources[i % sampleSources.length];
    const isDec25 = month === 12 && day === 25;

    heatDays.push({
      index: i,
      offset,
      label,
      level,
      detail: isDec25
        ? '新增 3 个知识点 · 巩固提分 4 次 · 来自《DeepSeek-V4.1-Flash 技术报告》'
        : level === 0
          ? '当日休息沉淀 · 保持思维呼吸节奏'
          : `新增 ${newCount} 个知识点 · 巩固提分 ${reviewCount} 次 · 来自${src}`
    });
  }

  let selectedHeatIndex = heatDays.findIndex((d) => d.label === '12 月 25 日');
  if (selectedHeatIndex < 0) selectedHeatIndex = heatDays.length - 1;

  function renderHeatmap() {
    if (!heatmapGridEl) return;
    const activeWindow = rangeData[currentRange].activeDays;
    heatmapGridEl.innerHTML = '';
    const frag = document.createDocumentFragment();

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
