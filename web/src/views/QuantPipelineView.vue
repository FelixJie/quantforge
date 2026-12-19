<template>
  <div class="qp-root">
    <!-- 顶部 -->
    <div class="qp-header">
      <div class="qp-header-left">
        <h1 class="qp-title">量化决策流水线 <span class="qf-en">Quant Pipeline</span></h1>
        <span class="qp-subtitle">多源信号融合 · 落库跟踪 · 自动结算测胜率 · 收盘后 15:30 自主跑</span>
      </div>
      <div class="qp-header-right">
        <input type="date" v-model="selectedDate" class="qp-date" @change="loadAll" />
        <button class="qp-btn" :class="{ loading: running }" @click="triggerRun" :disabled="running">
          {{ running ? '运行中…' : '手动触发' }}
        </button>
        <button class="qp-btn qp-btn-ghost" :class="{ loading: loading }" @click="loadAll" :disabled="loading">刷新</button>
      </div>
    </div>

    <!-- 策略说明(动态读后端配置) -->
    <section v-if="strategy.title" class="qp-card qp-strategy">
      <div class="qp-card-head">
        <h2>{{ strategy.title }}</h2>
        <span class="qp-hint">{{ strategy.summary }}</span>
      </div>
      <div class="qp-strat-grid">
        <div class="qp-strat-col">
          <h3>信号源(融合权重)</h3>
          <div v-for="s in strategy.signal_sources || []" :key="s.key" class="qp-strat-src">
            <span class="qp-strat-name">{{ s.label }}</span>
            <div class="qp-score-bar"><div class="qp-score-fill" :style="{ width: (s.weight*100/0.3) + '%' }"></div></div>
            <span class="qp-strat-w">{{ (s.weight*100).toFixed(0) }}%</span>
          </div>
          <div class="qp-strat-note">地板 {{ strategy.fusion?.norm_floor }} + 共识 +{{ (strategy.fusion?.consensus_bonus_per_source*100).toFixed(0) }}%/源</div>
        </div>
        <div class="qp-strat-col">
          <h3>买卖规则</h3>
          <div class="qp-strat-rule"><b>买入</b> {{ strategy.buy_rule?.condition }} <span class="qp-hint">({{ strategy.buy_rule?.meaning }})</span></div>
          <div v-for="r in strategy.sell_rules || []" :key="r.reason" class="qp-strat-rule">
            <b>{{ r.reason === 'stop_loss' ? '止损' : '止盈' }}</b> {{ r.condition }}
          </div>
          <div class="qp-strat-rule"><b>级别</b> 买=现价 / 止=×0.94 / 目=×1.12 <span class="qp-hint">(盈亏比 {{ strategy.levels_derive?.risk_reward }})</span></div>
        </div>
        <div class="qp-strat-col">
          <h3>仓位/费用</h3>
          <div class="qp-strat-rule"><b> sizing</b> {{ strategy.sizing?.method }} <span class="qp-hint">risk {{ (strategy.sizing?.risk_pct*100).toFixed(1) }}%</span></div>
          <div class="qp-strat-rule"><b>持仓上限</b> {{ strategy.sizing?.max_positions_label }} / <b>单票</b> {{ strategy.sizing?.max_pos_pct_label }}</div>
          <div class="qp-strat-rule"><b>T+1</b> {{ strategy.t_plus_1?.rule }}</div>
          <div class="qp-strat-rule"><b>费用</b> 佣金 {{ (strategy.fees?.commission_rate*100).toFixed(3) }}% 最低{{ strategy.fees?.commission_min }}元 / 印花 {{ (strategy.fees?.stamp_duty*100).toFixed(2) }}%(卖)</div>
          <div class="qp-strat-note">{{ strategy.backtest_proxy?.note }}</div>
        </div>
      </div>
    </section>

    <!-- 标签切换:决策流水线 / 虚拟盘 / 策略复盘 -->
    <div class="qp-tabs">
      <button class="qp-tab" :class="{ on: tab === 'pipeline' }" @click="tab = 'pipeline'">决策流水线</button>
      <button class="qp-tab" :class="{ on: tab === 'paper' }" @click="switchTab('paper')">
        虚拟盘
        <span v-if="paper.status === 'running'" class="qp-tab-dot on"></span>
        <span v-else-if="paper.n_positions > 0" class="qp-tab-dot"></span>
      </button>
      <button class="qp-tab" :class="{ on: tab === 'replay' }" @click="switchTab('replay')">策略复盘</button>
    </div>

    <!-- ───── 决策流水线 ───── -->
    <template v-if="tab === 'pipeline'">
    <!-- 状态卡 -->
    <section class="qp-status-card" :class="statusClass">
      <div class="qp-status-main">
        <span class="qp-stage-badge">{{ stageLabel }}</span>
        <span v-if="status.error" class="qp-error">{{ status.error }}</span>
        <span v-else-if="status.finished_at" class="qp-done">完成 · {{ status.finished_at?.slice(11) }}</span>
        <span v-else-if="status.pending" class="qp-pending">所选日期尚未运行</span>
        <span v-else class="qp-running">运行中…</span>
      </div>
      <div class="qp-status-meta">
        <span v-if="status.n_candidates != null">候选 {{ status.n_candidates }}</span>
        <span v-if="status.n_registered != null">跟踪 {{ status.n_registered }}</span>
        <span v-for="(cnt, src) in status.source_counts || {}" :key="src" class="qp-src-chip">{{ srcLabel(src) }} {{ cnt }}</span>
      </div>
      <div class="qp-durations" v-if="status.durations">
        <span v-for="(d, k) in status.durations" :key="k">{{ stageLabel2(k) }} {{ d }}s</span>
      </div>
    </section>

    <!-- 主区:候选表 + 日报 -->
    <div class="qp-grid">
      <!-- 候选表 -->
      <section class="qp-card qp-cands">
        <div class="qp-card-head">
          <h2>融合候选 Top{{ candidates.length }}</h2>
          <router-link v-if="candidates.length" class="qp-code" :to="backtestLink(candidates)">逐股回测前 {{ Math.min(candidates.length, 10) }} 只</router-link>
          <span class="qp-hint">综合分 = 多源加权(0.3 地板 + 共识加成),levels 来自动能/趋势</span>
        </div>
        <div v-if="candidatesError" class="qp-empty">候选读取失败，请刷新重试</div>
        <div v-else-if="!candidates.length && !loading" class="qp-empty">所选日期暂无候选</div>
        <table v-else class="qp-table">
          <thead>
            <tr>
              <th>#</th><th>代码/名称</th><th>综合分</th><th>票</th><th>来源</th>
              <th>买/止/目</th><th>涨%</th><th>行业</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(c, i) in candidates" :key="c.code">
              <td>{{ i + 1 }}</td>
              <td>
                <router-link :to="`/stock/${c.code}`" class="qp-code">{{ c.code }}</router-link>
                <span class="qp-name">{{ c.name }}</span>
              </td>
              <td>
                <div class="qp-score-bar"><div class="qp-score-fill" :style="{ width: c.score_pct + '%' }"></div></div>
                <span class="qp-score-num">{{ c.score_pct }}</span>
              </td>
              <td><span class="qp-votes" :class="{ high: c.votes >= 3 }">{{ c.votes }}</span></td>
              <td>
                <span v-for="s in c.sources" :key="s" class="qp-src-tag" :class="'src-' + s">{{ srcLabel(s) }}</span>
              </td>
              <td class="qp-levels">
                <span class="qp-lv buy">{{ fmt(c.levels?.buy) }}</span>
                <span class="qp-lv stop">{{ fmt(c.levels?.stop) }}</span>
                <span class="qp-lv target">{{ fmt(c.levels?.target) }}</span>
              </td>
              <td :class="(c.change_pct || 0) >= 0 ? 'up' : 'down'">{{ fmtPct(c.change_pct) }}</td>
              <td class="qp-ind">{{ c.industry || '-' }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 日报 -->
      <section class="qp-card qp-report">
        <div class="qp-card-head"><h2>今日决策</h2></div>
        <div v-if="report.pending" class="qp-empty">日报生成中…</div>
        <template v-else>
          <div v-if="report.ai_summary" class="qp-ai-summary">{{ report.ai_summary }}</div>

          <div v-if="report.market?.indices?.length" class="qp-sub">
            <h3>市场语境</h3>
            <div class="qp-idx-row">
              <span v-for="ix in report.market.indices.slice(0, 6)" :key="ix.code" class="qp-idx">
                <span class="qp-idx-name">{{ ix.name }}</span>
                <span :class="(ix.change_pct || 0) >= 0 ? 'up' : 'down'">{{ fmtPct(ix.change_pct) }}</span>
              </span>
            </div>
          </div>

          <div v-if="report.sector_heat?.length" class="qp-sub">
            <h3>板块热度</h3>
            <div class="qp-heat-row" v-for="h in report.sector_heat.slice(0, 8)" :key="h.industry">
              <span class="qp-heat-name">{{ h.industry }}</span>
              <span class="qp-heat-count">{{ h.count }}只</span>
              <span class="qp-heat-score">均分{{ h.avg_score }}</span>
            </div>
          </div>

          <div v-if="report.risk_flags?.length" class="qp-sub">
            <h3>风险标记</h3>
            <div class="qp-risk" v-for="f in report.risk_flags" :key="f.code">
              <router-link :to="`/stock/${f.code}`" class="qp-code">{{ f.code }}</router-link>
              <span>{{ f.flag }}</span>
            </div>
          </div>
        </template>
      </section>
    </div>

    <!-- 历史 + 命中率 -->
    <section class="qp-card qp-history">
      <div class="qp-card-head">
        <h2>历史与命中率</h2>
        <span class="qp-hint">跟踪预测落 predictions(pick_strategy=quant),由 VERIFY_DAILY 结算</span>
      </div>
      <div class="qp-hist-grid">
        <div class="qp-winrate" v-if="winrate">
          <div v-for="h in winrate.horizons || []" :key="h.key" class="qp-wr-item" v-show="h.total">
            <span class="qp-wr-label">{{ h.label }}</span>
            <span class="qp-wr-rate" :class="wrClass(h)">{{ h.win_rate == null ? '-' : h.win_rate + '%' }}</span>
            <span class="qp-wr-meta">{{ h.win }}胜{{ h.loss }}负 / 均{{ h.avg_change ?? '-' }}%</span>
          </div>
        </div>
        <div class="qp-hist-list">
          <div class="qp-hist-th">
            <span>日期</span><span>阶段</span><span>候选</span><span>跟踪</span><span>来源</span>
          </div>
          <div v-for="d in history" :key="d.date" class="qp-hist-row" :class="{ err: d.error }">
            <span class="qp-hist-date">{{ d.date }}</span>
            <span :class="'stg-' + d.stage">{{ stageLabel3(d.stage) }}</span>
            <span>{{ d.n_candidates }}</span>
            <span>{{ d.n_registered }}</span>
            <span class="qp-hist-srcs">
              <span v-for="(cnt, s) in d.source_counts || {}" :key="s" class="qp-src-mini">{{ srcLabel(s) }}{{ cnt }}</span>
            </span>
          </div>
        </div>
      </div>
    </section>
    </template><!-- /决策流水线 -->

    <!-- ───── 虚拟盘模拟 ───── -->
    <template v-else-if="tab === 'paper'">
    <!-- 概览卡 -->
    <section class="qp-card qp-paper-overview">
      <div class="qp-paper-stats">
        <div class="qp-stat">
          <span class="qp-stat-label">状态</span>
          <span class="qp-stat-val" :class="'ps-' + paper.status">{{ paperStatus }}</span>
        </div>
        <div class="qp-stat">
          <span class="qp-stat-label">总权益</span>
          <span class="qp-stat-val">{{ fmtMoney(paper.equity) }}</span>
        </div>
        <div class="qp-stat">
          <span class="qp-stat-label">现金</span>
          <span class="qp-stat-val">{{ fmtMoney(paper.cash) }}</span>
        </div>
        <div class="qp-stat">
          <span class="qp-stat-label">持仓数</span>
          <span class="qp-stat-val">{{ paper.n_positions || 0 }}</span>
        </div>
        <div class="qp-stat">
          <span class="qp-stat-label">已实现盈亏</span>
          <span class="qp-stat-val" :class="pnlClass(paper.realized_pnl)">{{ fmtSigned(paper.realized_pnl) }}</span>
        </div>
        <div class="qp-stat">
          <span class="qp-stat-label">浮动盈亏</span>
          <span class="qp-stat-val" :class="pnlClass(paper.unrealized_pnl)">{{ fmtSigned(paper.unrealized_pnl) }}</span>
        </div>
        <div class="qp-stat qp-stat-pct">
          <span class="qp-stat-label">总收益率</span>
          <span class="qp-stat-val" :class="pnlClass(paper.total_pnl)">
            {{ fmtSigned(paper.total_pnl) }} ({{ paper.total_pnl_pct >= 0 ? '+' : '' }}{{ paper.total_pnl_pct }}%)
          </span>
        </div>
      </div>
      <div class="qp-paper-controls">
        <span class="qp-market-tag" :class="{ open: paper.market_open }">
          {{ paper.market_open ? '● 盘中' : '○ 非盘中' }}
        </span>
        <button v-if="paper.status !== 'running'" class="qp-btn" @click="paperStart">启动</button>
        <button v-else class="qp-btn qp-btn-warn" @click="paperStop">暂停</button>
        <button class="qp-btn qp-btn-ghost" @click="paperStep" :disabled="paper.stepLoading">手动决策一轮</button>
        <button class="qp-btn qp-btn-danger" @click="paperReset">重置</button>
        <button class="qp-btn qp-btn-ghost" @click="loadPaper" :disabled="paperLoading">刷新</button>
      </div>
      <div v-if="paper.started_at" class="qp-paper-meta">启动于 {{ paper.started_at }} · 更新于 {{ paper.updated_at }}</div>
    </section>

    <!-- 权益曲线 + 历史快照 -->
    <section class="qp-card qp-equity">
      <div class="qp-card-head">
        <h2>权益曲线 ({{ history2.snapshots?.length || 0 }})</h2>
        <span class="qp-hint">每日收盘快照 · 持续累积 · T+1</span>
      </div>
      <div v-if="!history2.equity_curve?.length" class="qp-empty">暂无历史快照(收盘后自动生成,或等待首个交易日)</div>
      <template v-else>
        <div class="qp-curve-wrap">
          <svg class="qp-curve" :viewBox="`0 0 ${curveW} ${curveH}`" preserveAspectRatio="none">
            <defs>
              <linearGradient :id="'qpfill'" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" :stop-color="curveUp ? '#22c55e' : '#ef4444'" stop-opacity="0.25" />
                <stop offset="100%" stop-color="transparent" />
              </linearGradient>
            </defs>
            <polyline :points="curveAreaPts" :fill="`url(#qpfill)`" stroke="none" />
            <polyline :points="curveLinePts" fill="none" :stroke="curveUp ? '#22c55e' : '#ef4444'" stroke-width="1.6" />
          </svg>
          <div class="qp-curve-meta">
            <span class="qp-curve-val">{{ fmtMoney(curveLast) }}</span>
            <span :class="curveUp ? 'up' : 'down'">
              {{ curveLastPct >= 0 ? '+' : '' }}{{ curveLastPct }}%
            </span>
            <span class="qp-curve-range">{{ curveDates[0] }} ~ {{ curveDates[curveDates.length-1] }}</span>
          </div>
        </div>
        <div class="qp-snap-list">
          <div class="qp-snap-th">
            <span>日期</span><span>权益</span><span>收益率</span><span>持仓数</span><span>已实现</span>
          </div>
          <div v-for="s in history2.snapshots" :key="s.date" class="qp-snap-row">
            <span class="qp-snap-date">{{ s.date }}</span>
            <span>{{ fmtMoney(s.equity) }}</span>
            <span :class="s.total_pnl_pct >= 0 ? 'up' : 'down'">{{ s.total_pnl_pct >= 0 ? '+' : '' }}{{ s.total_pnl_pct }}%</span>
            <span>{{ s.n_positions }}</span>
            <span :class="pnlClass(s.realized_pnl)">{{ fmtSigned(s.realized_pnl) }}</span>
          </div>
        </div>
      </template>
    </section>

    <div class="qp-grid qp-paper-grid">
      <!-- 持仓表 -->
      <section class="qp-card qp-pos">
        <div class="qp-card-head"><h2>持仓 ({{ paper.positions?.length || 0 }})</h2></div>
        <div v-if="!paper.positions?.length" class="qp-empty">暂无持仓</div>
        <table v-else class="qp-table">
          <thead>
            <tr>
              <th>代码/名称</th><th>持仓</th><th>可卖</th><th>均价</th><th>现价</th>
              <th>止/目</th><th>市值</th><th>浮盈</th><th>浮盈%</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="p in paper.positions" :key="p.code">
              <td>
                <router-link :to="`/stock/${p.code}`" class="qp-code">{{ p.code }}</router-link>
                <span class="qp-name">{{ p.name }}</span>
              </td>
              <td>{{ p.volume }}</td>
              <td :class="{ frozen: (p.available_volume ?? p.volume) < p.volume }">
                {{ p.available_volume ?? p.volume }}
                <span v-if="(p.available_volume ?? p.volume) < p.volume" class="qp-t1">T+1</span>
              </td>
              <td>{{ fmt(p.avg_price) }}</td>
              <td>{{ fmt(p.current_price) }}</td>
              <td class="qp-levels">
                <span class="qp-lv stop">{{ fmt(p.stop_price) }}</span>
                <span class="qp-lv target">{{ fmt(p.target_price) }}</span>
              </td>
              <td>{{ fmtMoney(p.market_value) }}</td>
              <td :class="pnlClass(p.unrealized_pnl)">{{ fmtSigned(p.unrealized_pnl) }}</td>
              <td :class="pnlClass(p.unrealized_pnl_pct)">{{ fmtPct(p.unrealized_pnl_pct) }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 交易流水 -->
      <section class="qp-card qp-trades">
        <div class="qp-card-head"><h2>交易流水 ({{ paper.trades?.length || 0 }})</h2></div>
        <div v-if="!paper.trades?.length" class="qp-empty">暂无交易</div>
        <div v-else class="qp-trade-list">
          <div v-for="(t, i) in paper.trades" :key="i" class="qp-trade" :class="'side-' + t.side">
            <span class="qp-trade-side">{{ t.side === 'buy' ? '买' : '卖' }}</span>
            <router-link :to="`/stock/${t.code}`" class="qp-code">{{ t.code }}</router-link>
            <span class="qp-trade-name">{{ t.name }}</span>
            <span class="qp-trade-vol">{{ t.volume }}@{{ fmt(t.price) }}</span>
            <span class="qp-trade-reason">{{ reasonLabel(t.reason) }}</span>
            <span v-if="t.side === 'sell'" class="qp-trade-pnl" :class="pnlClass(t.realized_pnl)">{{ fmtSigned(t.realized_pnl) }}</span>
            <span class="qp-trade-ts">{{ t.ts?.slice(11) }}</span>
          </div>
        </div>
      </section>
    </div>
    </template><!-- /虚拟盘 -->

    <!-- ───── 策略复盘 ───── -->
    <template v-else-if="tab === 'replay'">
    <!-- 配置卡 -->
    <section class="qp-card qp-bt-cfg">
      <div class="qp-card-head"><h2>复盘配置</h2>
        <span class="qp-hint">历史每个交易日重现流水线选股(无前视),其后真实K线按「止损优先/级别定格」结算</span>
      </div>
      <div class="qp-bt-form">
        <div class="qp-bt-field">
          <label>起始日期</label>
          <input type="date" v-model="rp.start" />
        </div>
        <div class="qp-bt-field">
          <label>结束日期</label>
          <input type="date" v-model="rp.end" />
        </div>
        <div class="qp-bt-field">
          <label>每日候选 TopN</label>
          <input type="number" v-model.number="rp.topN" min="1" max="50" />
        </div>
        <div class="qp-bt-field qp-rp-check">
          <label class="qp-rp-checklbl"><input type="checkbox" v-model="rp.compare" /> 对比旧画像(价值)</label>
        </div>
        <div class="qp-bt-actions">
          <button class="qp-btn" @click="runReplay" :disabled="rp.running">
            {{ rp.running ? `复盘中… ${Math.round((rp.progress||0)*100)}%` : '运行复盘' }}
          </button>
        </div>
      </div>
      <div v-if="rp.error" class="qp-bt-error">{{ rp.error }}</div>
    </section>

    <!-- 结果 -->
    <template v-if="rp.result">
      <!-- 画像对比总览 -->
      <section class="qp-card">
        <div class="qp-card-head"><h2>画像对比</h2>
          <span class="qp-hint">{{ rp.result.start }} ~ {{ rp.result.end }} · {{ rp.result.days.length }} 个交易日
            · 混合=已了结按锁定价+持有按末日收盘 · 点行看明细</span>
        </div>
        <table class="qp-table qp-rp-sum">
          <thead><tr>
            <th>画像</th><th>单数</th><th>止盈</th><th>止损</th><th>持有中</th><th>触发胜率</th>
            <th>已了结均收</th><th>混合均收</th><th>硬扛末</th><th>平均冲高</th>
          </tr></thead>
          <tbody>
            <tr v-for="(p, name) in rp.result.profiles" :key="name"
                :class="{ on: rp.profile === name }" class="qp-rp-row" @click="rp.profile = name; rp.day = '全部'">
              <td><b>{{ name }}</b></td>
              <td>{{ p.summary.n_forward }}</td>
              <td class="up">{{ p.summary.n_target }}</td>
              <td class="down">{{ p.summary.n_stop }}</td>
              <td>{{ p.summary.n_open }}</td>
              <td>{{ p.summary.win_rate == null ? '-' : p.summary.win_rate + '%' }}</td>
              <td :class="pnlClass(p.summary.avg_realized)">{{ fmtPct(p.summary.avg_realized) }}</td>
              <td :class="pnlClass(p.summary.avg_mix)">{{ fmtPct(p.summary.avg_mix) }}</td>
              <td :class="pnlClass(p.summary.avg_hold)">{{ fmtPct(p.summary.avg_hold) }}</td>
              <td>{{ fmtPct(p.summary.avg_mfe) }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 分日 cohort -->
      <section class="qp-card">
        <div class="qp-card-head"><h2>分日持仓收益(等权)</h2>
          <span class="qp-hint">基准=沪深300当日涨跌 · 单数为该日注册且有前向数据的单</span>
        </div>
        <table class="qp-table">
          <thead><tr>
            <th>日期</th><th>基准</th>
            <th v-for="(_, name) in rp.result.profiles" :key="name">{{ name }}</th>
          </tr></thead>
          <tbody>
            <tr v-for="d in rpDays" :key="d.date">
              <td>{{ d.date.slice(5) }}</td>
              <td :class="pnlClass(d.bench)">{{ fmtPct(d.bench) }}</td>
              <td v-for="(_, name) in rp.result.profiles" :key="name" :class="pnlClass(d.mix[name])">
                {{ d.mix[name] == null ? '-' : `${fmtPct(d.mix[name])} (${d.n[name]})` }}
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 选股明细 -->
      <section class="qp-card">
        <div class="qp-card-head"><h2>选股明细 · {{ rp.profile }}</h2>
          <div class="qp-rp-days">
            <button v-for="d in rpDayOptions" :key="d"
              class="qp-btn qp-btn-ghost qp-btn-xs" :class="{ 'qp-rp-dayon': rp.day === d }"
              @click="rp.day = d">{{ d === '全部' ? '全部' : d.slice(5) }}</button>
          </div>
        </div>
        <div v-if="rpPicks.length" class="qp-rp-pickswrap">
        <table class="qp-table">
          <thead><tr>
            <th>日期</th><th>代码/名称</th><th>买</th><th>止损</th><th>目标</th><th>结果</th>
            <th>收益</th><th>触发日</th><th>冲高</th><th>票数</th>
          </tr></thead>
          <tbody>
            <tr v-for="p in rpPicks" :key="p.day + p.code">
              <td>{{ p.day.slice(5) }}</td>
              <td><router-link :to="`/stock/${p.code}`" class="qp-code">{{ p.code }}</router-link> <span class="qp-name">{{ p.name }}</span></td>
              <td>{{ fmt(p.buy) }}</td>
              <td>{{ fmt(p.stop) }}</td>
              <td>{{ fmt(p.target) }}</td>
              <td><span class="qp-rp-outcome" :class="p.outcome">{{ outcomeLabel(p.outcome) }}</span></td>
              <td :class="pnlClass(pickRet(p))">{{ fmtPct(pickRet(p)) }}</td>
              <td>{{ p.trigger ? p.trigger.slice(5) : '-' }}</td>
              <td>{{ fmtPct(p.mfe) }}</td>
              <td class="qp-rp-src" :title="(p.sources || []).join('+')">{{ p.votes }}·{{ (p.sources || []).map(srcLabel).join('+') }}</td>
            </tr>
          </tbody>
        </table>
        </div>
        <div v-else class="qp-empty">该条件下无明细</div>
      </section>
    </template>
    </template><!-- /策略复盘 -->
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import axios from 'axios'
import { useDialog } from '../composables/useDialog'
import { cnDate, backtestLink } from '../utils/research'
const { confirm, alert } = useDialog()
const selectedDate = ref(cnDate())

const tab = ref('pipeline')
const loading = ref(false)
const running = ref(false)
const status = ref({})
const candidates = ref([])
const candidatesError = ref(false)
const report = ref({})
const history = ref([])
const winrate = ref(null)
let pollTimer = null

// ── 虚拟盘 ──
const paper = ref({ status: 'none', positions: [], trades: [], market_open: false })
const paperLoading = ref(false)
let paperTimer = null

// ── 虚拟盘历史(权益曲线 + 快照) ──
const history2 = ref({ snapshots: [], equity_curve: [], trades_count: 0 })
const curveW = 600, curveH = 120
const curvePts = computed(() => {
  const c = history2.value.equity_curve || []
  if (c.length < 2) return []
  const eqs = c.map(p => p.equity)
  const mn = Math.min(...eqs), mx = Math.max(...eqs)
  const span = mx - mn || 1
  return c.map((p, i) => ({
    x: (i / (c.length - 1)) * curveW,
    y: curveH - ((p.equity - mn) / span) * (curveH - 8) - 4,
  }))
})
const curveLinePts = computed(() => curvePts.value.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' '))
const curveAreaPts = computed(() => {
  const pts = curvePts.value
  if (!pts.length) return ''
  return `0,${curveH} ${pts.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')} ${curveW},${curveH}`
})
const curveDates = computed(() => (history2.value.equity_curve || []).map(p => p.date))
const curveLast = computed(() => {
  const c = history2.value.equity_curve || []
  return c.length ? c[c.length - 1].equity : null
})
const curveLastPct = computed(() => {
  const c = history2.value.equity_curve || []
  return c.length ? c[c.length - 1].total_pnl_pct : 0
})
const curveUp = computed(() => curveLastPct.value >= 0)

// ── 策略定义 ──
const strategy = ref({})

// ── 策略复盘 ──
const rp = ref({
  start: '', end: '', topN: 20, compare: true,
  running: false, progress: 0, result: null, error: null,
  profile: '当前画像', day: '全部',
})
let rpPollTimer = null

const OUTCOME_LABELS = { hit_target: '止盈', hit_stop: '止损', open: '持有中', no_forward: '未到期' }
const outcomeLabel = (o) => OUTCOME_LABELS[o] || o
const pickRet = (p) => (p.outcome === 'hit_target' || p.outcome === 'hit_stop') ? p.ret : p.ret_hold

// 分日行:基准当日涨跌 + 各画像混合收益
const rpDays = computed(() => {
  const r = rp.value.result
  if (!r) return []
  const bench = {}
  let prev = null
  ;(r.benchmark?.dates || []).forEach((d, i) => {
    const cum = r.benchmark.cum_pct[i]
    bench[d] = prev == null ? 0 : Math.round((cum - prev) * 100) / 100
    prev = cum
  })
  const mix = {}, n = {}, days = new Set()
  for (const [name, p] of Object.entries(r.profiles || {})) {
    for (const row of (p.daily || [])) {
      days.add(row.day)
      ;(mix[row.day] = mix[row.day] || {})[name] = row.avg_mix
      ;(n[row.day] = n[row.day] || {})[name] = row.n
    }
  }
  return [...days].sort().map(d => ({ date: d, bench: bench[d] ?? null, mix: mix[d] || {}, n: n[d] || {} }))
})

const rpDayOptions = computed(() => ['全部', ...((rp.value.result?.days) || [])])

const rpPicks = computed(() => {
  const r = rp.value.result
  const p = r?.profiles?.[rp.value.profile]
  if (!p) return []
  let picks = p.picks || []
  if (rp.value.day !== '全部') picks = picks.filter(x => x.day === rp.value.day)
  return picks
})


async function runReplay() {
  if (!rp.value.start || !rp.value.end) { rp.value.error = '请选择起止日期'; return }
  rp.value.running = true; rp.value.progress = 0; rp.value.error = null; rp.value.result = null
  try {
    const { data } = await axios.post('/api/quant/replay', {
      start: rp.value.start, end: rp.value.end,
      top_n: rp.value.topN, compare: rp.value.compare,
    })
    pollReplay(data.job_id)
  } catch (e) {
    rp.value.error = '提交失败: ' + (e.response?.data?.detail || e.message)
    rp.value.running = false
  }
}
function pollReplay(jobId) {
  if (rpPollTimer) clearInterval(rpPollTimer)
  rpPollTimer = setInterval(async () => {
    try {
      const { data } = await axios.get(`/api/quant/replay/${jobId}`)
      rp.value.progress = data.progress || 0
      if (data.status === 'done') {
        rp.value.result = data.result
        rp.value.running = false
        clearInterval(rpPollTimer); rpPollTimer = null
      } else if (data.status === 'error') {
        rp.value.error = data.error || '复盘出错'
        rp.value.running = false
        clearInterval(rpPollTimer); rpPollTimer = null
      }
    } catch (e) {
      rp.value.error = '轮询失败: ' + e.message
      rp.value.running = false
      clearInterval(rpPollTimer); rpPollTimer = null
    }
  }, 1000)
}
const SRC_LABELS = {
  screener: '选股', momentum: '动能', trend: '趋势', capital: '资金',
  market_sig: '市场', fundamental: '基本面',
}
const srcLabel = (s) => SRC_LABELS[s] || s
const stageLabel = computed(() => {
  const st = status.value.stage
  if (!st || st === 'pending') return '⏳ 待运行'
  if (st === 'done') return '✓ 已完成'
  if (st === 'error') return '✗ 出错'
  return '⟳ ' + st
})
const stageLabel2 = (k) => ({ signals: '采集', fusion: '融合', register: '落库', report: '日报' }[k] || k)
const stageLabel3 = (st) => ({ done: '完成', error: '出错', signals: '采集中', fusion: '融合中', register: '落库', report: '日报' }[st] || st || '-')
const statusClass = computed(() => ({
  done: status.value.stage === 'done',
  error: status.value.stage === 'error',
  running: status.value.stage && !['done', 'error', 'pending'].includes(status.value.stage),
  pending: !status.value.stage || status.value.stage === 'pending',
}))
const fmt = (v) => v == null ? '-' : Number(v).toFixed(2)
const fmtPct = (v) => v == null ? '-' : (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%'
const wrClass = (h) => h.win_rate == null ? '' : (h.win_rate >= 55 ? 'good' : h.win_rate >= 40 ? 'ok' : 'bad')

async function loadStatus() {
  const date = selectedDate.value
  try {
    const { data } = await axios.get('/api/quant/status', { params: { date } })
    if (date !== selectedDate.value) return
    status.value = data
    // 运行中则轮询
    const running = data.stage && !['done', 'error', 'pending'].includes(data.stage)
    if (running) startPolling()
    else stopPolling()
  } catch { if (date === selectedDate.value) status.value = { error: '状态加载失败，请刷新重试' } }
}
async function loadCandidates() {
  const date = selectedDate.value
  try {
    const { data } = await axios.get('/api/quant/candidates', { params: { date } })
    if (date !== selectedDate.value) return
    candidatesError.value = false
    candidates.value = data.candidates || []
  } catch {
    if (date !== selectedDate.value) return
    candidatesError.value = true
    candidates.value = []
  }
}
async function loadReport() {
  const date = selectedDate.value
  try {
    const { data } = await axios.get('/api/quant/report', { params: { date } })
    if (date !== selectedDate.value) return
    report.value = data
  } catch { if (date === selectedDate.value) report.value = { pending: true } }
}
async function loadHistory() {
  try {
    const { data } = await axios.get('/api/quant/history', { params: { days: 30 } })
    history.value = data.days || []
    winrate.value = data.winrate
  } catch { history.value = []; winrate.value = null }
}
async function loadAll() {
  const date = selectedDate.value
  candidatesError.value = false
  candidates.value = []
  status.value = {}
  report.value = {}
  loading.value = true
  await Promise.all([loadStatus(), loadCandidates(), loadReport(), loadHistory(), loadStrategy()])
  if (date === selectedDate.value) loading.value = false
}
async function loadStrategy() {
  try {
    const { data } = await axios.get('/api/quant/strategy')
    strategy.value = data || {}
  } catch { strategy.value = {} }
}
async function triggerRun() {
  running.value = true
  try {
    await axios.post('/api/quant/run', null, { params: { date: selectedDate.value, force: true } })
    startPolling()
  } catch (e) {
    await alert('触发失败: ' + (e.response?.data?.detail || e.message))
  } finally { running.value = false }
}
function startPolling() {
  if (pollTimer) return
  pollTimer = setInterval(async () => {
    await loadStatus()
    if (status.value.stage === 'done' || status.value.stage === 'error') {
      stopPolling()
      await Promise.all([loadCandidates(), loadReport(), loadHistory()])
    }
  }, 2000)
}
function stopPolling() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

// ── 虚拟盘逻辑 ──
const REASON_LABELS = {
  breakout: '突破买入', stop_loss: '止损', take_profit: '止盈',
  signal: '信号', manual: '手动',
}
const reasonLabel = (r) => REASON_LABELS[r] || r
const paperStatus = computed(() => ({
  running: '运行中', stopped: '已暂停', none: '未初始化',
}[paper.value.status] || paper.value.status))
const fmtMoney = (v) => v == null ? '-' : '¥' + Number(v).toLocaleString('zh-CN', { maximumFractionDigits: 0 })
const fmtSigned = (v) => v == null ? '-' : (v >= 0 ? '+' : '') + Number(v).toFixed(0)
const pnlClass = (v) => v == null ? '' : (v > 0 ? 'up' : v < 0 ? 'down' : '')

async function loadPaper() {
  paperLoading.value = true
  try {
    const [sumR, trR, mktR] = await Promise.all([
      axios.get('/api/quant/paper/summary').catch(() => null),
      axios.get('/api/quant/paper/trades', { params: { limit: 2000 } }).catch(() => null),
      axios.get('/api/quant/paper/market').catch(() => null),
    ])
    const s = sumR?.data || { status: 'none' }
    paper.value = {
      ...s,
      trades: (trR?.data?.trades || []).reverse(),
      market_open: mktR?.data?.market_open ?? false,
    }
    // 运行中则轮询(盘中 5s,盘外 15s)
    if (s.status === 'running') startPaperPolling()
    else stopPaperPolling()
  } catch { /* ignore */ }
  finally { paperLoading.value = false }
}
async function loadHistory2() {
  try {
    const { data } = await axios.get('/api/quant/paper/history', { params: { limit: 365 } })
    history2.value = data || { snapshots: [], equity_curve: [], trades_count: 0 }
  } catch { /* ignore */ }
}
function startPaperPolling() {
  if (paperTimer) return
  paperTimer = setInterval(async () => {
    try {
      const [sumR, mktR] = await Promise.all([
        axios.get('/api/quant/paper/summary'),
        axios.get('/api/quant/paper/market'),
      ])
      const s = sumR.data || {}
      paper.value = { ...paper.value, ...s, market_open: mktR.data?.market_open ?? false }
      if (s.status !== 'running') stopPaperPolling()
    } catch { /* ignore */ }
  }, paper.value.market_open ? 5000 : 15000)
}
function stopPaperPolling() {
  if (paperTimer) { clearInterval(paperTimer); paperTimer = null }
}
async function switchTab(t) {
  tab.value = t
  if (t === 'paper') await Promise.all([loadPaper(), loadHistory2()])
  if (t === 'replay' && !rp.value.start) {
    // 默认近两周(约10个交易日)
    const n = new Date()
    rp.value.end = cnDate(n)
    rp.value.start = cnDate(new Date(n.getTime() - 13 * 86400000))
  }
}
async function paperStart() {
  try { await axios.post('/api/quant/paper/start'); await loadPaper() }
  catch (e) { await alert('启动失败: ' + (e.response?.data?.detail || e.message)) }
}
async function paperStop() {
  try { await axios.post('/api/quant/paper/stop'); stopPaperPolling(); await loadPaper() }
  catch (e) { await alert('暂停失败: ' + (e.response?.data?.detail || e.message)) }
}
async function paperReset() {
  if (!await confirm('确定重置虚拟盘?清空所有持仓和流水,现金回本金。')) return
  try { await axios.post('/api/quant/paper/reset'); await loadPaper() }
  catch (e) { await alert('重置失败: ' + (e.response?.data?.detail || e.message)) }
}
async function paperStep() {
  paper.value.stepLoading = true
  try {
    const { data } = await axios.post('/api/quant/paper/step')
    if (data.n_actions) await loadPaper()
    else await alert('本轮无动作 (' + (data.reason || 'n_actions=0') + ')')
  } catch (e) { await alert('决策失败: ' + (e.response?.data?.detail || e.message)) }
  finally { paper.value.stepLoading = false }
}

onMounted(loadAll)
onUnmounted(() => { stopPolling(); stopPaperPolling(); if (rpPollTimer) clearInterval(rpPollTimer) })
</script>

<style scoped>
.qp-root { padding: 16px 20px 40px; max-width: 1400px; margin: 0 auto; color: var(--text-1); }
.qp-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; flex-wrap: wrap; gap: 8px; }
.qp-title { font-size: 20px; font-weight: 700; margin: 0; }
.qp-subtitle { font-size: 12px; color: var(--text-2); margin-left: 8px; }
.qp-header-right { display: flex; flex-wrap:wrap; gap: 8px; align-items: center; }
.qp-date { padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--bg-card); color: var(--text-1); }
.qp-btn { padding: 7px 14px; border: none; border-radius: 6px; background: var(--accent, #3b82f6); color: #fff; cursor: pointer; font-size: 13px; }
.qp-btn:disabled { opacity: .5; cursor: default; }
.qp-btn-ghost { background: transparent; color: var(--text-1); border: 1px solid var(--border); }
.qp-btn.loading { opacity: .6; }

.qp-status-card { background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 16px; margin-bottom: 14px; }
.qp-status-card.done { border-left: 3px solid #22c55e; }
.qp-status-card.error { border-left: 3px solid #ef4444; }
.qp-status-card.running { border-left: 3px solid #3b82f6; }
.qp-status-card.pending { border-left: 3px solid var(--text-3, #999); }
.qp-status-main { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; }
.qp-stage-badge { font-weight: 600; }
.qp-done { color: #22c55e; font-size: 13px; }
.qp-error { color: #ef4444; font-size: 13px; }
.qp-running { color: #3b82f6; font-size: 13px; }
.qp-pending { color: var(--text-3); font-size: 13px; }
.qp-status-meta { display: flex; gap: 10px; margin-top: 8px; flex-wrap: wrap; font-size: 12px; color: var(--text-2); }
.qp-src-chip { background: var(--bg-hover); padding: 2px 7px; border-radius: 4px; }
.qp-durations { display: flex; gap: 12px; margin-top: 4px; font-size: 11px; color: var(--text-3); }

.qp-grid { display: grid; grid-template-columns: 1.5fr 1fr; gap: 14px; margin-bottom: 14px; }
@media (max-width: 900px) { .qp-grid { grid-template-columns: 1fr; } }
.qp-card { min-width:0; overflow-x:auto; background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
.qp-card-head { display: flex; flex-wrap:wrap; gap:8px; justify-content: space-between; align-items: baseline; margin-bottom: 10px; }
.qp-card-head h2 { font-size: 15px; margin: 0; }
.qp-hint { font-size: 11px; color: var(--text-3); }
.qp-empty { color: var(--text-3); padding: 24px; text-align: center; font-size: 13px; }

.qp-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.qp-table th { text-align: left; color: var(--text-3); font-weight: 500; padding: 6px 6px; border-bottom: 1px solid var(--border); }
.qp-table td { padding: 6px 6px; border-bottom: 1px solid var(--border); vertical-align: middle; }
.qp-code { color: var(--accent, #3b82f6); text-decoration: none; font-weight: 600; }
.qp-name { color: var(--text-2); margin-left: 4px; }
.qp-score-bar { display: inline-block; width: 50px; height: 5px; background: var(--bg-hover); border-radius: 3px; vertical-align: middle; margin-right: 5px; }
.qp-score-fill { height: 100%; background: linear-gradient(90deg, #f59e0b, #22c55e); border-radius: 3px; }
.qp-score-num { font-variant-numeric: tabular-nums; }
.qp-votes { display: inline-block; min-width: 18px; text-align: center; background: var(--bg-hover); border-radius: 4px; padding: 1px 5px; font-size: 11px; }
.qp-votes.high { background: #fef3c7; color: #92400e; font-weight: 600; }
.qp-src-tag { display: inline-block; font-size: 10px; padding: 1px 5px; border-radius: 3px; margin-right: 2px; background: var(--bg-hover); color: var(--text-2); }
.src-screener { background: #dbeafe; color: #1e40af; }
.src-momentum { background: #fef3c7; color: #92400e; }
.src-trend { background: #dcfce7; color: #166534; }
.src-capital { background: #fce7f3; color: #9f1239; }
.src-market_sig { background: #e0e7ff; color: #3730a3; }
.src-fundamental { background: var(--bg-hover); color: var(--text-2); }
.qp-levels { white-space: nowrap; }
.qp-lv { font-size: 11px; margin-right: 3px; }
.qp-lv.buy { color: var(--accent, #3b82f6); }
.qp-lv.stop { color: #ef4444; }
.qp-lv.target { color: #22c55e; }
.up { color: #ef4444; }
.down { color: #22c55e; }
.qp-ind { color: var(--text-2); font-size: 11px; }

.qp-ai-summary { background: linear-gradient(135deg, #eff6ff, #f0fdf4); border-left: 3px solid #3b82f6; padding: 10px 12px; border-radius: 6px; font-size: 13px; line-height: 1.6; margin-bottom: 12px; }
.qp-sub { margin-bottom: 14px; }
.qp-sub h3 { font-size: 12px; color: var(--text-3); margin: 0 0 6px; font-weight: 500; text-transform: uppercase; letter-spacing: .5px; }
.qp-idx-row { display: flex; flex-wrap: wrap; gap: 8px; }
.qp-idx { display: flex; flex-direction: column; font-size: 12px; background: var(--bg-hover); padding: 4px 8px; border-radius: 5px; }
.qp-idx-name { color: var(--text-2); font-size: 11px; }
.qp-heat-row { display: flex; justify-content: space-between; font-size: 12px; padding: 3px 0; border-bottom: 1px dashed var(--border); }
.qp-heat-name { color: var(--text-2); }
.qp-heat-count { color: var(--text-3); }
.qp-heat-score { color: var(--text-3); font-size: 11px; }
.qp-risk { font-size: 12px; padding: 3px 0; display: flex; gap: 8px; align-items: center; }
.qp-risk span { color: #b45309; }

.qp-history { }
.qp-hist-grid { display: grid; grid-template-columns: 1fr 2fr; gap: 16px; }
@media (max-width: 700px) { .qp-hist-grid { grid-template-columns: 1fr; } }
.qp-winrate { display: flex; flex-direction: column; gap: 8px; }
.qp-wr-item { display: flex; justify-content: space-between; align-items: center; background: var(--bg-hover); padding: 8px 10px; border-radius: 6px; font-size: 12px; }
.qp-wr-label { color: var(--text-2); }
.qp-wr-rate { font-size: 18px; font-weight: 700; }
.qp-wr-rate.good { color: #22c55e; }
.qp-wr-rate.ok { color: #f59e0b; }
.qp-wr-rate.bad { color: #ef4444; }
.qp-wr-meta { color: var(--text-3); font-size: 11px; }
.qp-hist-th, .qp-hist-row { display: grid; grid-template-columns: 80px 70px 50px 50px 1fr; gap: 6px; font-size: 12px; padding: 4px 6px; align-items: center; }
.qp-hist-th { color: var(--text-3); border-bottom: 1px solid var(--border); }
.qp-hist-row { border-bottom: 1px solid var(--border); }
.qp-hist-row.err { color: #ef4444; }
.qp-hist-date { font-variant-numeric: tabular-nums; }
.qp-hist-srcs { display: flex; flex-wrap: wrap; gap: 3px; }
.qp-src-mini { font-size: 10px; background: var(--bg-hover); padding: 1px 4px; border-radius: 3px; color: var(--text-3); }
.stg-done { color: #22c55e; }
.stg-error { color: #ef4444; }

/* ── 标签切换 ── */
.qp-tabs { display: flex; gap: 4px; margin-bottom: 14px; border-bottom: 1px solid var(--border); }
.qp-tab { padding: 8px 16px; border: none; background: transparent; color: var(--text-2); cursor: pointer; font-size: 14px; border-bottom: 2px solid transparent; margin-bottom: -1px; position: relative; }
.qp-tab.on { color: var(--accent, #3b82f6); border-bottom-color: var(--accent, #3b82f6); font-weight: 600; }
.qp-tab-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--text-3); margin-left: 5px; vertical-align: middle; }
.qp-tab-dot.on { background: #22c55e; animation: qp-pulse 1.8s infinite; }
@keyframes qp-pulse { 0%,100% { opacity: 1; } 50% { opacity: .4; } }

/* ── 虚拟盘 ── */
.qp-paper-overview { margin-bottom: 14px; }
.qp-paper-stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 10px; margin-bottom: 12px; }
.qp-stat { display: flex; flex-direction: column; gap: 2px; background: var(--bg-hover); padding: 8px 10px; border-radius: 6px; }
.qp-stat-label { font-size: 11px; color: var(--text-3); }
.qp-stat-val { font-size: 15px; font-weight: 600; font-variant-numeric: tabular-nums; }
.qp-stat-pct .qp-stat-val { font-size: 17px; }
.ps-running { color: #22c55e; }
.ps-stopped { color: var(--text-3); }
.ps-none { color: var(--text-3); font-weight: 400; }
.qp-paper-controls { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.qp-market-tag { font-size: 12px; padding: 4px 10px; border-radius: 4px; background: var(--bg-hover); color: var(--text-3); margin-right: auto; }
.qp-market-tag.open { background: #dcfce7; color: #166534; }
.qp-btn-warn { background: #f59e0b; }
.qp-btn-danger { background: #ef4444; }
.qp-paper-meta { margin-top: 8px; font-size: 11px; color: var(--text-3); }
.qp-paper-grid { grid-template-columns: 1.5fr 1fr; }
.qp-pos .qp-table td, .qp-pos .qp-table th { font-size: 12px; }
.qp-trade-list { max-height: 460px; overflow-y: auto; display: flex; flex-direction: column; gap: 4px; }
.qp-trade { display: grid; grid-template-columns: 28px 60px 1fr auto auto auto 50px; gap: 6px; align-items: center; font-size: 12px; padding: 5px 8px; border-radius: 5px; background: var(--bg-hover); }
.qp-trade.side-buy { border-left: 3px solid #ef4444; }
.qp-trade.side-sell { border-left: 3px solid #22c55e; }
.qp-trade-side { font-weight: 700; text-align: center; font-size: 11px; }
.side-buy .qp-trade-side { color: #ef4444; }
.side-sell .qp-trade-side { color: #22c55e; }
.qp-trade-name { color: var(--text-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.qp-trade-vol { color: var(--text-2); font-variant-numeric: tabular-nums; }
.qp-trade-reason { font-size: 10px; padding: 1px 5px; border-radius: 3px; background: var(--bg-card); color: var(--text-3); }
.qp-trade-pnl { font-weight: 600; font-variant-numeric: tabular-nums; text-align: right; }
.qp-trade-ts { color: var(--text-3); font-size: 10px; text-align: right; }

/* ── 权益曲线 + 历史快照 ── */
.qp-equity { margin-bottom: 14px; }
.qp-curve-wrap { display: flex; gap: 16px; align-items: center; flex-wrap: wrap; margin-bottom: 12px; }
.qp-curve { width: 100%; min-width: 280px; max-width: 600px; height: 120px; flex: 1 1 380px; }
.qp-curve-meta { display: flex; flex-direction: column; gap: 4px; min-width: 140px; }
.qp-curve-val { font-size: 20px; font-weight: 700; font-variant-numeric: tabular-nums; }
.qp-curve-range { font-size: 11px; color: var(--text-3); }
.qp-snap-list { max-height: 240px; overflow-y: auto; border-top: 1px solid var(--border); }
.qp-snap-th, .qp-snap-row { display: grid; grid-template-columns: 90px 1fr 1fr 60px 1fr; gap: 6px; font-size: 12px; padding: 4px 6px; align-items: center; }
.qp-snap-th { color: var(--text-3); border-bottom: 1px solid var(--border); position: sticky; top: 0; background: var(--bg-card); }
.qp-snap-row { border-bottom: 1px solid var(--border); font-variant-numeric: tabular-nums; }
.qp-snap-date { color: var(--text-2); }
.qp-t1 { display: inline-block; font-size: 9px; padding: 0 4px; border-radius: 3px; background: #fef3c7; color: #92400e; margin-left: 3px; }
td.frozen { color: var(--text-3); }

/* ── 策略说明 ── */
.qp-strategy { margin-bottom: 14px; }
.qp-strat-grid { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 16px; }
@media (max-width: 800px) { .qp-strat-grid { grid-template-columns: 1fr; } }
.qp-strat-col h3 { font-size: 11px; color: var(--text-3); margin: 0 0 8px; font-weight: 500; text-transform: uppercase; letter-spacing: .5px; }
.qp-strat-src { display: flex; align-items: center; gap: 8px; font-size: 12px; padding: 3px 0; }
.qp-strat-name { color: var(--text-2); min-width: 90px; }
.qp-strat-src .qp-score-bar { flex: 1; width: auto; }
.qp-strat-w { font-variant-numeric: tabular-nums; min-width: 34px; text-align: right; }
.qp-strat-rule { font-size: 12px; padding: 3px 0; line-height: 1.5; }
.qp-strat-rule b { color: var(--accent, #3b82f6); margin-right: 4px; }
.qp-strat-note { font-size: 11px; color: var(--text-3); margin-top: 6px; line-height: 1.5; }

/* ── 历史回测 ── */
.qp-bt-cfg { margin-bottom: 14px; }
.qp-bt-form { display: grid; grid-template-columns: 1fr 1fr 1fr 1fr 1fr auto; gap: 10px; align-items: end; }
@media (max-width: 900px) { .qp-bt-form { grid-template-columns: 1fr 1fr; } }
.qp-bt-field { display: flex; flex-direction: column; gap: 4px; }
.qp-bt-field-wide { grid-column: span 2; }
@media (max-width: 900px) { .qp-bt-field-wide { grid-column: span 2; } }
.qp-bt-field label { font-size: 11px; color: var(--text-3); }
.qp-bt-field input, .qp-bt-field textarea { padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--bg-card); color: var(--text-1); font-size: 13px; }
.qp-bt-field textarea { resize: vertical; font-family: inherit; }
.qp-bt-actions { display: flex; gap: 8px; flex-direction: column; }
.qp-bt-fills { display: flex; gap: 6px; }
.qp-bt-fills .qp-btn { flex: 1; padding: 6px 8px; font-size: 12px; }
.qp-bt-error { color: #ef4444; font-size: 12px; margin-top: 8px; }
/* ── 标的 chips + AI面板 ── */
.qp-btn-xs { padding: 5px 8px; font-size: 12px; }
.qp-bt-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; max-height: 168px; overflow-y: auto; }
.qp-bt-chip { display: inline-flex; align-items: center; gap: 4px; padding: 3px 4px 3px 8px; border: 1px solid var(--border); border-radius: 14px; background: var(--bg-hover); font-size: 12px; }
.qp-bt-chip-code { color: var(--accent, #3b82f6); text-decoration: none; font-weight: 600; }
.qp-bt-chip-code:hover { text-decoration: underline; }
.qp-bt-chip-name { color: var(--text-3); font-weight: 400; }
.qp-bt-chip-x { border: none; background: transparent; color: var(--text-3); cursor: pointer; font-size: 14px; line-height: 1; padding: 0 4px; border-radius: 50%; }
.qp-bt-chip-x:hover { color: #ef4444; }
.qp-bt-addrow { display: flex; gap: 6px; margin-top: 8px; align-items: center; }
.qp-bt-addinput { flex: 0 0 160px; padding: 5px 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--bg-card); color: var(--text-1); font-size: 13px; }
.qp-bt-aipanel { margin-top: 10px; padding: 10px 12px; border: 1px solid var(--border); border-radius: 8px; background: var(--bg-hover); display: flex; flex-direction: column; gap: 8px; }
.qp-bt-aipanel-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.qp-bt-aipanel-row input[type="date"] { padding: 5px 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--bg-card); color: var(--text-1); font-size: 13px; }
.qp-bt-aipanel-title { font-size: 12px; color: var(--text-2); font-weight: 600; min-width: 84px; }
.qp-bt-inline { font-size: 12px; color: var(--text-3); }
.qp-bt-topn-input { width: 70px; padding: 5px 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--bg-card); color: var(--text-1); font-size: 13px; }
@media (max-width: 900px) { .qp-bt-addinput { flex: 1 1 auto; } }
.qp-bt-stat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; }
.qp-bt-curve { margin-bottom: 14px; }
.qp-bt-curve .qp-curve { max-width: 100%; height: 140px; }
.qp-bt-trades .qp-trade { grid-template-columns: 28px 70px 1fr auto auto 90px; }

/* ── 交易明细回合 ── */
.qp-bt-trades .qp-rounds { max-height: 640px; overflow-y: auto; }
.qp-round-th, .qp-round { display: grid; grid-template-columns: 1.4fr 1.5fr 1.5fr 60px 1fr 1fr; gap: 8px; font-size: 12px; padding: 7px 10px; align-items: center; }
.qp-round-th { color: var(--text-3); border-bottom: 1px solid var(--border); position: sticky; top: 0; background: var(--bg-card); z-index: 1; font-size: 11px; }
.qp-round { border-bottom: 1px solid var(--border); cursor: pointer; border-left: 3px solid transparent; transition: background .12s; }
.qp-round:hover { background: var(--bg-hover); }
.qp-round.open { background: var(--bg-hover); border-left-color: #3b82f6; }
.qp-round.win { border-left-color: #22c55e; }
.qp-round.loss { border-left-color: #ef4444; }
.qp-round.openpos { border-left-color: #f59e0b; }
.qp-round-code { display: flex; flex-direction: column; gap: 1px; }
.qp-round-buy, .qp-round-sell { font-variant-numeric: tabular-nums; color: var(--text-2); }
.qp-round-pnl { font-weight: 600; font-variant-numeric: tabular-nums; text-align: right; }
.qp-round-pct { font-variant-numeric: tabular-nums; text-align: right; }
.qp-round-hold { color: var(--text-3); text-align: center; }
.qp-open { color: #f59e0b; font-size: 11px; }
.qp-muted { color: var(--text-3); }
.qp-round-expand { padding: 10px 10px 12px; border-bottom: 1px solid var(--border); background: var(--bg-hover); }
.qp-round-meta { display: flex; gap: 16px; flex-wrap: wrap; font-size: 12px; margin-bottom: 8px; color: var(--text-2); }
.qp-round-meta b.buy { color: var(--danger); }
.qp-round-meta b.sell { color: var(--success); }
.qp-round-chart { height: 380px; }


/* ── 策略复盘 ── */
.qp-rp-check { display: flex; align-items: flex-end; }
.qp-rp-checklbl { display: flex; align-items: center; gap: 6px; cursor: pointer; color: var(--text-2); font-size: 13px; padding-bottom: 8px; white-space: nowrap; }
.qp-rp-row { cursor: pointer; }
.qp-rp-row.on td { background: rgba(59, 130, 246, 0.07); }
.qp-rp-days { display: flex; gap: 6px; flex-wrap: wrap; }
.qp-rp-dayon { border-color: #3b82f6; color: #3b82f6; }
.qp-rp-outcome { padding: 1px 8px; border-radius: 10px; font-size: 11px; white-space: nowrap; }
.qp-rp-outcome.hit_target { background: rgba(34, 197, 94, 0.15); color: var(--success); }
.qp-rp-outcome.hit_stop { background: rgba(239, 68, 68, 0.15); color: var(--danger); }
.qp-rp-outcome.open { background: rgba(148, 163, 184, 0.15); color: #94a3b8; }
.qp-rp-outcome.no_forward { background: rgba(148, 163, 184, 0.1); color: var(--text-3); }
.qp-rp-pickswrap { max-height: 480px; overflow-y: auto; }
.qp-rp-src { color: var(--text-3); font-size: 11.5px; max-width: 150px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

</style>
