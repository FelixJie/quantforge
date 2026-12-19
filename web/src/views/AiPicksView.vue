<template>
  <div class="ai-picks-wrap">

    <!-- ── Header ─────────────────────────────────────────────── -->
    <div class="picks-header">
      <div class="header-left">
        <div class="ai-badge">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
          AI 每日精选
        </div>
        <div class="strategy-tabs">
          <button
            v-for="s in STRATEGIES" :key="s.key"
            :class="['strat-tab', { active: strategy === s.key }]"
            :disabled="loading"
            :title="s.desc"
            @click="switchStrategy(s.key)"
          >{{ s.label }}</button>
        </div>
      </div>
      <div class="header-right">
        <div class="view-toggle" role="group" aria-label="切换展示形式">
          <button :class="{ active: viewMode === 'card' }" title="卡片视图（豆腐块）" @click="setViewMode('card')">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>
          </button>
          <button :class="{ active: viewMode === 'list' }" title="列表视图（紧凑单行）" @click="setViewMode('list')">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>
          </button>
        </div>
        <button class="btn-history" :class="{ active: showBacktest }" title="限定周期用当前策略历史重跑，看收益率曲线" @click="showBacktest = !showBacktest">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3v18h18"/><path d="M7 14l4-4 3 3 5-6"/></svg>
          策略回测
        </button>
        <button v-if="!isAddSig" class="btn-history" :class="{ active: showHistory }" @click="showHistory = !showHistory">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
          历史记录
        </button>
      </div>
    </div>

    <!-- 策略回测面板：历史截面重构 + 组合模拟（后台任务，权益曲线随计算动态生长） -->
    <StrategyBacktestPanel v-if="showBacktest" :strategy="strategy" @close="showBacktest = false" />

    <!-- History panel -->
    <div v-if="showHistory && !isAddSig" class="history-panel">
      <div class="history-title">历史推荐记录</div>
      <div v-if="!history.length" class="history-empty">暂无历史记录</div>
      <div v-else class="history-list">
        <div
          v-for="h in history" :key="h.key || h.date"
          class="history-item"
          :class="{ active: (h.key || h.date) === activeKey }"
          @click="loadDate(h.key || h.date)"
        >
          <span class="h-date">{{ formatDate(h.date) }}</span>
          <span v-if="h.slot_label" class="h-slot">{{ h.slot_label }}</span>
          <span v-if="h.strategy_label" class="h-strat">{{ h.strategy_label }}</span>
          <span class="h-count">{{ h.pick_count }} 只</span>
          <span v-if="h.no_buy_point" class="h-noteg">无买点</span>
          <span class="h-summary">{{ h.market_summary?.slice(0, 28) }}...</span>
        </div>
      </div>
    </div>

    <!-- Loading / Error -->
    <div v-if="loading" class="state-card">
      <div class="loading-ring"></div>
      <div class="state-text">AI 正在深度分析候选股票，请稍候...</div>
      <div class="state-sub">首次生成约需 30-60 秒</div>
    </div>
    <div v-else-if="error" class="state-card error">
      <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="#dc2626" stroke-width="1.5"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
      <div class="state-text">{{ error }}</div>
      <button class="btn-refresh" @click="load()">重试</button>
    </div>

    <template v-if="!loading && !error && data">
      <div class="header-meta">
        <span class="meta-date">{{ formatDate(data.date) }}</span>
        <span v-if="data.slot_label" class="meta-slot">{{ data.slot_label }}</span>
        <span class="meta-sep">·</span>
        <span class="meta-time">生成于 {{ formatTime(data.generated_at) }}</span>
        <span class="meta-sep">·</span>
        <span class="meta-count">
          从 {{ data.candidate_count }} 只候选中筛出
          {{ data.picks?.length || 0 }} 只{{ data.no_buy_point ? '观察标的' : '买点' }}
        </span>
        <span v-if="isUltra" class="meta-cap">创业板/科创板 · 量能突破 · 盘前竞价滚动更新</span>
        <span v-else-if="isProbe" class="meta-cap">近一个月 · 放量长上影+突破前期高点 · 非ST/非北交所/股价&lt;80</span>
        <span v-else-if="isDip" class="meta-cap">近10日 · 回撤≥20%+缩量止跌 · 非ST/非北交所/股价≥3元/市值≥20亿</span>
        <span v-else-if="isAmbush" class="meta-cap">近3个月 · 大阳基因(单日涨幅≥8%)+横盘蓄势/涨幅回吐 · 距一年低点≤50%/距半年高点回撤≤50% · 含老登股 · 非ST/非北交所/股价≥3元/市值≥20亿</span>
        <span v-else-if="isAddSig" class="meta-cap">全市场 A 股(剔 ST/退市) · DX 动量三条件 · 后台每 2 分钟更新 · 「近7日触发」为观察标的</span>
        <span v-else class="meta-cap">已剔除保险/银行/证券板块 · 买点全展示不设上限</span>
      </div>

      <!-- 试盘线说明横幅 -->
      <div v-if="isProbe" class="probe-banner">
        <span class="probe-dot"></span>
        <div>
          <strong>试盘点 · 主力战前侦察</strong>
          「试盘」= 大资金拉升前用小资金突放天量、拉出长上影、低位突破前期高点，借机测试上方抛压与跟风盘。
          条件：非ST/非北交所 · 股价&lt;80 · 当日涨幅0-9.8%且未涨停 · 当日量≥昨日2.5倍 · 长上影 · 突破前期高点；
          <b>已排除大盘跳水日的假试盘、剔除试盘至今已涨过多(入场已过)的标的。</b>
          <b>每张卡片标注「入场点是否已到」——从次日起有效站上试盘线高点=线上看多，跌破=线下看空，务必带好止损！</b>
        </div>
      </div>

      <!-- 大跌抄底说明横幅 -->
      <div v-if="isDip" class="probe-banner dip-banner">
        <span class="probe-dot"></span>
        <div>
          <strong>大跌抄底 · 超跌企稳博反弹</strong>
          「大跌抄底」= 近10个交易日自阶段高点回撤≥20%的超跌股，在抛压衰竭(缩量)后出现止跌企稳信号，博超跌反弹。
          条件：非ST/非北交所 · 股价≥3元 · 市值≥20亿 · 10日回撤20%-45% · 缩量至5日均量75%以下；
          <b>已硬性剔除仍在放量下杀的「接飞刀」标的（放量阴线创新低/连续暴跌/收盘跌停）、剔除距低点已反弹超8%者（追高风险）。</b>
          <b>每张卡片标注「入场点是否已到」——缩量止跌后收盘站上近3日高点=反弹启动确认；止损锚定近5日最低价(最深-8%)，务必严格止损、轻仓分批！</b>
        </div>
      </div>

      <!-- 低吸埋伏说明横幅 -->
      <div v-if="isAmbush" class="probe-banner ambush-banner">
        <span class="probe-dot"></span>
        <div>
          <strong>低吸埋伏 · 横盘蓄势等启动</strong>
          「低吸埋伏」= 近3个月内出现过<b>≥3次</b>单日涨幅≥8%的大阳（<b>大阳基因</b>活跃），且近期<b>横盘蓄势</b>（10日窄幅箱体整理）或
          <b>已把之前的涨幅基本回吐</b>（跌回启动点）的个股——主力洗盘蓄势，埋伏在启动前、等下一根大阳/涨停。
          横盘口径：<b>10日内最高价与最低价的差≤10%</b> 且首尾净变动≤5%；回吐口径：跌回启动点且<b>近10日已止跌企稳（净变动≤5%，仍在阴跌的不接）</b>。
          条件：非ST/非北交所 · 股价≥3元 · 市值≥20亿 · <b>不剔老登股（传统行业横盘蓄势正是主战场）</b> ·
          <b>现价距一年内最低点涨幅≤50% 且 半年内最高价不超过现价2倍 且 近半年无翻倍主升（位置低才埋伏）</b> ·
          今日涨幅&lt;6%且量能无异动（<b>已启动的不埋伏、不追高</b>）；
          <b>支持下方「行业」「名字好听」筛选。</b>
          <b>每张卡片标注「低吸点是否已到」——现价贴近10日箱体下沿=可分批埋伏；收盘跌破箱体下沿=洗盘失败，务必止损！</b>
        </div>
      </div>

      <!-- 超短量价：盘前竞价选股说明（9:25 定格后不再变动） -->
      <div v-if="isUltra" class="ultra-banner">
        <span class="ultra-dot" :class="{ live: ultraLive }"></span>
        <div>
          <strong>超短量价 · 盘前竞价选股</strong>
          条件：创业板/科创板 · 5日均量首次上穿60日均量 · 今日涨幅≥3% · 近10日涨幅≤20%。
          <b>{{ ultraLive ? '当前在竞价窗口(9:20-9:25)内，每30秒自动刷新。' : '展示9:25竞价定格结果（盘前9:20-9:25滚动扫描的最后一次留存，盘中不再变动）。' }}</b>
          超短为高风险打法，务必严格止损、当日或次日了结。
        </div>
      </div>

      <!-- 补仓信号：口径说明 + 统计（后台每2分钟更新） -->
      <div v-if="isAddSig" class="probe-banner addsig-banner">
        <span class="probe-dot"></span>
        <div>
          <strong>补仓信号 · 全市场 DX 动量</strong>
          信号口径：DX 动量（MTM 双层 EMA 比值）· 创 7 日新低 + DX 曾为负 + 上穿均线，三条件合成 · 5 日内仅保留首个信号。
          标的为<b>全市场 A 股（剔 ST/退市）</b>，日线收盘序列计算、盘中自动叠加快照实时价，后台每 2 分钟更新。<b>仅供研究参考，不构成投资建议。</b>
          <template v-if="data && !data.warming">
            统计：监控 <b>{{ data.scanned }}</b>/{{ data.total_universe }} 只 · 今日触发 <b>{{ data.today_count }}</b> 只 · 近7日触发过 <b>{{ data.recent_count }}</b> 只<template v-if="data.failed_count"> · K 线不足跳过 {{ data.failed_count }} 只</template> · 更新于 {{ formatTime(data.updated_at) }}。
          </template>
          <template v-else>后台计算中，本页会自动轮询…</template>
          <br />
          <b>价位口径：买入=信号时最新价；止损=近10个已完成交易日最低；目标=近60个已完成交易日最高（窗口不含信号当日）。胜率结算入场价=信号日开盘价。</b>
          补仓信号针对已有持仓的加仓动作，务必控制总仓位、分批执行。
        </div>
      </div>

      <!-- ── 选股漏斗：从大盘一步步漏到最终排序 ─────────────────────── -->
      <div v-if="funnelStages.length" class="funnel-card">
        <div class="funnel-head">
          <span class="funnel-title">选股漏斗</span>
          <span class="funnel-sub">{{ isUltra ? '超短量价' : isProbe ? '试盘线' : isDip ? '大跌抄底' : isAmbush ? '低吸埋伏' : isAddSig ? '补仓信号' : '动能买点' }}策略 · {{ isUltra ? '从创业板/科创板逐级筛到最终排序' : '从全市场逐级筛到最终排序' }}</span>
        </div>
        <div class="funnel-flow">
          <template v-for="(s, i) in funnelStages" :key="s.key">
            <div class="fn-stage" :class="{ 'fn-final': i === funnelStages.length - 1 }">
              <div class="fn-bar" :style="{ width: s.barPct + '%', background: s.color }"></div>
              <div class="fn-stage-body">
                <div class="fn-val">{{ s.value }}<span class="fn-unit">只</span></div>
                <div class="fn-lbl">{{ s.label }}</div>
                <div class="fn-desc">{{ s.desc }}</div>
              </div>
              <div v-if="s.drop != null" class="fn-drop">剔除 {{ s.drop }}</div>
            </div>
            <div v-if="i < funnelStages.length - 1" class="fn-arrow">›</div>
          </template>
        </div>
      </div>

      <!-- 今日无明确买点提示 -->
      <div v-if="data.no_buy_point" class="no-buy-banner">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
        <div v-if="isUltra">
          <strong>当前暂无符合条件的超短标的</strong> —— 创业板/科创板中暂无同时满足
          「5日均量首次上穿60日均量 + 今日涨幅≥3% + 近10日涨幅≤20%」的个股，建议空仓等待或继续观望。
        </div>
        <div v-else-if="isProbe">
          <strong>近一个月暂无试盘线标的</strong> —— 全市场暂无满足「放量长上影 + 低位突破前期高点」的试盘线个股，
          主力暂未出手，建议耐心等待。
        </div>
        <div v-else-if="isDip">
          <strong>近10日暂无超跌企稳标的</strong> —— 全市场暂无同时满足「10日回撤≥20% + 缩量止跌」的个股
          （或大跌标的多仍在放量下跌中），跌势未走完，<b>不抄底、不接飞刀</b>，建议空仓等待。
        </div>
        <div v-else-if="isAmbush">
          <strong>暂无符合条件的埋伏标的</strong> —— 全市场暂无同时满足「近3个月有大阳基因(单日涨幅≥8%) + 近10日横盘蓄势/涨幅已回吐」
          且尚未启动的个股（或符合条件的多已拉升），<b>埋伏要买在启动前</b>，建议空仓等待主力洗盘到位。
        </div>
        <div v-else-if="isAddSig">
          <strong>今日全市场无补仓信号触发</strong> —— 「创 7 日新低 + DX 曾为负 + 上穿均线」三条件未同时满足，
          单边下跌或单边拉升期都可能长期空窗，<b>不补仓、不抢反弹</b>。下方若有标的为近 7 日触发过的观察项。
        </div>
        <div v-else>
          <strong>近3日无首次买点</strong> —— 全市场扫描后未发现近3个交易日内首次触发动能买点的标的。
          以下为当前<b>动能较强的观察标的</b>，并非可立即进场的买点，建议以观察为主、轻仓试探，待回踩或突破确认后再考虑。
        </div>
      </div>

      <!-- Market summary -->
      <div class="market-summary">
        <div class="summary-icon">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>
        </div>
        <div class="summary-text">{{ data.market_summary }}</div>
      </div>

      <div class="op-strategy" v-if="data.operation_strategy">
        <span class="op-label">操作策略</span>
        <span class="op-text">{{ data.operation_strategy }}</span>
      </div>

      <!-- 该策略多周期胜率：实时(今日开盘价->现价) / 昨日(昨日开盘价->现价) / 持有 3·7·30 日(滚动) -->
      <div class="winrate-strip" v-if="winHorizons.length">
        <span class="wr-title">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3v18h18"/><path d="M7 14l4-4 3 3 5-6"/></svg>
          {{ stratLabel }}·胜率
        </span>
        <div class="wr-cells">
          <div v-for="h in winHorizons" :key="h.key" class="wr-cell" :title="winTip(h)">
            <div class="wr-h">{{ h.label }}</div>
            <div class="wr-rate" :style="{ color: wrColor(h.win_rate) }">{{ h.win_rate != null ? h.win_rate + '%' : '—' }}</div>
            <div class="wr-avg" :class="h.avg_change == null ? '' : (h.avg_change >= 0 ? 'up' : 'down')">{{ h.avg_change != null ? (h.avg_change >= 0 ? '+' : '') + h.avg_change + '%' : '—' }}</div>
            <div class="wr-n">{{ h.evaluated || 0 }} 只</div>
          </div>
        </div>
        <span class="wr-hint">{{ winLoading ? '加载中…' : '实时/昨日=开盘价买入截至现价；3/7/30日=持有N日收盘卖出(滚动统计)' }}</span>
      </div>

      <!-- 分板块筛选：多条件可叠加（行业 ∩ 板块 ∩ 首日买点 ∩ 概念，AND） -->
      <div v-if="allPicks.length" class="sector-filter">
        <div class="sf-row">
          <span class="sf-label">行业</span>
          <div class="sf-chips">
            <button :class="['sf-chip', { active: !selectedIndustries.length }]" @click="clearFilter('industry')">全部（{{ allPicks.length }}）</button>
            <button v-for="s in industryOptions" :key="'ind-'+s.name"
                    :class="['sf-chip', { active: selectedIndustries.includes(s.name) }]"
                    @click="toggleIndustry(s.name)">{{ s.name }}（{{ s.count }}）</button>
          </div>
        </div>
        <div class="sf-row">
          <span class="sf-label">板块</span>
          <div class="sf-chips">
            <button :class="['sf-chip', { active: !selectedBoards.length }]" @click="clearFilter('board')">全部</button>
            <button v-for="s in boardOptions" :key="'bd-'+s.name"
                    :class="['sf-chip', { active: selectedBoards.includes(s.name) }]"
                    @click="toggleBoard(s.name)">{{ s.name }}（{{ s.count }}）</button>
          </div>
        </div>
        <div class="sf-row" v-if="isMomentum">
          <span class="sf-label">首日买点</span>
          <div class="sf-chips">
            <button :class="['sf-chip', { active: onlyFirstDay }]" @click="toggleFirstDay()">仅首日买点（entry_bars_ago=0）</button>
          </div>
        </div>
        <div class="sf-row" v-if="isAmbush">
          <span class="sf-label">名字</span>
          <div class="sf-chips">
            <button :class="['sf-chip', { active: onlyNiceName }]" @click="toggleNiceName()">仅名字好听（{{ niceNameCount }}）</button>
          </div>
        </div>
        <div class="sf-row" v-if="isAmbush">
          <span class="sf-label">题材</span>
          <div class="sf-chips">
            <button :class="['sf-chip', { active: !selectedThemes.length }]" @click="clearFilter('theme')">全部</button>
            <button v-for="t in themeOptions" :key="'th-'+t.name"
                    :class="['sf-chip', { active: selectedThemes.includes(t.name) }]"
                    @click="toggleTheme(t.name)">{{ t.name }}（{{ t.count }}）</button>
          </div>
        </div>
        <div class="sf-row" v-if="hasConcepts">
          <span class="sf-label">概念</span>
          <div class="sf-chips">
            <button :class="['sf-chip', { active: !selectedConcepts.length }]" @click="clearFilter('concept')">全部</button>
            <button v-for="s in conceptOptions" :key="'cp-'+s.name"
                    :class="['sf-chip', { active: selectedConcepts.includes(s.name) }]"
                    @click="toggleConcept(s.name)">{{ s.name }}（{{ s.count }}）</button>
          </div>
        </div>
      </div>

      <!-- Picks grid (card view) -->
      <div v-if="viewMode === 'card'" class="picks-grid">
        <div
          v-for="pick in pagedPicks" :key="pick.code"
          class="pick-card"
          :class="['risk-' + (pick.risk_level || '中'), { 'is-observe': pick.no_buy_point }]"
        >
          <div class="card-head">
            <div class="card-rank">#{{ pick.rank }}</div>
            <span v-if="isAddSig && pick.signal === 1" class="first-buy-badge">今日触发</span>
            <span v-if="!isUltra && !isProbe && !isDip && !isAmbush && !isAddSig && pick.momentum?.entry_bars_ago === 0" class="first-buy-badge">首日买点</span>
            <span v-if="pick.no_buy_point" class="observe-badge">观察</span>
            <div class="card-stock">
              <router-link :to="'/stock/' + pick.code" class="stock-name" target="_blank" rel="noopener">{{ pick.name }}</router-link>
              <div class="stock-code">{{ pick.code }}</div>
            </div>
            <div class="card-tags">
              <span class="tag-sector" v-if="pick.sector">{{ pick.sector }}</span>
              <span :class="['tag-risk', 'risk-' + (pick.risk_level || '中')]">{{ pick.risk_level || '中' }}险</span>
            </div>
          </div>

          <!-- 试盘点/大跌抄底/低吸埋伏：入场点是否已到（醒目标注） -->
          <div v-if="(isProbe || isDip || isAmbush) && pick.entry_state" class="probe-entry" :class="'pe-' + pick.entry_state">
            <span class="pe-badge">
              <svg v-if="pick.entry_ready" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>
              <svg v-else-if="pick.entry_state === 'failed'" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
              <svg v-else width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 15"/></svg>
              {{ pick.entry_label }}
            </span>
            <span class="pe-note">{{ pick.entry_note }}</span>
          </div>

          <div class="card-price" v-if="pick.price || pick.change_pct !== undefined">
            <span class="price-val" v-if="pick.price">¥{{ pick.price?.toFixed(2) }}</span>
            <span v-if="pick.change_pct !== undefined && pick.change_pct !== null" :class="['price-change', pick.change_pct >= 0 ? 'up' : 'down']">
              {{ pick.change_pct >= 0 ? '+' : '' }}{{ pick.change_pct?.toFixed(2) }}%
            </span>
            <div class="price-meta">
              <span v-if="pick.pe">PE {{ pick.pe?.toFixed(1) }}</span>
              <span v-if="pick.pb">PB {{ pick.pb?.toFixed(2) }}</span>
            </div>
          </div>

          <!-- 日线走势：近 60 日收盘价折线，点击股票名可跳转个股页看完整 K 线 -->
          <div class="card-chart">
            <StockMiniChart v-if="klineMap[pick.code]?.length >= 2"
              :data="klineMap[pick.code]" :intraday="false"
              :color="pick.change_pct >= 0 ? 'red' : 'green'"
              :width="260" :height="44" />
            <div v-else class="chart-placeholder">{{ klineMap[pick.code] ? '暂无日K' : '加载走势…' }}</div>
          </div>

          <div class="card-reason">{{ pick.reason }}</div>

          <!-- 概念逻辑：行业 + 最相关概念标签 + 3 句话概念逻辑（参考研报/调研纪要/韭研公社） -->
          <div class="card-concept" v-if="pick.concept_logic || conceptTags(pick).length">
            <div class="concept-tags" v-if="pickIndustry(pick) !== '其他' || conceptTags(pick).length">
              <span class="ct-ind" v-if="pickIndustry(pick) !== '其他'">{{ pickIndustry(pick) }}</span>
              <span class="ct-concept" v-for="c in conceptTags(pick)" :key="c">{{ c }}</span>
            </div>
            <div class="concept-logic" v-if="pick.concept_logic">{{ pick.concept_logic }}</div>
          </div>

          <div class="card-signals" v-if="pick.signals?.length">
            <span v-for="sig in pick.signals" :key="sig" class="signal-tag">{{ sig }}</span>
          </div>

          <!-- 补仓信号专属：近30个交易日历史信号触发日期 -->
          <div class="card-hist" v-if="isAddSig && pick.signal_history?.length">
            <span class="hist-title">近30日信号</span>
            <div class="hist-chips">
              <span v-for="d in pick.signal_history" :key="d" class="hist-chip" :class="{ fresh: d === todayStr }">{{ d.slice(5) }}</span>
            </div>
          </div>

          <!-- 历史信号逐日涨幅（全策略）：该股历史上出现本策略信号后第1~5个交易日的每日平均涨幅 -->
          <div class="card-hist5" v-if="pick.hist5?.days?.length">
            <span class="hist-title">历史信号后</span>
            <div class="hist-chips">
              <span v-for="d in pick.hist5.days" :key="d.d"
                class="hist-chip hist5-chip" :class="d.avg_pct >= 0 ? 'h5-up' : 'h5-down'"
                :title="`第${d.d}个交易日：${pick.hist5.samples}次样本中 ${d.win_pct}% 上涨`">D{{ d.d }} {{ d.avg_pct >= 0 ? '+' : '' }}{{ d.avg_pct.toFixed(2) }}%</span>
            </div>
            <span class="hist5-n">{{ pick.hist5.samples }}次样本</span>
          </div>

          <div class="card-momentum" v-if="pick.momentum">
            <span class="momo-chip momo-score" v-if="!isAddSig">{{ isUltra ? '量价' : isProbe ? '试盘' : isDip ? '超跌' : isAmbush ? '埋伏' : '动能' }} {{ pick.momentum.score }}</span>
            <span class="momo-chip" :class="'momo-state-' + (pick.momentum.state || 'hold')">
              {{ (isProbe || isDip || isAmbush || isAddSig) ? (pick.momentum.status_label || stateLabel(pick.momentum.state)) : stateLabel(pick.momentum.state) }}
            </span>
            <!-- 试盘专属：试盘日 + 量比 + 健康度 -->
            <template v-if="isProbe">
              <span class="momo-chip momo-stage" v-if="pick.momentum.days_since != null">{{ pick.momentum.days_since === 0 ? '今日试盘' : pick.momentum.days_since + '日前试盘' }}</span>
              <span class="momo-chip momo-dir" v-if="pick.momentum.vol_ratio">放量 {{ pick.momentum.vol_ratio }}x</span>
              <span class="momo-chip momo-cross" v-if="pick.momentum.pullback_ok">缩量回踩</span>
              <span class="momo-chip momo-fail" v-if="pick.momentum.giveup">主力放弃</span>
            </template>
            <!-- 大跌抄底专属：回撤深度 + 缩量比 + 止跌形态 -->
            <template v-else-if="isDip">
              <span class="momo-chip momo-fail" v-if="pick.momentum.drawdown != null">10日回撤 {{ pick.momentum.drawdown }}%</span>
              <span class="momo-chip momo-cross" v-if="pick.momentum.vol_shrink && pick.momentum.vol_ratio5 != null">缩量 {{ pick.momentum.vol_ratio5 }}x</span>
              <span class="momo-chip momo-fail" v-if="!pick.momentum.vol_shrink">抛压未衰竭</span>
              <span class="momo-chip momo-stage" v-if="pick.momentum.stab_type">形态:{{ pick.momentum.stab_type }}</span>
              <span class="momo-chip momo-fail" v-if="pick.momentum.new_low">仍创新低</span>
            </template>
            <!-- 低吸埋伏专属：大阳基因 + 横盘/回吐形态 + 箱体位置 + 名字 -->
            <template v-else-if="isAmbush">
              <span class="momo-chip momo-stage" v-if="pick.momentum.surge_days != null">大阳基因 {{ pick.momentum.surge_days }}次</span>
              <span class="momo-chip momo-dir" v-if="pick.momentum.days_since_surge != null">最近{{ pick.momentum.days_since_surge }}日前大阳</span>
              <span class="momo-chip momo-cross" v-if="pick.momentum.sideways">横盘振幅 {{ pick.momentum.flat_range }}%</span>
              <span class="momo-chip momo-cross" v-else-if="pick.momentum.giveback">回吐 {{ pick.momentum.retracement }}%</span>
              <span class="momo-chip momo-cross" v-if="pick.momentum.vol_shrink && pick.momentum.vol_ratio5 != null">缩量 {{ pick.momentum.vol_ratio5 }}x</span>
              <span class="momo-chip" v-if="pick.momentum.box_pos != null">箱体位置 {{ Math.round(pick.momentum.box_pos * 100) }}%</span>
              <span class="momo-chip momo-name" v-if="pick.momentum.name_nice" :title="(pick.momentum.name_reasons || []).join('、')">名字好听</span>
            </template>
            <span class="momo-chip momo-dir" v-if="!isProbe && !isDip && !isAmbush && pick.momentum.direction">{{ dirLabel(pick.momentum.direction) }}</span>
            <span class="momo-chip momo-rr" v-if="!isDip && !isAmbush && pick.momentum.rr">盈亏比 {{ pick.momentum.rr }}</span>
          </div>

          <!-- 四维动能（仅动能策略）：自身历史 / 与价格 / 与大盘 / 反向压力 -->
          <div class="card-dims" v-if="!isUltra && !isProbe && !isDip && !isAmbush && pick.momentum && pick.momentum.dimensions">
            <span class="dims-title">四维动能</span>
            <span
              v-for="dim in dimList(pick.momentum.dimensions)"
              :key="dim.key"
              class="dim-chip"
              :class="dim.cls"
              :title="dim.desc"
            >{{ dim.name }} <b>{{ dim.label }}</b><i v-if="dim.score != null">{{ dim.scoreText }}</i></span>
          </div>

          <!-- 资金四维:暗盘/明盘 流入流出(当日逐笔重建,momentum/probe) -->
          <div class="card-capflow" v-if="pick.capital_flow && pick.capital_flow.flow4">
            <div class="cf-head">
              <span class="cf-title">资金流向</span>
              <span class="cf-tag" v-if="pick.capital_flow.truncated">采样</span>
              <span class="cf-tag cf-level" :class="'cfl-' + (pick.capital_flow.level || '低')" v-if="pick.capital_flow.detected">{{ pick.capital_flow.level || '低' }}暗盘</span>
            </div>
            <div class="cf-msg" v-if="pick.capital_flow.msg">{{ pick.capital_flow.msg }}</div>
            <div class="cf-grid">
              <div class="cf-cell cf-in"><div class="cf-lbl">暗盘流入</div><div class="cf-val">{{ fmtCap(pick.capital_flow.flow4.dark_in) }}</div></div>
              <div class="cf-cell cf-out"><div class="cf-lbl">暗盘流出</div><div class="cf-val">{{ fmtCap(pick.capital_flow.flow4.dark_out) }}</div></div>
              <div class="cf-cell cf-in"><div class="cf-lbl">明盘流入</div><div class="cf-val">{{ fmtCap(pick.capital_flow.flow4.bright_in) }}</div></div>
              <div class="cf-cell cf-out"><div class="cf-lbl">明盘流出</div><div class="cf-val">{{ fmtCap(pick.capital_flow.flow4.bright_out) }}</div></div>
            </div>
            <div class="cf-net-row">
              <span class="cf-net">暗盘净 <b :class="netClass(pick.capital_flow.flow4.dark_net)">{{ fmtNet(pick.capital_flow.flow4.dark_net) }}</b></span>
              <span class="cf-net">明盘净 <b :class="netClass(pick.capital_flow.flow4.bright_net)">{{ fmtNet(pick.capital_flow.flow4.bright_net) }}</b></span>
            </div>
          </div>

          <div class="card-price-levels" v-if="pick.buy_price || pick.stop_price || pick.target_price">
            <div class="pl-item pl-buy" v-if="pick.buy_price"><div class="pl-lbl">买入价</div><div class="pl-val">{{ pick.buy_price }}</div></div>
            <div class="pl-item pl-warn" v-if="(isProbe || isDip || isAmbush) && pick.warn_price"><div class="pl-lbl">{{ (isProbe || isAmbush) ? '黄牌 -3%' : '黄牌 -4%' }}</div><div class="pl-val">{{ pick.warn_price }}</div></div>
            <div class="pl-item pl-stop" v-if="pick.stop_price"><div class="pl-lbl">{{ isAddSig ? '止损·10日低' : isProbe ? '红牌止损' : '止损价' }}</div><div class="pl-val">{{ pick.stop_price }}</div></div>
            <div class="pl-item pl-target" v-if="pick.target_price"><div class="pl-lbl">{{ isAddSig ? '目标·60日高' : '目标价' }}</div><div class="pl-val">{{ pick.target_price }}</div></div>
          </div>
        </div>
      </div>

      <!-- List view: compact one-line rows, same pagedPicks across all strategy tabs -->
      <div v-else class="picks-list">
        <div
          v-for="pick in pagedPicks" :key="pick.code"
          class="pick-row"
          :class="['risk-' + (pick.risk_level || '中'), { 'is-observe': pick.no_buy_point }]"
        >
          <div class="card-rank">#{{ pick.rank }}</div>
          <div class="pr-main">
            <div class="pr-name-line">
              <router-link :to="'/stock/' + pick.code" class="stock-name" target="_blank" rel="noopener">{{ pick.name }}</router-link>
              <span class="pr-code">{{ pick.code }}</span>
              <span class="tag-sector" v-if="pickIndustry(pick) !== '其他'">{{ pickIndustry(pick) }}</span>
              <span v-if="isAddSig && pick.signal === 1" class="first-buy-badge">今日触发</span>
              <span v-if="!isUltra && !isProbe && !isDip && !isAmbush && !isAddSig && pick.momentum?.entry_bars_ago === 0" class="first-buy-badge">首日买点</span>
              <span v-if="pick.no_buy_point" class="observe-badge">观察</span>
              <span v-if="(isProbe || isDip || isAmbush) && pick.entry_state" class="pe-inline" :class="'pei-' + pick.entry_state">{{ pick.entry_label }}</span>
            </div>
            <div class="pr-reason" :title="pick.reason">{{ pick.reason }}</div>
          </div>
          <div class="pr-price" v-if="pick.price || pick.change_pct !== undefined">
            <span class="price-val" v-if="pick.price">¥{{ pick.price?.toFixed(2) }}</span>
            <span v-if="pick.change_pct !== undefined && pick.change_pct !== null" :class="['price-change', pick.change_pct >= 0 ? 'up' : 'down']">{{ pick.change_pct >= 0 ? '+' : '' }}{{ pick.change_pct?.toFixed(2) }}%</span>
          </div>
          <div class="pr-momo" v-if="pick.momentum">
            <span class="momo-chip" :class="'momo-state-' + (pick.momentum.state || 'hold')">{{ momoStatus(pick) }}</span>
            <span class="momo-chip momo-score" v-if="!isAddSig && pick.momentum.score != null">{{ scoreLabel }} {{ pick.momentum.score }}</span>
            <!-- 试盘：距今天数 + 量比 + 回踩/放弃 -->
            <template v-if="isProbe">
              <span class="momo-chip momo-stage" v-if="pick.momentum.days_since != null">{{ pick.momentum.days_since === 0 ? '今日试盘' : pick.momentum.days_since + '日前试盘' }}</span>
              <span class="momo-chip momo-dir" v-if="pick.momentum.vol_ratio">放量 {{ pick.momentum.vol_ratio }}x</span>
              <span class="momo-chip momo-cross" v-if="pick.momentum.pullback_ok">缩量回踩</span>
              <span class="momo-chip momo-fail" v-if="pick.momentum.giveup">主力放弃</span>
            </template>
            <!-- 大跌抄底：回撤深度 + 缩量比 + 止跌形态 -->
            <template v-else-if="isDip">
              <span class="momo-chip momo-fail" v-if="pick.momentum.drawdown != null">10日回撤 {{ pick.momentum.drawdown }}%</span>
              <span class="momo-chip momo-cross" v-if="pick.momentum.vol_shrink && pick.momentum.vol_ratio5 != null">缩量 {{ pick.momentum.vol_ratio5 }}x</span>
              <span class="momo-chip momo-stage" v-if="pick.momentum.stab_type">形态:{{ pick.momentum.stab_type }}</span>
              <span class="momo-chip momo-fail" v-if="pick.momentum.new_low">仍创新低</span>
            </template>
            <!-- 低吸埋伏：大阳基因 + 横盘/回吐 -->
            <template v-else-if="isAmbush">
              <span class="momo-chip momo-stage" v-if="pick.momentum.surge_days != null">大阳基因 {{ pick.momentum.surge_days }}次</span>
              <span class="momo-chip momo-cross" v-if="pick.momentum.sideways">横盘 {{ pick.momentum.flat_range }}%</span>
              <span class="momo-chip momo-cross" v-else-if="pick.momentum.giveback">回吐 {{ pick.momentum.retracement }}%</span>
              <span class="momo-chip momo-name" v-if="pick.momentum.name_nice">名字好听</span>
            </template>
            <!-- 补仓信号：近30日触发次数 -->
            <template v-else-if="isAddSig">
              <span class="momo-chip momo-stage" v-if="pick.signal_history?.length">近30日{{ pick.signal_history.length }}次</span>
            </template>
            <!-- 动能/超短：方向 + 盈亏比 -->
            <template v-else>
              <span class="momo-chip momo-dir" v-if="pick.momentum.direction">{{ dirLabel(pick.momentum.direction) }}</span>
              <span class="momo-chip momo-rr" v-if="pick.momentum.rr">盈亏比 {{ pick.momentum.rr }}</span>
            </template>
          </div>
          <div class="pr-levels" v-if="pick.buy_price || pick.stop_price || pick.target_price">
            <span class="pl-mini buy" v-if="pick.buy_price">买 {{ pick.buy_price }}</span>
            <span class="pl-mini warn" v-if="(isProbe || isDip || isAmbush) && pick.warn_price">黄 {{ pick.warn_price }}</span>
            <span class="pl-mini stop" v-if="pick.stop_price">损 {{ pick.stop_price }}</span>
            <span class="pl-mini target" v-if="pick.target_price">标 {{ pick.target_price }}</span>
          </div>
          <div class="pr-hist5" v-if="pick.hist5?.days?.length">
            <span v-for="d in pick.hist5.days" :key="d.d"
              class="hist-chip hist5-chip" :class="d.avg_pct >= 0 ? 'h5-up' : 'h5-down'"
              :title="`第${d.d}个交易日：${pick.hist5.samples}次样本中 ${d.win_pct}% 上涨`">D{{ d.d }} {{ d.avg_pct >= 0 ? '+' : '' }}{{ d.avg_pct.toFixed(2) }}%</span>
          </div>
        </div>
      </div>

      <!-- 分页 -->
      <div v-if="totalPages > 1" class="picks-pagination">
        <button class="pg-btn" @click="gotoPage(page - 1)" :disabled="page === 1">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="15 18 9 12 15 6"/></svg>
        </button>
        <button
          v-for="p in totalPages" :key="p"
          :class="['pg-num', { active: p === page }]"
          @click="gotoPage(p)"
        >{{ p }}</button>
        <button class="pg-btn" @click="gotoPage(page + 1)" :disabled="page >= totalPages">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="9 18 15 12 9 6"/></svg>
        </button>
        <span class="pg-info">共 {{ filteredPicks.length }} 只 · {{ page }}/{{ totalPages }} 页</span>
      </div>

      <div class="disclaimer">⚠️ {{ (isUltra || isProbe || isDip) ? (isDip ? '以上为规则化扫描结果（非 AI 生成），仅供参考，不构成投资建议；抄底为左侧高风险操作，务必带好止损、轻仓分批。' : '以上为规则化扫描结果（非 AI 生成），仅供参考，不构成投资建议；试盘/超短风险高，务必带好止损。') : (isAddSig ? '以上为规则化扫描结果（非 AI 生成），仅供参考，不构成投资建议；补仓信号针对已有持仓的加仓动作，务必控制总仓位、分批执行。' : isAmbush ? '以上为规则化扫描结果（非 AI 生成），仅供参考，不构成投资建议；埋伏为左侧交易，破箱体止损、轻仓分批。' : '以上内容由 AI 模型基于量化因子数据分析生成，仅供参考，不构成投资建议。') }}</div>
    </template>

  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import axios from 'axios'
import { useAuthStore } from '../stores/auth'
import StockMiniChart from '../components/StockMiniChart.vue'
import StrategyBacktestPanel from '../components/StrategyBacktestPanel.vue'

const auth = useAuthStore()

// 荐股例行由后台计划任务生成；手动「重新分析」已完全收口到后台管理
// （/admin → AI 荐股 tab，仅管理员可重跑）。本页对所有用户只读最新结果。

// ── 选股策略 Tab（动能买点 / 超短量价 / 试盘点 / 大跌抄底 / 低吸埋伏 / 补仓信号）────────
const STRATEGIES = [
  { key: 'momentum', label: '动能买点', desc: '近3日内首次触发动能买点，短中线' },
  { key: 'ultra', label: '超短量价', desc: '盘前9:20-9:25量价突破，创业板/科创板超短' },
  { key: 'probe', label: '试盘点', desc: '近一个月放量长上影+低位突破前期高点，主力试盘' },
  { key: 'dip', label: '大跌抄底', desc: '近10日高点回撤≥20%后缩量止跌企稳，博超跌反弹' },
  { key: 'ambush', label: '低吸埋伏', desc: '3个月内有单日涨幅≥8%大阳基因+近期横盘蓄势/涨幅回吐，含老登股，埋伏等启动' },
  { key: 'addsig', label: '补仓信号', desc: '全市场A股 DX 动量补仓信号，后台每2分钟更新' },
]
const strategy = ref('momentum')
const isUltra = computed(() => strategy.value === 'ultra')
const isProbe = computed(() => strategy.value === 'probe')
const isDip = computed(() => strategy.value === 'dip')
const isAmbush = computed(() => strategy.value === 'ambush')
const isAddSig = computed(() => strategy.value === 'addsig')
const showBacktest = ref(false)

// ── 展示形式：卡片(豆腐块) / 列表(紧凑单行) ──────────────────────────────────
// 视图级统一状态：六个策略 tab 共用同一形式（切 tab 不重置），localStorage 记忆选择
const VIEW_MODE_KEY = 'aipicks_view_mode'
const viewMode = ref((() => {
  try { return localStorage.getItem(VIEW_MODE_KEY) === 'list' ? 'list' : 'card' } catch { return 'card' }
})())
function setViewMode(m) {
  viewMode.value = m
  try { localStorage.setItem(VIEW_MODE_KEY, m) } catch { /* ignore */ }
}
const todayStr = (() => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
})()

// 当前策略对应的可回测策略类（仅动能有日线单标的回测版；
// 超短量价/试盘点为盘前/事件型，无法在日线回测引擎中如实还原，回测不带策略预选）。
const BT_STRATEGY_MAP = {
  momentum: 'strategies.examples.ai_pick_strategies.MomentumPickStrategy',
}
function backtestLink(code) {
  const s = BT_STRATEGY_MAP[strategy.value]
  return '/backtest?symbols=' + code + (s ? '&strategy=' + encodeURIComponent(s) : '')
}

// 超短量价：是否处于盘前竞价窗口(交易日 9:20-9:25)——窗口内每30s自动刷新
const clockNow = ref(new Date())
const ultraLive = computed(() => {
  if (!isUltra.value) return false
  const d = clockNow.value
  const wd = d.getDay()
  if (wd === 0 || wd === 6) return false
  const hm = d.getHours() * 60 + d.getMinutes()
  return hm >= (9 * 60 + 20) && hm <= (9 * 60 + 25)
})

const data = ref(null)
const loading = ref(false)
const error = ref('')
const showHistory = ref(false)
const history = ref([])
const activeKey = ref('')   // 当前加载的历史键(日期_时段)，用于高亮历史列表

// ── 该策略多周期胜率(实时/昨日/3日/7日/30日)────────────────────────────────
const winrate = ref(null)
const winLoading = ref(false)
const winHorizons = computed(() => winrate.value?.horizons || [])
const stratLabel = computed(() => (STRATEGIES.find(s => s.key === strategy.value) || {}).label || '策略')
function wrColor(v) {
  if (v == null) return 'var(--text-3)'
  if (v >= 60) return 'var(--up)'
  if (v >= 40) return 'var(--accent)'
  return 'var(--down)'
}
function winTip(h) {
  if (h.is_realtime) return `今日推荐 ${h.total || 0} 只，已取到开盘价的 ${h.evaluated || 0} 只：胜${h.win || 0}/负${h.loss || 0}`
  if (h.key === 'yesterday') return `昨日推荐 ${h.total || 0} 只，已取到入场价的 ${h.evaluated || 0} 只：胜${h.win || 0}/负${h.loss || 0}`
  return `历史推荐持有${h.label}样本 ${h.evaluated || 0} 只：胜${h.win || 0}/负${h.loss || 0}`
}
async function fetchWinrate() {
  winLoading.value = true
  try {
    const r = await axios.get('/api/predictions/strategy-winrate', { params: { pick_strategy: strategy.value } })
    winrate.value = r.data
  } catch { /* 保留旧值 */ } finally {
    winLoading.value = false
  }
}

// ── 行业 / 概念 筛选（多选 + 按账户保存习惯）──────────────────────────────────
// 行业维度用「申万一级行业」(后端 sw_industry)，缺失才回退新浪行业/权威 sector；
// 概念维度取同花顺概念成分。两维度均支持多选，空 = 全部；缺失归到「其他」。
// 选中项按账户存 localStorage，下次进来自动回填（行业习惯长期保留，概念也一并记忆）。
const isMomentum = computed(() => strategy.value === 'momentum')
// 多条件可叠加筛选（AND）：行业 ∩ 板块 ∩ 首日买点 ∩ 概念，空 = 该维度不限。
// 板块(主板/创业板/科创板/北交所)与首日买点(entry_bars_ago===0)为独立检索条件，
// 可与行业/概念任意叠加（用户要求「选行业后还能筛创业板、再筛首日买点」）。
const selectedIndustries = ref([])   // 行业多选，空=全部
const selectedBoards = ref([])       // 板块多选，空=全部
const selectedConcepts = ref([])     // 概念多选，空=全部
const selectedThemes = ref([])       // 题材多选（大消费/AI应用，后端打标），空=全部
const onlyFirstDay = ref(false)      // 仅首日买点（entry_bars_ago===0），仅 momentum 有意义
const onlyNiceName = ref(false)      // 仅名字好听（后端启发式评分≥65），仅低吸埋伏有意义
const niceNameCount = computed(() => allPicks.value.filter(p => p.momentum?.name_nice).length)
function pickIndustry(p) { return (p?.industry || p?.sector || p?.sw_industry || '').trim() || '其他' }
// 板块归属（按 6 位代码前缀）：主板/创业板/科创板/北交所
function pickBoard(p) {
  const c = (p?.code || '').trim()
  if (c.startsWith('300') || c.startsWith('301')) return '创业板'
  if (c.startsWith('688') || c.startsWith('689')) return '科创板'
  if (c.startsWith('4') || c.startsWith('8') || c.startsWith('920')) return '北交所'
  return '主板'
}
// 概念维度：优先 AI 选出的 key_concepts（恒存在、且已落在权威概念名单内），
// 回退权威全量 concepts。后端概念库(同花顺)被反爬时常为空，故以 key_concepts 为主，
// 保证「概念」筛选行能渲染、chips 有数、与行业/板块交叉筛选可用。
function pickConcepts(p) {
  const arr = Array.isArray(p?.key_concepts) ? p.key_concepts
    : (Array.isArray(p?.concepts) ? p.concepts : [])
  return arr.filter(Boolean)
}
// 卡片展示用「最相关概念」：取 pickConcepts 前 2 个
function conceptTags(p) { return pickConcepts(p).slice(0, 2) }
const hasConcepts = computed(() => allPicks.value.some(p => pickConcepts(p).length))

// 选择习惯持久化：按账户 + 维度分槽存（industry/board/concept/firstDay 各自独立）
function _prefKey() { return `aipicks_sector_filter_${auth.user?.id || 'anon'}` }
function _loadPrefs() {
  try { return JSON.parse(localStorage.getItem(_prefKey()) || '{}') } catch { return {} }
}
function _savePref(dim, val) {
  const prefs = _loadPrefs()
  prefs[dim] = val
  try { localStorage.setItem(_prefKey(), JSON.stringify(prefs)) } catch { /* ignore */ }
}
function _restorePref(dim) {
  const prefs = _loadPrefs()
  const v = prefs[dim]
  if (dim === 'firstDay') { onlyFirstDay.value = !!v; return }
  if (dim === 'nameNice') { onlyNiceName.value = !!v; return }
  const map = { industry: selectedIndustries, board: selectedBoards, concept: selectedConcepts, theme: selectedThemes }
  ;(map[dim] || selectedIndustries).value = Array.isArray(v) ? v : []
}
function _restoreAllPrefs() {
  _restorePref('industry'); _restorePref('board'); _restorePref('concept'); _restorePref('firstDay'); _restorePref('nameNice'); _restorePref('theme')
}

// 三组多选 options：行业(数量降序) / 板块(固定顺序 主板/创业板/科创板/北交所) / 概念(数量降序)
const industryOptions = computed(() => {
  const counts = new Map()
  for (const p of allPicks.value) counts.set(pickIndustry(p), (counts.get(pickIndustry(p)) || 0) + 1)
  return [...counts.entries()].map(([name, count]) => ({ name, count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, 'zh'))
})
const boardOptions = computed(() => {
  const order = ['主板', '创业板', '科创板', '北交所']
  const counts = new Map()
  for (const p of allPicks.value) counts.set(pickBoard(p), (counts.get(pickBoard(p)) || 0) + 1)
  return order.map(name => ({ name, count: counts.get(name) || 0 })).filter(e => e.count > 0)
})
const conceptOptions = computed(() => {
  const counts = new Map()
  for (const p of allPicks.value) for (const c of pickConcepts(p)) counts.set(c, (counts.get(c) || 0) + 1)
  return [...counts.entries()].map(([name, count]) => ({ name, count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, 'zh'))
})
// 题材选项：固定顺序（大消费/AI应用，后端 _THEME_DEFS 打标），计数来自当前 picks
const THEME_ORDER = ['大消费', 'AI应用']
const themeOptions = computed(() => {
  const counts = new Map()
  for (const p of allPicks.value) for (const t of (p.themes || [])) counts.set(t, (counts.get(t) || 0) + 1)
  return THEME_ORDER.map(name => ({ name, count: counts.get(name) || 0 })).filter(e => e.count > 0)
})

// 多条件 AND 叠加：行业 ∩ 板块 ∩ 首日买点 ∩ 概念
const filteredPicks = computed(() => {
  let arr = allPicks.value
  if (selectedIndustries.value.length) {
    const sel = new Set(selectedIndustries.value)
    arr = arr.filter(p => sel.has(pickIndustry(p)))
  }
  if (selectedBoards.value.length) {
    const sel = new Set(selectedBoards.value)
    arr = arr.filter(p => sel.has(pickBoard(p)))
  }
  if (isMomentum.value && onlyFirstDay.value) {
    arr = arr.filter(p => p.momentum?.entry_bars_ago === 0)
  }
  if (isAmbush.value && onlyNiceName.value) {
    arr = arr.filter(p => p.momentum?.name_nice)
  }
  if (selectedConcepts.value.length) {
    const sel = new Set(selectedConcepts.value)
    arr = arr.filter(p => pickConcepts(p).some(c => sel.has(c)))
  }
  if (selectedThemes.value.length) {
    const sel = new Set(selectedThemes.value)
    arr = arr.filter(p => (p.themes || []).some(t => sel.has(t)))
  }
  return arr
})

function _toggleIn(refArr, dim, name) {
  const i = refArr.value.indexOf(name)
  if (i >= 0) refArr.value.splice(i, 1)
  else refArr.value.push(name)
  _savePref(dim, refArr.value)
  page.value = 1
}
function toggleIndustry(name) { _toggleIn(selectedIndustries, 'industry', name) }
function toggleBoard(name) { _toggleIn(selectedBoards, 'board', name) }
function toggleConcept(name) { _toggleIn(selectedConcepts, 'concept', name) }
function toggleTheme(name) { _toggleIn(selectedThemes, 'theme', name) }
function toggleFirstDay() {
  onlyFirstDay.value = !onlyFirstDay.value
  _savePref('firstDay', onlyFirstDay.value)
  page.value = 1
}
function toggleNiceName() {
  onlyNiceName.value = !onlyNiceName.value
  _savePref('nameNice', onlyNiceName.value)
  page.value = 1
}
function clearFilter(dim) {
  // 不能把 ref 从模板直接传进来——Vue <script setup> 在模板里会自动解包 ref，
  // 传过来的是数组而非 ref，`refArr.value = []` 会变成给数组挂 .value 属性(空操作)。
  // 改为按 dim 在脚本里查 ref，保证 .value 赋值能触发响应式更新。
  const map = { industry: selectedIndustries, board: selectedBoards, concept: selectedConcepts, theme: selectedThemes }
  const refArr = map[dim]
  if (!refArr) return
  refArr.value = []
  _savePref(dim, [])
  page.value = 1
}

// ── 分页 ──────────────────────────────────────────────────────────────────
const PAGE_SIZE = 12
const page = ref(1)
const allPicks = computed(() => data.value?.picks || [])
const totalPages = computed(() => Math.max(1, Math.ceil(filteredPicks.value.length / PAGE_SIZE)))
const pagedPicks = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return filteredPicks.value.slice(start, start + PAGE_SIZE)
})

// ── 每只推荐股的迷你日线走势：按页 fetch 近 60 日日K，缓存复用 ──────────────────
// null=加载中、[]=无数据、[bars]=已就绪；点击股票名可跳转个股页看完整 K 线
const klineMap = ref({})
async function fetchKline(code) {
  if (!code || klineMap.value[code] !== undefined) return
  klineMap.value = { ...klineMap.value, [code]: null }
  try {
    const r = await axios.get(`/api/market/kline/${code}`, { params: { period: 'day', count: 60 } })
    klineMap.value = { ...klineMap.value, [code]: r.data?.bars || [] }
  } catch {
    klineMap.value = { ...klineMap.value, [code]: [] }
  }
}
watch([pagedPicks, viewMode], ([picks, mode]) => {
  // 列表视图不渲染迷你图，跳过日K拉取省流量
  if (mode !== 'card') return
  picks.forEach(p => fetchKline(p.code))
}, { immediate: true })
function gotoPage(p) {
  if (p < 1 || p > totalPages.value) return
  page.value = p
  // 翻页后滚回推荐区顶部
  document.querySelector('.picks-grid, .picks-list')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

// ── 选股漏斗：从全市场逐级筛到最终排序 ──────────────────────────────────────
const funnel = computed(() => data.value?.funnel || null)
const funnelStages = computed(() => {
  const f = funnel.value
  if (!f || !f.market_total) return []
  let raw
  if (isAddSig.value) {
    // 补仓信号：三级漏斗（全市场 -> 可计算 -> 展示项）
    raw = [
      { key: 'market', label: '全市场', value: f.market_total, color: '#64748b',
        desc: '快照全部 A 股（剔 ST/退市）' },
      { key: 'scored', label: '可计算', value: f.scored, color: '#2563eb',
        desc: '本地 K 线足够、完成 DX 动量计算' },
      { key: 'final', label: '展示项', value: f.recommended ?? (data.value?.picks?.length || 0),
        color: '#dc2626', desc: '今日触发 + 近7日触发过（全量返回不截断）' },
    ]
  } else if (isUltra.value) {
    // 超短量价：纯规则化漏斗（不走 AI）
    raw = [
      { key: 'market', label: '创业/科创板', value: f.market_total, color: '#64748b',
        desc: '创业板+科创板全部' },
      { key: 'filter', label: '剔退市', value: f.after_filter, color: '#0891b2',
        desc: '仅剔退市股（保留 ST）' },
      { key: 'scored', label: '可评分', value: f.scored, color: '#2563eb',
        desc: '有日 K 缓存可计算' },
      { key: 'buy', label: '量能上穿', value: f.buy_points, color: '#7c3aed',
        desc: '5日均量首次上穿60日+近10日涨幅≤20%' },
      { key: 'selected', label: '今日≥3%', value: f.selected, color: '#d97706',
        desc: '叠加今日涨幅≥3%' },
      { key: 'final', label: '入选排序', value: f.recommended ?? (data.value?.picks?.length || 0),
        color: '#dc2626', desc: '按今日涨幅+量比排序' },
    ]
  } else if (isProbe.value) {
    // 试盘线：纯规则化漏斗（不走 AI）
    raw = [
      { key: 'market', label: '全市场', value: f.market_total, color: '#64748b',
        desc: '快照全部 A 股' },
      { key: 'filter', label: '流动性过滤', value: f.after_filter, color: '#0891b2',
        desc: '剔退市/低成交额/金融板块' },
      { key: 'scored', label: '可评分', value: f.scored, color: '#2563eb',
        desc: '有日 K 缓存可计算' },
      { key: 'buy', label: '试盘线', value: f.buy_points, color: '#7c3aed',
        desc: '放量长上影+突破前期高点(已排除大盘跳水日)' },
      { key: 'selected', label: '涨幅可控', value: f.selected ?? f.buy_points, color: '#d97706',
        desc: '剔除试盘至今已涨过多(入场已过)' },
      { key: 'final', label: '入选排序', value: f.recommended ?? (data.value?.picks?.length || 0),
        color: '#dc2626', desc: '入场点已到优先·按试盘日远近排序' },
    ]
  } else if (isDip.value) {
    // 大跌抄底：纯规则化漏斗（不走 AI）
    raw = [
      { key: 'market', label: '全市场', value: f.market_total, color: '#64748b',
        desc: '快照全部 A 股' },
      { key: 'filter', label: '流动性过滤', value: f.after_filter, color: '#0891b2',
        desc: '剔退市/低成交额/金融板块' },
      { key: 'scored', label: '可评分', value: f.scored, color: '#2563eb',
        desc: '有日 K 缓存、K线数≥30' },
      { key: 'buy', label: '超跌≥20%', value: f.buy_points, color: '#7c3aed',
        desc: '近10日自高点回撤20%-45%' },
      { key: 'stab', label: '缩量止跌', value: f.stab ?? f.buy_points, color: '#a855f7',
        desc: '缩量+止跌形态(已剔除放量下杀的接飞刀)' },
      { key: 'selected', label: '反弹可控', value: f.selected ?? f.stab, color: '#d97706',
        desc: '剔除距低点已反弹超8%者(追高风险)' },
      { key: 'final', label: '入选排序', value: f.recommended ?? (data.value?.picks?.length || 0),
        color: '#dc2626', desc: '入场点已到优先·回撤深/缩量彻底在前' },
    ]
  } else if (isAmbush.value) {
    // 低吸埋伏：纯规则化漏斗（不走 AI）
    raw = [
      { key: 'market', label: '全市场', value: f.market_total, color: '#64748b',
        desc: '快照全部 A 股' },
      { key: 'filter', label: '流动性过滤', value: f.after_filter, color: '#0891b2',
        desc: '剔退市/低成交额/金融板块（保留老登股）' },
      { key: 'scored', label: '可评分', value: f.scored, color: '#2563eb',
        desc: '有日 K 缓存、K线数≥125' },
      { key: 'gene', label: '大阳基因', value: f.gene, color: '#7c3aed',
        desc: '近3个月内出现过≥3次单日涨幅≥8%的大阳' },
      { key: 'shape', label: '横盘/回吐', value: f.shape ?? f.gene, color: '#a855f7',
        desc: '近10日最高最低差≤10%窄幅箱体 或 涨幅已回吐≥80%' },
      { key: 'position', label: '低位未爆涨', value: f.position ?? f.shape, color: '#2563eb',
        desc: '距一年最低≤50% 且 半年最高价≤现价2倍 且 近半年无翻倍主升' },
      { key: 'selected', label: '可埋伏', value: f.selected ?? f.position, color: '#d97706',
        desc: '剔除已启动者(今日涨幅≥6%/涨停/放量异动)' },
      { key: 'final', label: '入选排序', value: f.recommended ?? (data.value?.picks?.length || 0),
        color: '#dc2626', desc: '低吸点已到优先·基因强/名字好听在前' },
    ]
  } else {
    raw = [
      { key: 'market', label: '全市场', value: f.market_total, color: '#64748b',
        desc: '快照全部 A 股' },
      { key: 'filter', label: '流动性过滤', value: f.after_filter, color: '#0891b2',
        desc: '剔退市/低成交额/保险银行证券/老登行业（保留 ST/涨停）' },
      { key: 'scored', label: '可评分', value: f.scored, color: '#2563eb',
        desc: '有 K 线缓存、能算指标' },
      { key: 'buy', label: '动能买点', value: f.buy_points, color: '#7c3aed',
        desc: '近期首次触发买点' },
      { key: 'selected', label: '交给 AI', value: f.selected, color: '#d97706',
        desc: '全部买点交给 AI 评选' },
      { key: 'final', label: 'AI 产出排序', value: f.recommended ?? (data.value?.picks?.length || 0),
        color: '#dc2626', desc: 'AI 精选并按优先级排序（不设上限）' },
    ]
  }
  const max = Math.max(...raw.map(s => s.value || 0), 1)
  return raw.map((s, i) => {
    const prev = i > 0 ? raw[i - 1].value : null
    const drop = (prev != null && s.value != null && prev >= s.value) ? prev - s.value : null
    // 对数刻度让 5000→30 这种悬殊差也能看清每级（线性会把后几级压成一条线）
    const barPct = Math.max(6, Math.round(Math.log10((s.value || 0) + 1) / Math.log10(max + 1) * 100))
    return { ...s, drop, barPct }
  })
})

let lastLoadAt = 0  // addsig 静默轮询节流用

async function load(dateKey) {
  loading.value = true; error.value = ''
  try {
    const url = dateKey
      ? `/api/ai-picks/history-date/${dateKey}`
      : `/api/ai-picks/daily?strategy=${strategy.value}`
    const res = await axios.get(url)
    data.value = res.data
    lastLoadAt = Date.now()
    page.value = 1
    _restoreAllPrefs()         // 回填该账户上次各维度(行业/板块/概念/首日)的筛选习惯
    // 历史项可能属于另一策略：同步当前策略到返回值，使 Tab 高亮一致
    if (res.data.strategy) strategy.value = res.data.strategy
    // 记录当前键：历史项点进来用传入的 key，最新一次用返回里的 date_slot 组合
    activeKey.value = dateKey || (res.data.slot ? `${res.data.date}_${res.data.slot}` : res.data.date)
  } catch (e) {
    error.value = e.response?.data?.detail || '加载失败，请稍后重试'
  } finally {
    loading.value = false
  }
}

// 切换策略：加载该策略当天最新一份 + 该策略历史
async function switchStrategy(key) {
  if (key === strategy.value || loading.value) return
  strategy.value = key
  await Promise.all([load(), loadHistory(), fetchWinrate()])
  startPoll()
}

// ── 静默轮询：超短量价=竞价窗口内每30s；补仓信号=对齐后台 2min（warming 15s）──
let pollTimer = null
function stopPoll() { if (pollTimer) { clearInterval(pollTimer); pollTimer = null } }
function startPoll() {
  stopPoll()
  if (!isUltra.value && !isAddSig.value) return
  pollTimer = setInterval(() => {
    if (loading.value || showHistory.value) return
    if (isUltra.value) {
      if (ultraLive.value) load()
    } else if (isAddSig.value) {
      const warming = !data.value || data.value.warming
      if (Date.now() - lastLoadAt >= (warming ? 15000 : 120000)) load()
    }
  }, 15000)
}

async function loadDate(dateKey) {
  await load(dateKey)
  showHistory.value = false
}

async function loadHistory() {
  try {
    const res = await axios.get(`/api/ai-picks/history?strategy=${strategy.value}`)
    history.value = res.data.history || []
  } catch {}
}

// 信心条用蓝→灰梯度：红绿留给涨跌语义（与首页 confColor 一致）
function confidenceColor(v) {
  if (v >= 80) return '#1d4ed8'
  if (v >= 60) return '#2563eb'
  if (v >= 40) return '#d97706'
  return '#94a3b8'
}

const STATE_CN = { buy: '买点', hold: '持有', reduce: '减仓', sell: '卖点' }
const DIR_CN = { accelerating: '加速↑', rising: '上行↑', flat: '走平', falling: '下行↓' }
function stateLabel(s) { return STATE_CN[s] || s || '持有' }
function dirLabel(d) { return DIR_CN[d] || d }
// 动量状态文案（卡片/列表共用）：规则化策略用后端 status_label，动能类用本地映射
function momoStatus(p) {
  const m = p?.momentum
  if (!m) return ''
  return (isProbe.value || isDip.value || isAmbush.value || isAddSig.value)
    ? (m.status_label || stateLabel(m.state))
    : stateLabel(m.state)
}
// 动量分 chip 前缀随策略命名（量价/试盘/超跌/埋伏/动能）
const scoreLabel = computed(() => isUltra.value ? '量价' : isProbe.value ? '试盘' : isDip.value ? '超跌' : isAmbush.value ? '埋伏' : '动能')

// 四维动能：把后端 dimensions 对象整理成卡片用的数组（含正负配色）
const DIM_META = [
  { key: 'self_history', name: '自身史' },
  { key: 'mom_vs_price', name: '与价' },
  { key: 'vs_market', name: '大盘' },
  { key: 'reverse', name: '反向' },
]
function dimList(dims) {
  if (!dims) return []
  return DIM_META.map(({ key, name }) => {
    const d = dims[key] || {}
    const score = d.score
    // 维度3 用实际基准名（所属行业/大盘）当 chip 标题，比固定写「大盘」更准
    if (key === 'vs_market' && d.benchmark) name = d.benchmark
    // 反向维度是「压力」(0~100，越高越偏空)；其余是有向分(-100~100，正为多)
    let cls = 'dim-neutral'
    if (key === 'reverse') {
      cls = score >= 55 ? 'dim-bad' : score >= 25 ? 'dim-warn' : 'dim-good'
    } else if (score != null) {
      cls = score >= 12 ? 'dim-good' : score <= -12 ? 'dim-bad' : 'dim-neutral'
    }
    const scoreText = score == null ? ''
      : key === 'reverse' ? ` ${Math.round(score)}`
      : ` ${score > 0 ? '+' : ''}${Math.round(score)}`
    return { key, name, label: d.label || '—', desc: d.desc || '', score, scoreText, cls }
  })
}

// 资金四维金额格式化(元 -> 万/亿),用于 pick-card 资金流向块
function fmtCap(v) {
  if (v == null) return '-'
  const a = Math.abs(v)
  if (a >= 1e8) return (v / 1e8).toFixed(2) + '亿'
  if (a >= 1e4) return (v / 1e4).toFixed(1) + '万'
  if (a > 0) return v.toFixed(0)
  return '0'
}
function fmtNet(v) {
  if (v == null) return '-'
  return (v > 0 ? '+' : '') + fmtCap(v)
}
function netClass(v) {
  if (v == null || v === 0) return ''
  return v > 0 ? 'cf-up' : 'cf-down'
}

function formatDate(s) {
  if (!s) return ''
  const [y, m, d] = s.split('-')
  return `${y}年${parseInt(m)}月${parseInt(d)}日`
}

function formatTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (isNaN(d.getTime())) return ''
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
}

let clockTimer = null
onMounted(async () => {
  clockTimer = setInterval(() => { clockNow.value = new Date() }, 20000)
  await Promise.all([load(), loadHistory(), fetchWinrate()])
  startPoll()
})
onUnmounted(() => {
  stopPoll()
  if (clockTimer) clearInterval(clockTimer)
})
</script>

<style scoped>
.ai-picks-wrap { padding: 20px 24px; display: flex; flex-direction: column; gap: 16px; min-height: 100%; }

/* Header */
.picks-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.header-left { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.ai-badge { display: flex; align-items: center; gap: 6px; background: var(--accent-dim); color: var(--accent); font-size: 13px; font-weight: 700; padding: 5px 12px; border-radius: 10px; border: 1px solid rgba(37,99,235,0.18); }

/* 策略 Tab */
.strategy-tabs { display: inline-flex; gap: 2px; background: rgba(23, 35, 61, 0.06); border: none; border-radius: 10px; padding: 3px; }
.strat-tab { border: none; background: transparent; color: var(--text-2); font-size: 12.5px; font-weight: 600; padding: 5px 14px; border-radius: 8px; cursor: pointer; transition: all 0.15s; white-space: nowrap; }
.strat-tab:hover:not(:disabled) { color: var(--text-1); }
.strat-tab.active { background: var(--bg-surface); color: var(--text-1); box-shadow: 0 1px 3px rgba(23,35,61,0.14), 0 0 0 1px rgba(23,35,61,0.05); }
.strat-tab:disabled { opacity: 0.6; cursor: default; }
.header-right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.header-meta { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--text-3); flex-wrap: wrap; }
.meta-sep { color: var(--border); }
.meta-slot { font-size: 11px; font-weight: 600; color: #7c3aed; background: rgba(124,58,237,0.12); padding: 1px 8px; border-radius: 10px; }
.meta-cap { font-size: 11px; color: var(--text-3); background: var(--bg-hover); padding: 1px 8px; border-radius: 10px; }

/* ── 选股漏斗 ─────────────────────────────────────────── */
.funnel-card { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 14px 16px; }
.funnel-head { display: flex; align-items: baseline; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }
.funnel-title { font-size: 13px; font-weight: 700; color: var(--text-1); }
.funnel-sub { font-size: 11px; color: var(--text-3); }
.funnel-flow { display: flex; align-items: stretch; gap: 0; flex-wrap: nowrap; overflow-x: auto; -webkit-overflow-scrolling: touch; }
.fn-stage { position: relative; flex: 1 1 0; min-width: 92px; display: flex; flex-direction: column; padding: 8px 10px 22px; border-radius: var(--radius-md); background: var(--bg-base); }
.fn-stage.fn-final { background: rgba(220,38,38,0.06); border: 1px solid rgba(220,38,38,0.25); }
.fn-bar { height: 4px; border-radius: 2px; margin-bottom: 8px; transition: width 0.4s; }
.fn-stage-body { display: flex; flex-direction: column; gap: 2px; }
.fn-val { font-size: 19px; font-weight: 800; font-family: var(--font-mono); color: var(--text-1); line-height: 1; }
.fn-unit { font-size: 11px; font-weight: 500; color: var(--text-3); margin-left: 2px; }
.fn-lbl { font-size: 12px; font-weight: 600; color: var(--text-2); }
.fn-desc { font-size: 10px; color: var(--text-3); line-height: 1.4; }
.fn-drop { position: absolute; bottom: 6px; left: 10px; font-size: 9.5px; color: var(--success); font-family: var(--font-mono); }
.fn-arrow { display: flex; align-items: center; padding: 0 2px; font-size: 20px; color: var(--text-3); font-weight: 700; flex-shrink: 0; }

@media (max-width: 768px) {
  .funnel-flow { gap: 0; }
  .fn-stage { min-width: 100px; }
}

/* 超短量价说明横幅 */
.ultra-banner { display: flex; align-items: flex-start; gap: 10px; background: rgba(220,38,38,0.06); border: 1px solid rgba(220,38,38,0.25); border-radius: var(--radius-lg); padding: 12px 16px; font-size: 12.5px; line-height: 1.6; color: var(--text-2); }
.ultra-banner strong { color: var(--danger); margin-right: 4px; }
.ultra-banner b { color: var(--text-1); }
.ultra-dot { width: 9px; height: 9px; border-radius: 50%; background: var(--text-3); flex-shrink: 0; margin-top: 5px; }
.ultra-dot.live { background: var(--success); box-shadow: 0 0 0 0 rgba(22,163,74,0.5); animation: ultra-pulse 1.6s infinite; }
@keyframes ultra-pulse { 0% { box-shadow: 0 0 0 0 rgba(22,163,74,0.45); } 70% { box-shadow: 0 0 0 7px rgba(22,163,74,0); } 100% { box-shadow: 0 0 0 0 rgba(22,163,74,0); } }

/* 试盘线说明横幅 */
.probe-banner { display: flex; align-items: flex-start; gap: 10px; background: rgba(124,58,237,0.06); border: 1px solid rgba(124,58,237,0.25); border-radius: var(--radius-lg); padding: 12px 16px; font-size: 12.5px; line-height: 1.6; color: var(--text-2); }
.probe-banner strong { color: #7c3aed; margin-right: 4px; }
.probe-banner b { color: var(--danger); }
.probe-dot { width: 9px; height: 9px; border-radius: 50%; background: #7c3aed; flex-shrink: 0; margin-top: 5px; }
/* 大跌抄底横幅：复用 probe-banner 结构，主色换成琥珀(超跌警示) */
.dip-banner { background: rgba(217,119,6,0.06); border-color: rgba(217,119,6,0.28); }
.dip-banner strong { color: var(--warning); }
.dip-banner .probe-dot { background: var(--warning); }
/* 低吸埋伏横幅：复用 probe-banner 结构，主色换成翠绿(蓄势待发) */
.ambush-banner { background: rgba(5,150,105,0.06); border-color: rgba(5,150,105,0.3); }
.ambush-banner strong { color: #059669; margin-right: 4px; }
.ambush-banner .probe-dot { background: #059669; }

/* 试盘点·入场状态条 */
.probe-entry { display: flex; flex-direction: column; gap: 4px; padding: 8px 10px; border-radius: var(--radius-sm); border: 1px solid var(--border); background: var(--bg-hover); }
.pe-badge { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; font-weight: 700; width: fit-content; }
.pe-note { font-size: 11px; color: var(--text-3); line-height: 1.5; }
/* 入场点已到=绿(可进)、临近=蓝、今日试盘=紫、等待=灰、破位=红 */
.probe-entry.pe-ready { background: rgba(22,163,74,0.1); border-color: rgba(22,163,74,0.4); }
.probe-entry.pe-ready .pe-badge { color: var(--success); }
.probe-entry.pe-near { background: rgba(37,99,235,0.08); border-color: rgba(37,99,235,0.35); }
.probe-entry.pe-near .pe-badge { color: var(--accent); }
.probe-entry.pe-today { background: rgba(124,58,237,0.08); border-color: rgba(124,58,237,0.3); }
.probe-entry.pe-today .pe-badge { color: #7c3aed; }
.probe-entry.pe-watch .pe-badge { color: var(--text-2); }
.probe-entry.pe-failed { background: rgba(239,68,68,0.08); border-color: rgba(239,68,68,0.35); }
.probe-entry.pe-failed .pe-badge { color: var(--danger); }

/* 今日无明确买点横幅 */
.no-buy-banner { display: flex; align-items: flex-start; gap: 10px; background: rgba(245,158,11,0.08); border: 1px solid rgba(245,158,11,0.3); border-radius: var(--radius-lg); padding: 12px 16px; font-size: 12.5px; line-height: 1.6; color: var(--text-2); }
.no-buy-banner svg { color: var(--warning); flex-shrink: 0; margin-top: 2px; }
.no-buy-banner strong { color: #b45309; }

/* 观察标的角标 + 卡片样式 */
.observe-badge { font-size: 10px; font-weight: 700; color: var(--warning); background: rgba(245,158,11,0.15); padding: 2px 7px; border-radius: 10px; white-space: nowrap; }
.first-buy-badge { font-size: 10px; font-weight: 700; color: var(--accent); background: rgba(37,99,235,0.15); padding: 2px 7px; border-radius: 10px; white-space: nowrap; }
.pick-card.is-observe { border-style: dashed; border-color: rgba(245,158,11,0.4); }
.pick-card.is-observe:hover { border-color: var(--warning); }

.h-slot { font-size: 10px; color: #7c3aed; background: rgba(124,58,237,0.1); padding: 1px 6px; border-radius: 8px; white-space: nowrap; }
.h-strat { font-size: 10px; color: var(--cyan); background: rgba(8,145,178,0.1); padding: 1px 6px; border-radius: 8px; white-space: nowrap; }
.h-noteg { font-size: 10px; color: var(--warning); background: rgba(245,158,11,0.12); padding: 1px 6px; border-radius: 8px; white-space: nowrap; }

/* Buttons */
.btn-history { display: flex; align-items: center; gap: 5px; padding: 6px 12px; border-radius: var(--radius-md); border: 1px solid var(--border); background: var(--bg-surface); color: var(--text-2); font-size: 12px; cursor: pointer; }
.btn-history:hover, .btn-history.active { border-color: var(--accent); color: var(--accent); }
.btn-refresh { display: flex; align-items: center; gap: 5px; padding: 6px 14px; border-radius: var(--radius-md); border: none; background: var(--accent); color: #fff; font-size: 12px; font-weight: 500; cursor: pointer; }
.btn-refresh:disabled { opacity: 0.5; cursor: default; }

/* History panel */
.history-panel { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 14px 16px; }
.history-title { font-size: 12px; font-weight: 600; color: var(--text-2); margin-bottom: 10px; }
.history-empty { font-size: 12px; color: var(--text-3); }
.history-list { display: flex; flex-direction: column; gap: 4px; }
.history-item { display: flex; align-items: center; gap: 10px; padding: 7px 10px; border-radius: var(--radius-md); cursor: pointer; font-size: 12px; }
.history-item:hover { background: var(--bg-hover); }
.history-item.active { background: var(--accent-dim); }
.h-date { color: var(--text-1); font-weight: 500; white-space: nowrap; }
.h-count { color: var(--accent); font-weight: 600; white-space: nowrap; }
.h-summary { color: var(--text-3); flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* States */
.state-card { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px; padding: 60px 24px; background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-lg); }
.state-text { font-size: 14px; color: var(--text-1); font-weight: 500; }
.state-sub { font-size: 12px; color: var(--text-3); }
@keyframes ring { to { transform: rotate(360deg); } }
.loading-ring { width: 36px; height: 36px; border: 3px solid var(--border); border-top-color: var(--accent); border-radius: 50%; animation: ring 0.8s linear infinite; }

/* Market summary */
.market-summary { display: flex; align-items: flex-start; gap: 10px; background: var(--bg-base); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 14px 16px; color: var(--text-2); }
.summary-icon { margin-top: 1px; flex-shrink: 0; }
.summary-text { font-size: 13px; line-height: 1.6; }

.op-strategy { display: flex; align-items: center; gap: 8px; background: rgba(245,158,11,0.08); border: 1px solid rgba(245,158,11,0.2); border-radius: var(--radius-md); padding: 8px 14px; }
.op-label { font-size: 11px; font-weight: 700; color: var(--warning); white-space: nowrap; }
.op-text { font-size: 12px; color: var(--text-1); }

/* 该策略多周期胜率条 */
.winrate-strip { display: flex; align-items: center; gap: 12px; background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 10px 14px; flex-wrap: wrap; }
.wr-title { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; font-weight: 700; color: var(--text-2); white-space: nowrap; flex-shrink: 0; }
.wr-cells { display: flex; gap: 8px; flex: 1; min-width: 0; }
.wr-cell { flex: 1; min-width: 78px; background: var(--bg-base); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 6px 8px; text-align: center; }
.wr-h { font-size: 10px; color: var(--text-3); font-weight: 600; }
.wr-rate { font-size: 18px; font-weight: 800; font-family: var(--font-mono); line-height: 1.15; }
.wr-avg { font-size: 11px; font-weight: 600; font-family: var(--font-mono); }
.wr-avg.up { color: var(--up); }
.wr-avg.down { color: var(--down); }
.wr-n { font-size: 9.5px; color: var(--text-3); }
.wr-hint { font-size: 10.5px; color: var(--text-3); white-space: nowrap; }

/* 分板块筛选 */
.sector-filter { display: flex; flex-direction: column; gap: 8px; }
.sf-row { display: flex; align-items: flex-start; gap: 8px; }
.sf-row .sf-label { margin-top: 5px; }
.sf-row .sf-chips { flex: 1; min-width: 0; max-height: 96px; overflow-y: auto; padding: 1px; }
.sf-chips { display: flex; flex-wrap: wrap; gap: 6px; flex: 1; min-width: 0; max-height: 96px; overflow-y: auto; padding: 1px; }
.sf-chip { border: 1px solid var(--border); background: var(--bg-surface); color: var(--text-2); font-size: 12px; font-weight: 500; padding: 4px 11px; border-radius: 14px; cursor: pointer; white-space: nowrap; transition: all 0.12s; }
.sf-chip:hover { border-color: var(--accent); color: var(--text-1); }
.sf-chip.active { background: var(--accent); border-color: var(--accent); color: #fff; }
.sf-dim { display: inline-flex; gap: 2px; background: var(--bg-base); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 2px; flex-shrink: 0; }
.sf-dim-btn { border: none; background: transparent; color: var(--text-3); font-size: 12px; font-weight: 600; padding: 4px 12px; border-radius: calc(var(--radius-md) - 2px); cursor: pointer; transition: all 0.12s; }
.sf-dim-btn.active { background: var(--accent); color: #fff; }
.sf-dim-btn:disabled { opacity: 0.4; cursor: default; }
.sf-label { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; font-weight: 600; color: var(--text-3); white-space: nowrap; flex-shrink: 0; }
.sf-count { font-size: 11px; color: var(--text-3); white-space: nowrap; margin-left: auto; flex-shrink: 0; }

/* Picks grid */
.picks-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 14px; }

.pick-card { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 16px; display: flex; flex-direction: column; gap: 10px; transition: border-color 0.15s; }
.pick-card:hover { border-color: var(--accent); }

.card-head { display: flex; align-items: flex-start; gap: 10px; }
.card-rank { font-size: 11px; font-weight: 700; color: var(--text-3); background: var(--bg-hover); padding: 2px 7px; border-radius: 10px; white-space: nowrap; }
.card-stock { flex: 1; }
.stock-name { display: block; font-size: 14px; font-weight: 700; color: var(--text-1); text-decoration: none; }
.stock-name:hover { color: var(--accent); }
.stock-code { font-size: 11px; color: var(--text-3); margin-top: 2px; font-family: var(--font-mono); }
.card-tags { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }
.tag-sector { font-size: 10px; color: var(--text-3); background: var(--bg-hover); padding: 2px 6px; border-radius: 6px; }
.tag-risk { font-size: 10px; padding: 2px 7px; border-radius: 10px; font-weight: 600; }
.risk-低 .tag-risk.risk-低, .tag-risk.risk-低 { background: rgba(34,197,94,0.15); color: var(--success); }
.risk-中 .tag-risk.risk-中, .tag-risk.risk-中 { background: rgba(245,158,11,0.15); color: #b45309; }
.risk-高 .tag-risk.risk-高, .tag-risk.risk-高 { background: rgba(239,68,68,0.15); color: var(--danger); }

.card-price { display: flex; align-items: center; gap: 8px; }
.price-val { font-size: 18px; font-weight: 700; color: var(--text-1); }
.price-change { font-size: 13px; font-weight: 600; }
.price-change.up { color: var(--up); }
.price-change.down { color: var(--down); }
.price-meta { margin-left: auto; display: flex; gap: 6px; font-size: 11px; color: var(--text-3); }

.card-chart { background: var(--bg-base); border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 4px; display: flex; align-items: center; justify-content: center; min-height: 52px; }
.chart-placeholder { font-size: 11px; color: var(--text-3); }

.card-reason { font-size: 12px; color: var(--text-2); line-height: 1.6; }

/* 概念逻辑：行业 + 最相关概念标签 + 3 句话基本面逻辑 */
.card-concept { border-left: 2px solid var(--accent-dim); padding: 6px 0 6px 9px; display: flex; flex-direction: column; gap: 5px; }
.concept-tags { display: flex; flex-wrap: wrap; gap: 5px; }
.ct-ind { font-size: 10px; padding: 2px 8px; border-radius: 10px; font-weight: 600; color: var(--accent); background: var(--accent-dim); }
.ct-concept { font-size: 10px; padding: 2px 8px; border-radius: 10px; color: var(--text-2); background: var(--bg-hover); border: 1px solid var(--border); }
.concept-logic { font-size: 12px; color: var(--text-2); line-height: 1.65; white-space: pre-line; }

.card-signals { display: flex; flex-wrap: wrap; gap: 5px; }
.signal-tag { font-size: 10px; padding: 2px 7px; background: var(--accent-dim); color: var(--accent); border-radius: 10px; }

/* 补仓信号：近30日历史信号 chips（样式迁自 AddSignalPanel） */
.card-hist { display: flex; align-items: flex-start; gap: 8px; }
.hist-title { font-size: 10px; color: var(--text-3); white-space: nowrap; padding-top: 2px; }
.hist-chips { display: flex; flex-wrap: wrap; gap: 4px; }
.hist-chip {
  font-size: 11px; font-family: var(--font-mono); padding: 1px 7px; border-radius: 999px;
  color: var(--text-2); background: var(--bg-elevated); border: 1px solid var(--border);
}
.hist-chip.fresh { color: #fff; background: var(--up); border-color: var(--up); }

/* 历史信号逐日涨幅（全策略）：D1..D5 平均日涨幅，红涨绿跌；样本=本策略历史推荐过该股 */
.card-hist5 { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.hist5-n { font-size: 10px; color: var(--text-3); white-space: nowrap; }
.hist5-chip.h5-up { color: var(--up); border-color: rgba(220,38,38,.4); background: rgba(220,38,38,.08); }
.hist5-chip.h5-down { color: var(--down); border-color: rgba(22,163,74,.4); background: rgba(22,163,74,.08); }
.pr-hist5 { display: flex; flex-wrap: wrap; gap: 3px; flex-shrink: 0; }

.card-momentum { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
.momo-chip { font-size: 10px; padding: 2px 8px; border-radius: 10px; font-weight: 600; border: 1px solid var(--border); color: var(--text-2); background: var(--bg-hover); }
.momo-score { color: var(--amber); border-color: rgba(217,119,6,.35); background: rgba(217,119,6,.1); }
/* 买卖状态：买=蓝、卖/减=金、持有=灰，与个股详情页 st-* 一致（红绿留给涨跌） */
.momo-state-buy { color: var(--accent); border-color: rgba(37,99,235,.35); background: rgba(37,99,235,.1); }
.momo-state-hold { color: var(--text-2); border-color: var(--border); background: var(--bg-hover); }
.momo-state-reduce { color: var(--warning); border-color: rgba(217,119,6,.35); background: rgba(217,119,6,.1); }
.momo-state-sell { color: var(--warning); border-color: rgba(217,119,6,.45); background: rgba(217,119,6,.14); }
.momo-dir, .momo-rr { color: var(--text-3); }
.momo-stage { color: var(--cyan); border-color: rgba(8,145,178,.35); background: rgba(8,145,178,.1); }
.momo-cross { color: var(--success); border-color: rgba(22,163,74,.4); background: rgba(22,163,74,.12); font-weight: 700; }
.momo-fail { color: var(--danger); border-color: rgba(239,68,68,.45); background: rgba(239,68,68,.12); font-weight: 700; }
.momo-name { color: #059669; border-color: rgba(5,150,105,.4); background: rgba(5,150,105,.1); font-weight: 700; }

/* 四维动能：自身史 / 与价 / 大盘 / 反向，正多负空配色（红绿留给涨跌，多用蓝、空用金/红） */
.card-dims { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
.dims-title { font-size: 10px; color: var(--text-3); font-weight: 600; margin-right: 2px; }
.dim-chip { font-size: 10px; padding: 2px 7px; border-radius: 9px; border: 1px solid var(--border); color: var(--text-2); background: var(--bg-hover); display: inline-flex; align-items: center; gap: 3px; }
.dim-chip b { font-weight: 700; }
.dim-chip i { font-style: normal; opacity: .7; font-size: 9px; }
.dim-good { color: var(--accent); border-color: rgba(37,99,235,.3); background: rgba(37,99,235,.08); }
.dim-warn { color: var(--warning); border-color: rgba(217,119,6,.32); background: rgba(217,119,6,.09); }
.dim-bad { color: var(--danger); border-color: rgba(239,68,68,.38); background: rgba(239,68,68,.1); }
.dim-neutral { color: var(--text-3); }

/* 资金四维:暗盘/明盘 流入流出(momentum/probe pick-card),红流入绿流出 */
.card-capflow { background: var(--bg-base); border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 8px 10px; display: flex; flex-direction: column; gap: 6px; }
.cf-head { display: flex; align-items: center; gap: 6px; }
.cf-title { font-size: 11px; font-weight: 700; color: var(--text-2); }
.cf-tag { font-size: 9.5px; padding: 1px 6px; border-radius: 8px; background: var(--bg-hover); color: var(--text-3); }
.cf-tag.cf-level { font-weight: 600; }
.cfl-高 { color: var(--danger); background: rgba(239,68,68,.12); }
.cfl-中 { color: var(--warning); background: rgba(217,119,6,.12); }
.cfl-低 { color: var(--text-3); background: var(--bg-hover); }
.cf-msg { font-size: 11px; color: var(--text-2); line-height: 1.5; }
.cf-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; }
.cf-cell { padding: 4px 6px; border-radius: 6px; background: var(--bg-hover); border-left: 2px solid transparent; }
.cf-cell.cf-in { border-left-color: var(--up); }
.cf-cell.cf-out { border-left-color: var(--down); }
.cf-lbl { font-size: 9.5px; color: var(--text-3); }
.cf-val { font-size: 12px; font-weight: 700; font-family: var(--font-mono); color: var(--text-1); }
.cf-net-row { display: flex; gap: 14px; font-size: 11px; color: var(--text-3); }
.cf-net b { font-family: var(--font-mono); font-weight: 700; }
.cf-up { color: var(--up); }
.cf-down { color: var(--down); }

.card-price-levels { display: flex; gap: 8px; }
.pl-item { flex: 1; background: var(--bg-hover); border-radius: var(--radius-sm); padding: 6px 8px; text-align: center; }
.pl-lbl { font-size: 10px; color: var(--text-3); margin-bottom: 2px; }
.pl-val { font-size: 13px; font-weight: 700; }
/* 目标=红(涨)、止损=绿(跌)，与卡片底部 target-up/down 及全站语义一致 */
.pl-buy .pl-val { color: var(--accent); }
.pl-warn .pl-val { color: var(--warning); }
.pl-stop .pl-val { color: var(--down); }
.pl-target .pl-val { color: var(--up); }

.card-checklist { background: var(--bg-hover); border-radius: var(--radius-sm); padding: 8px 10px; }
.checklist-title { font-size: 10px; color: var(--text-3); font-weight: 600; margin-bottom: 5px; }
.checklist-item { display: flex; align-items: center; gap: 5px; font-size: 11px; color: var(--text-2); margin-top: 3px; }

.card-targets { display: flex; align-items: center; gap: 6px; }
.target-item { display: flex; align-items: center; gap: 4px; font-size: 11px; }
.target-up { color: var(--up); }
.target-down { color: var(--down); }
.target-period { color: var(--text-3); }
.target-sep { width: 1px; height: 12px; background: var(--border); }

.card-confidence { display: flex; flex-direction: column; gap: 4px; }
.conf-label { display: flex; justify-content: space-between; font-size: 11px; color: var(--text-3); }
.conf-val { font-weight: 600; color: var(--text-1); }
.conf-bar { height: 4px; background: var(--bg-hover); border-radius: 2px; overflow: hidden; }
.conf-fill { height: 100%; border-radius: 2px; transition: width 0.4s; }

.card-actions { display: flex; gap: 6px; margin-top: 2px; }
.act-btn { flex: 1; display: flex; align-items: center; justify-content: center; gap: 4px; padding: 5px 8px; border-radius: var(--radius-sm); font-size: 11px; font-weight: 500; text-decoration: none; border: 1px solid var(--border); color: var(--text-2); background: var(--bg-hover); transition: all 0.12s; }
.act-btn:hover { border-color: var(--accent); color: var(--accent); }

/* 分页 */
.picks-pagination { display: flex; align-items: center; justify-content: center; gap: 6px; flex-wrap: wrap; padding: 6px 0; }
.pg-btn, .pg-num { display: flex; align-items: center; justify-content: center; min-width: 30px; height: 30px; padding: 0 8px; border: 1px solid var(--border); background: var(--bg-surface); color: var(--text-2); border-radius: var(--radius-md); cursor: pointer; font-size: 12px; transition: all 0.12s; }
.pg-btn:disabled { opacity: 0.4; cursor: default; }
.pg-btn:hover:not(:disabled), .pg-num:hover { border-color: var(--accent); color: var(--accent); }
.pg-num.active { background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 600; }
.pg-info { font-size: 11px; color: var(--text-3); margin-left: 8px; font-family: var(--font-mono); }

.disclaimer { font-size: 11px; color: var(--text-3); text-align: center; padding: 4px; }

/* ── 展示形式切换（卡片/列表）───────────────────────────── */
.view-toggle { display: inline-flex; gap: 2px; background: rgba(23, 35, 61, 0.06); border: none; border-radius: 8px; padding: 2px; }
.view-toggle button { display: flex; align-items: center; justify-content: center; width: 32px; height: 28px; border: none; background: transparent; color: var(--text-3); border-radius: calc(var(--radius-md) - 2px); cursor: pointer; transition: all 0.15s; }
.view-toggle button:hover { color: var(--text-1); }
.view-toggle button.active { background: var(--accent); color: #fff; }

/* ── 列表视图：紧凑单行（与卡片视图共用卡片风险色/徽标/momo-chip）── */
.picks-list { display: flex; flex-direction: column; gap: 8px; }
.pick-row { display: flex; align-items: center; gap: 14px; background: var(--bg-surface); border: 1px solid var(--border); border-left-width: 3px; border-radius: var(--radius-lg); padding: 10px 14px; transition: border-color 0.15s; }
.pick-row:hover { border-color: var(--accent); }
.pick-row.is-observe { border-style: dashed; border-color: rgba(245,158,11,0.4); }
.pick-row.is-observe:hover { border-color: var(--warning); }
/* 左缘色随风险档（低=绿/中=琥珀/高=红） */
.pick-row.risk-低 { border-left-color: var(--success); }
.pick-row.risk-中 { border-left-color: rgba(245,158,11,0.55); }
.pick-row.risk-高 { border-left-color: var(--danger); }
.pr-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.pr-name-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.pr-code { font-size: 11px; color: var(--text-3); font-family: var(--font-mono); }
.pr-reason { font-size: 11.5px; color: var(--text-3); line-height: 1.5; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pr-price { display: flex; flex-direction: column; align-items: flex-end; gap: 1px; white-space: nowrap; flex-shrink: 0; }
.pr-price .price-val { font-size: 15px; }
.pr-momo { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; justify-content: flex-end; max-width: 300px; flex-shrink: 0; }
.pr-levels { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
.pl-mini { font-size: 11px; font-family: var(--font-mono); font-weight: 600; padding: 2px 8px; border-radius: 8px; background: var(--bg-hover); white-space: nowrap; }
/* 买=蓝 / 黄牌=琥珀 / 损=绿(跌) / 标=红(涨)，与卡片价阶语义一致 */
.pl-mini.buy { color: var(--accent); }
.pl-mini.warn { color: var(--warning); }
.pl-mini.stop { color: var(--down); }
.pl-mini.target { color: var(--up); }

/* 入场状态行内徽标（列表视图，配色同卡片 pe-* 语义） */
.pe-inline { font-size: 10px; font-weight: 700; padding: 2px 7px; border-radius: 10px; white-space: nowrap; }
.pei-ready { color: var(--success); background: rgba(22,163,74,0.12); }
.pei-near { color: var(--accent); background: rgba(37,99,235,0.12); }
.pei-today { color: #7c3aed; background: rgba(124,58,237,0.12); }
.pei-watch { color: var(--text-2); background: var(--bg-hover); }
.pei-failed { color: var(--danger); background: rgba(239,68,68,0.12); }

/* ── 移动端适配 ─────────────────────────────────────────── */
@media (max-width: 768px) {
  .ai-picks-wrap { padding: 12px; gap: 12px; }

  /* 头部：策略 tabs 独占一行、可横向滑动 */
  .picks-header { flex-direction: column; align-items: flex-start; gap: 10px; }
  .header-left { flex-direction: column; align-items: flex-start; gap: 8px; width: 100%; }
  .strategy-tabs { overflow-x: auto; -webkit-overflow-scrolling: touch; align-self: stretch; }
  .strat-tab { flex-shrink: 0; }
  .header-right { width: 100%; }
  .btn-history, .btn-refresh { flex: 1; justify-content: center; padding: 9px 12px; }

  /* 历史项换行展示，摘要单独成行 */
  .history-item { flex-wrap: wrap; }
  .h-summary { flex-basis: 100%; }

  /* 胜率条：标题独行、四格平铺 */
  .winrate-strip { gap: 8px; }
  .wr-title { width: 100%; }
  .wr-cells { width: 100%; }
  .wr-cell { min-width: 0; padding: 6px 4px; }
  .wr-rate { font-size: 16px; }
  .wr-hint { display: none; }

  /* 板块筛选：维度切换 + 多选标签换行铺满便于触控 */
  .sector-filter { flex-wrap: wrap; }
  .sf-chips { width: 100%; max-height: 132px; }
  .sf-count { display: none; }

  /* 推荐卡单列铺满 */
  .picks-grid { grid-template-columns: 1fr; gap: 12px; }
  .pick-card { padding: 14px; }

  /* 操作按钮加大触控高度 */
  .card-actions { gap: 8px; }
  .act-btn { padding: 9px 8px; min-height: 38px; }

  /* 目标条窄屏换行避免挤压 */
  .card-targets { flex-wrap: wrap; gap: 8px; }
  .header-meta { flex-wrap: wrap; }

  /* 列表视图窄屏：主信息独行，价格/动量/价阶换行铺满 */
  .pick-row { flex-wrap: wrap; gap: 8px 12px; }
  .pr-main { flex-basis: 100%; order: -1; }
  .pr-price { flex-direction: row; align-items: baseline; gap: 8px; }
  .pr-momo { justify-content: flex-start; max-width: none; flex: 1; }
  .pr-levels { flex-wrap: wrap; }
}
</style>
