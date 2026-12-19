<template>
  <div class="quarterly-wrap">

    <!-- ── Header：一级板块「季报分析」+ 二级 Tab ─────────────────────── -->
    <div class="q-header">
      <div class="q-title-row">
        <div class="q-badge">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>
          季报分析 <span class="qf-en">Quarterly</span>
        </div>
        <div class="q-tabs">
          <button
            v-for="t in TABS" :key="t.key"
            :class="['q-tab', { active: tab === t.key }]"
            :disabled="loading"
            @click="switchTab(t.key)"
          >{{ t.label }}</button>
        </div>
      </div>
      <button class="q-refresh" :disabled="busy" @click="refresh">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>
        {{ busy ? '生成中…' : '重新分析' }}
      </button>
    </div>

    <!-- Loading / Error -->
    <div v-if="loading" class="state-card">
      <div class="loading-ring"></div>
      <div class="state-text">正在拉取业绩榜单并分析，请稍候…</div>
      <div class="state-sub">首次生成约需 20-40 秒</div>
    </div>
    <div v-else-if="error" class="state-card error">
      <div class="state-text">{{ error }}</div>
      <button class="q-refresh" @click="load()">重试</button>
    </div>

    <!-- ════════════════ 披露日历 ════════════════ -->
    <template v-if="!loading && !error && tab === 'calendar' && cal">
      <div class="q-meta">
        <span class="meta-period">{{ cal.period_label }}</span>
        <span class="meta-sep">·</span>
        <span>生成于 {{ fmtTime(cal.generated_at) }}</span>
        <span class="meta-sep">·</span>
        <span>共 {{ cal.total }} 家</span>
        <span class="meta-sep">·</span>
        <span>已披露 {{ cal.published_count }}</span>
        <span class="meta-sep">·</span>
        <span>待披露 {{ cal.upcoming_count }}</span>
        <template v-if="cal.today_count">
          <span class="meta-sep">·</span>
          <span class="meta-hot">今日披露 {{ cal.today_count }} 家</span>
        </template>
        <template v-if="cal.overdue_count">
          <span class="meta-sep">·</span>
          <span class="meta-hot">逾期未披露 {{ cal.overdue_count }} 家</span>
        </template>
      </div>

      <div class="q-explain calendar">
        <strong>披露日历 · 找即将公布季报的票，提前埋伏</strong>
        数据来自东方财富<b>预约披露时间表</b>（公司自主预约，随时可能变更）。<b>未披露</b>按<b>预约披露日升序</b>排列——
        越靠前越临近披露；<b>已披露</b>按<b>实际披露日倒序</b>排列。埋伏要点：临近披露且<b>未发业绩预告</b>的标的
        业绩悬念更大（埋伏价值与风险都更高）；已发「预增/扭亏」预告的利好已部分定价，「预减/首亏/续亏」则是排雷标记。
        预约日 ≠ 最终披露日，留意「改期」标记。
      </div>

      <!-- 披露进度 + 未来节奏 -->
      <div class="cal-progress">
        <div class="cp-row">
          <span class="cp-lbl">披露进度</span>
          <div class="cp-bar"><div class="cp-fill" :style="{ width: cpPct + '%' }"></div></div>
          <span class="cp-val">{{ cal.published_count }}/{{ cal.total }}（{{ cpPct }}%）</span>
        </div>
        <div class="cp-stats">
          <span class="cp-chip">今日 {{ cal.today_count || 0 }} 家</span>
          <span class="cp-chip">未来 7 天 {{ cal.next7_count }} 家</span>
          <span class="cp-chip" v-if="cal.overdue_count">逾期 {{ cal.overdue_count }} 家</span>
        </div>
        <div v-if="calRhythm.length" class="cal-rhythm">
          <div class="rhythm-row" v-for="d in calRhythm" :key="d.date">
            <span class="rhythm-date" :class="{ 'is-today': d.date === todayStr, 'is-weekend': isWeekend(d.date) }">{{ calDateLabel(d.date) }}</span>
            <div class="rhythm-bar-wrap">
              <div class="rhythm-bar" :style="{ width: rhythmPct(d.count) + '%' }"></div>
            </div>
            <span class="rhythm-cnt">{{ d.count }} 家</span>
          </div>
        </div>
      </div>

      <!-- 预告专列：机构预测 / 官方预告 单列两个模块（从待披露名单拎出，免得散在几千只里看不到） -->
      <div class="src-mods">
        <div v-if="calInstFc.length" class="src-mod sm-inst">
          <div class="sm-head" @click="instOpen = !instOpen">
            <span class="sm-title">机构预测 · AI 研判</span>
            <span class="sm-cnt">{{ calInstFc.length }} 只</span>
            <span class="sm-desc">多源线索研判、官方预告尚未披露；下方日历同步虚线标注，点击标签看研判说明</span>
            <span class="sm-fold">{{ instOpen ? '收起 ▲' : '展开 ▼' }}</span>
          </div>
          <div v-if="instOpen" class="sm-body">
            <div v-for="s in calInstFc" :key="s.code" class="sm-row">
              <span class="sm-date">{{ calDateLabel(s.date) }}</span>
              <router-link :to="'/stock/' + s.code" class="sm-name" target="_blank" rel="noopener">{{ s.name }}<i>{{ s.code }}</i></router-link>
              <span class="cc-fc" :class="[fcCls(s.forecast_type), 'cc-inst']" @click="onFcClick(s)">{{ s.forecast_type }}·机构</span>
              <span v-if="s.changed" class="cc-chg">改期</span>
            </div>
          </div>
        </div>
        <div v-if="calOfficialFc.length" class="src-mod sm-official">
          <div class="sm-head" @click="officialOpen = !officialOpen">
            <span class="sm-title">官方预告 · 权威数据</span>
            <span class="sm-cnt">{{ calOfficialFc.length }} 只</span>
            <span class="sm-desc">公司已披露业绩预告（东财抓取）；点击标签看预告原文与公告链接</span>
            <span class="sm-fold">{{ officialOpen ? '收起 ▲' : '展开 ▼' }}</span>
          </div>
          <div v-if="officialOpen" class="sm-body sm-scroll">
            <div v-for="s in calOfficialFc" :key="s.code" class="sm-row">
              <span class="sm-date">{{ calDateLabel(s.date) }}</span>
              <router-link :to="'/stock/' + s.code" class="sm-name" target="_blank" rel="noopener">{{ s.name }}<i>{{ s.code }}</i></router-link>
              <span class="cc-fc" :class="fcCls(s.forecast_type)" @click="onFcClick(s)">{{ s.forecast_type }}</span>
              <span v-if="fcRange(s)" class="sm-amp">{{ fcRange(s) }}</span>
              <span v-if="s.changed" class="cc-chg">改期</span>
            </div>
          </div>
        </div>
      </div>

      <!-- 即将披露（按预约日升序） -->
      <div class="grp-head grp-cal-up">
        <span class="grp-title">即将披露 · 按预约日升序</span>
        <span class="grp-cnt">{{ cal.upcoming_count }} 家 · 官方 {{ cal.official_fc_count || 0 }} · 机构 {{ cal.inst_fc_count || 0 }}</span>
        <span class="grp-desc">越靠前越临近披露；实心标签=官方预告，虚线·机构=机构预测（AI 多源研判，待官方确认）</span>
      </div>
      <div class="cal-groups">
        <div v-for="g in upcomingShown" :key="g.date" class="cal-day">
          <div class="cal-day-head">
            <span class="cal-date" :class="{ 'is-past': g.date < todayStr, 'is-today': g.date === todayStr }">{{ calDateLabel(g.date) }}</span>
            <span v-if="g.date < todayStr" class="cal-flag cf-overdue">已逾期</span>
            <span v-else-if="g.date === todayStr" class="cal-flag cf-today">今天</span>
            <span v-else-if="g.date === tomorrowStr" class="cal-flag cf-tomorrow">明天</span>
            <span class="cal-day-cnt">{{ g.items.length }} 家</span>
          </div>
          <div class="cal-stocks">
            <router-link
              v-for="s in g.items.slice(0, 50)" :key="s.code"
              :to="'/stock/' + s.code" class="cal-chip" target="_blank" rel="noopener"
            >
              <b>{{ s.name }}</b>
              <span class="cc-code">{{ s.code }}</span>
              <span v-if="s.forecast_type" class="cc-fc" :class="[fcCls(s.forecast_type), { 'cc-inst': s.forecast_source === '机构预测' }]"
                    :title="s.forecast_source === '官方预告' ? '点击看预告详情与公告原文' : '机构预测（AI 多源研判），点击说明'" @click.stop="onFcClick(s)">{{ s.forecast_type }}{{ s.forecast_source === '机构预测' ? '·机构' : '' }}</span>
              <span v-if="s.changed" class="cc-chg">改期</span>
            </router-link>
            <span v-if="g.items.length > 50" class="cal-more">+ 还有 {{ g.items.length - 50 }} 家</span>
          </div>
        </div>
        <div v-if="upcomingGroups.length > upcomingLimit" class="cal-expand">
          <button class="ref-toggle" @click="upcomingLimit += 15">
            展开更多日期（还有 {{ upcomingGroups.length - upcomingLimit }} 个披露日）
          </button>
        </div>
      </div>

      <!-- 已披露（按实际日倒序） -->
      <div class="grp-head grp-cal-pub">
        <span class="grp-title">已披露 · 最新公布在前</span>
        <span class="grp-cnt">{{ cal.published_count }} 家</span>
        <span class="grp-desc">按实际披露日倒序；可与「净利润断层」联动看公告次日反应</span>
      </div>
      <div class="cal-groups" v-if="cal.published_count">
        <div v-for="g in publishedShown" :key="g.date" class="cal-day">
          <div class="cal-day-head">
            <span class="cal-date">{{ calDateLabel(g.date) }}</span>
            <span class="cal-day-cnt">{{ g.items.length }} 家</span>
          </div>
          <div class="cal-stocks">
            <router-link
              v-for="s in g.items.slice(0, 40)" :key="s.code"
              :to="'/stock/' + s.code" class="cal-chip" target="_blank" rel="noopener"
            >
              <b>{{ s.name }}</b>
              <span class="cc-code">{{ s.code }}</span>
              <span v-if="s.board" class="cc-board">{{ s.board }}</span>
            </router-link>
            <span v-if="g.items.length > 40" class="cal-more">+ 还有 {{ g.items.length - 40 }} 家</span>
          </div>
        </div>
        <div v-if="publishedGroups.length > publishedLimit" class="cal-expand">
          <button class="ref-toggle" @click="publishedLimit += 10">
            展开更多日期（还有 {{ publishedGroups.length - publishedLimit }} 个披露日）
          </button>
        </div>
      </div>
      <div v-else class="empty-card">当季财报暂无公司正式披露（预告可看「季报预增 / 季报预亏」板块）。</div>
    </template>

    <!-- ════════════════ 净利润断层 ════════════════ -->
    <template v-if="!loading && !error && tab === 'jegap' && jegap">
      <div class="q-meta">
        <span class="meta-period">{{ jegap.funnel?.period_label }}</span>
        <span class="meta-sep">·</span>
        <span>生成于 {{ fmtTime(jegap.generated_at) }}</span>
        <span class="meta-sep">·</span>
        <span>{{ jegap.picks?.length || 0 }} 只断层标的</span>
      </div>

      <div class="q-explain jegap">
        <strong>净利润断层 · 业绩超预期 + 向上跳空</strong>
        股票池：<b>全市场</b>（已取消四大行业限制）。选股：当季度业绩（财报/预告）<b>净利润同比 &gt; 20%</b>
        （以增速近似「超分析师预期」），且业绩公告后<b>首个交易日高开 ≥ 3% 并收阳线</b>——
        跳空代表市场对业绩报告的认可程度与情绪。仅分析<b>本季度</b>已披露业绩/预告的标的，并标注<b>单季净利环比</b>。
        回踩缺口下沿不破再跟进，<b>跌破缺口下沿（缺口回补）即断层失效止损。</b>
      </div>

      <!-- 选股漏斗 -->
      <div v-if="jegap.funnel" class="funnel-card">
        <div class="funnel-head">
          <span class="funnel-title">选股漏斗</span>
          <span class="funnel-sub">净利润断层 · 从预增公告逐级筛到最终排序</span>
        </div>
        <div class="funnel-flow">
          <template v-for="(s, i) in jegapStages" :key="s.key">
            <div class="fn-stage" :class="{ 'fn-final': i === jegapStages.length - 1 }">
              <div class="fn-bar" :style="{ width: s.barPct + '%', background: s.color }"></div>
              <div class="fn-stage-body">
                <div class="fn-val">{{ s.value }}<span class="fn-unit">只</span></div>
                <div class="fn-lbl">{{ s.label }}</div>
                <div class="fn-desc">{{ s.desc }}</div>
              </div>
            </div>
            <div v-if="i < jegapStages.length - 1" class="fn-arrow">›</div>
          </template>
        </div>
      </div>

      <div class="q-summary">{{ jegap.market_summary }}</div>
      <div v-if="jegap.operation_strategy" class="q-op">操作思路：{{ jegap.operation_strategy }}</div>

      <div v-if="!jegap.picks?.length" class="empty-card">
        当前无新形成的净利润断层标的（可能当季披露窗已过较久或断层已回补缺口）。
      </div>

      <div v-else class="picks-grid">
        <div v-for="pick in jegap.picks" :key="pick.code" class="pick-card">
          <div class="card-head">
            <div class="card-rank">#{{ pick.rank }}</div>
            <span class="entry-badge" :class="'eb-' + (pick.entry_state || 'buy')">{{ pick.entry_label }}</span>
            <div class="card-stock">
              <router-link :to="'/stock/' + pick.code" class="stock-name" target="_blank" rel="noopener">{{ pick.name }}</router-link>
              <div class="stock-code">{{ pick.code }}</div>
            </div>
            <div class="card-tags">
              <span class="tag-sector" v-if="pick.sector">{{ pick.sector }}</span>
              <span :class="['tag-risk', 'risk-' + (pick.risk_level || '中')]">{{ pick.risk_level || '中' }}险</span>
            </div>
          </div>

          <div class="card-price" v-if="pick.price">
            <span class="price-val">¥{{ pick.price?.toFixed(2) }}</span>
            <span v-if="pick.change_pct != null" :class="['price-change', pick.change_pct >= 0 ? 'up' : 'down']">
              {{ pick.change_pct >= 0 ? '+' : '' }}{{ pick.change_pct?.toFixed(2) }}%
            </span>
            <span v-if="pick.pe" class="price-pe">PE {{ pick.pe?.toFixed(1) }}</span>
          </div>

          <!-- 日线走势小图（本地日K缓存最近60根收盘，intraday=false 按索引等距画收盘折线） -->
          <StockMiniChart
            v-if="pick.kline?.length >= 2"
            :data="pick.kline"
            :intraday="false"
            :width="300"
            :height="56"
            :pre-close="pick.momentum?.prev_close"
            class="card-chart"
          />

          <!-- 断层信息条 -->
          <div class="gap-chips">
            <span v-if="pick.notice_date" class="g-chip g-date">{{ pick.notice_date }} 公告</span>
            <span class="g-chip g-growth">净利同比 {{ fmtPct(pick.momentum?.growth) }}</span>
            <span v-if="pick.momentum?.qoq != null || pick.momentum?.qoq_note" class="g-chip g-qoq">
              环比 {{ pick.momentum?.qoq != null ? fmtPct(pick.momentum.qoq) : pick.momentum?.qoq_note }}
            </span>
            <span class="g-chip g-gap">高开 {{ fmtPct(pick.momentum?.gap_open_pct) }}</span>
            <span class="g-chip g-date">{{ pick.momentum?.days_since === 0 ? '今日断层' : pick.momentum?.days_since + '日前断层' }}</span>
            <span v-if="pick.momentum?.ran_up" class="g-chip g-rise">断层后{{ fmtPct(pick.momentum?.rise_since) }}</span>
            <span class="g-chip g-src">{{ pick.momentum?.source }}</span>
            <span v-if="pick.first_rec_date" class="g-chip g-rec">
              推荐 {{ pick.first_rec_date }}<span v-if="pick.is_new_today" class="rec-new">今日新增</span>
            </span>
          </div>

          <div class="card-reason">{{ pick.reason }}</div>

          <!-- 概念逻辑：行业 + 最相关概念标签 + 3 句话概念逻辑（参考研报/调研纪要/韭研公社） -->
          <div class="card-concept" v-if="pick.concept_logic || conceptTags(pick).length || pickIndustry(pick) !== '其他'">
            <div class="concept-tags" v-if="pickIndustry(pick) !== '其他' || conceptTags(pick).length">
              <span class="ct-ind" v-if="pickIndustry(pick) !== '其他'">{{ pickIndustry(pick) }}</span>
              <span class="ct-concept" v-for="c in conceptTags(pick)" :key="c">{{ c }}</span>
            </div>
            <div class="concept-logic" v-if="pick.concept_logic">{{ pick.concept_logic }}</div>
          </div>

          <div class="card-actions">
            <router-link :to="'/backtest?symbols=' + pick.code" class="act-btn" target="_blank" rel="noopener">回测</router-link>
          </div>
        </div>
      </div>
    </template>

    <!-- ════════════════ 季报预增 ════════════════ -->
    <template v-if="!loading && !error && tab === 'preincrease' && preinc">
      <div class="q-meta">
        <span class="meta-period">{{ preinc.period_label }}</span>
        <span class="meta-sep" v-if="preinc.generated_at">·</span>
        <span v-if="preinc.generated_at">生成于 {{ fmtTime(preinc.generated_at) }}</span>
        <span class="meta-sep">·</span>
        <span>{{ preinc.count || 0 }} 只预增推荐</span>
      </div>

      <div class="q-explain preinc">
        <strong>季报预增 · 多源线索 + AI 预测当季业绩</strong>
        从<b>机构荐股 / 研报 / 公众号 / 韭研公社</b>等渠道搜索「预增 / 超预期 / 扭亏」等线索，
        结合东方财富<b>官方业绩预告</b>，对<b>本季度（{{ preinc.period_label || '当季' }}）</b>逐个<b>预测</b>每个标的的
        <b>预增幅度（同比）、环比趋势与理由</b>后给出推荐——仅预测有预增/扭亏线索的标的，全部列出不删减。
        推荐分两组：<b>机构预测 / 媒体观点在前</b>（弹性来源），<b>官方业绩预告在后</b>（权威数据，官方预增仅计官方清单内标的）；每只标注<b>首次推荐时间</b>。
      </div>

      <!-- 线索源统计 -->
      <div v-if="preinc.by_source && Object.keys(preinc.by_source).length" class="src-bar">
        <span class="src-bar-lbl">线索源：</span>
        <span v-for="(n, src) in preinc.by_source" :key="src" class="src-chip">{{ src }} {{ n }}</span>
        <span class="src-chip total" v-if="preinc.signal_count">共 {{ preinc.signal_count }} 条 · 官方预告 {{ preinc.forecast_count || 0 }} 只</span>
      </div>

      <!-- 生成中 -->
      <div v-if="preinc.pending" class="state-card">
        <div class="loading-ring"></div>
        <div class="state-text">{{ preinc.summary }}</div>
        <div class="state-sub">AI 正在逐个分析预增幅度与理由</div>
      </div>

      <template v-else>
        <div class="q-summary">{{ preinc.summary }}</div>

        <div v-if="!preinc.picks?.length" class="empty-card">
          近期暂未从机构荐股/研报/公众号/韭研公社捕捉到明显的业绩预增线索。
        </div>

        <template v-for="grp in preincGroups" :key="grp.key">
          <div class="grp-head" :class="'grp-' + grp.key">
            <span class="grp-title">{{ grp.label }}</span>
            <span class="grp-cnt">{{ grp.picks.length }} 只</span>
            <span class="grp-desc">{{ grp.desc }}</span>
          </div>
          <div class="picks-grid">
            <div v-for="pick in grp.picks" :key="pick.code || pick.name" class="pick-card">
              <div class="card-head">
                <div class="card-rank">#{{ pick.rank }}</div>
                <span class="entry-badge" :class="confBadge(pick.confidence)">{{ pick.confidence || '中' }}信心</span>
                <div class="card-stock">
                  <div class="stock-name">{{ pick.name }}</div>
                  <div class="stock-code">{{ pick.code || '—' }}</div>
                </div>
                <span class="src-tag" :class="pick.increase_source === '官方预告' ? 'src-rp' : 'src-fc'">
                  {{ pick.increase_source || '机构预测' }}
                </span>
              </div>

              <div class="card-price" v-if="pick.price">
                <span class="price-val">¥{{ pick.price?.toFixed(2) }}</span>
                <span v-if="pick.change_pct != null" :class="['price-change', pick.change_pct >= 0 ? 'up' : 'down']">
                  {{ pick.change_pct >= 0 ? '+' : '' }}{{ pick.change_pct?.toFixed(2) }}%
                </span>
              </div>

              <div class="gap-chips">
                <span class="g-chip g-growth">预增 {{ pick.increase || '—' }}</span>
                <span v-if="pick.qoq" class="g-chip g-qoq">环比 {{ pick.qoq }}</span>
                <span v-if="pick.notice_date" class="g-chip g-date">{{ pick.notice_date }} 预告</span>
                <span v-if="pick.catalyst" class="g-chip g-src">{{ pick.catalyst }}</span>
                <span v-if="pick.first_rec_date" class="g-chip g-rec">
                  推荐 {{ pick.first_rec_date }}<span v-if="pick.is_new_today" class="rec-new">今日新增</span>
                </span>
              </div>

              <div class="card-reason">{{ pick.reason }}</div>

              <!-- 概念逻辑：行业 + 最相关概念标签 + 3 句话概念逻辑（参考研报/调研纪要/韭研公社） -->
              <div class="card-concept" v-if="pick.concept_logic || conceptTags(pick).length || pickIndustry(pick) !== '其他'">
                <div class="concept-tags" v-if="pickIndustry(pick) !== '其他' || conceptTags(pick).length">
                  <span class="ct-ind" v-if="pickIndustry(pick) !== '其他'">{{ pickIndustry(pick) }}</span>
                  <span class="ct-concept" v-for="c in conceptTags(pick)" :key="c">{{ c }}</span>
                </div>
                <div class="concept-logic" v-if="pick.concept_logic">{{ pick.concept_logic }}</div>
              </div>

              <div v-if="pick.evidence?.length" class="evidence-box">
                <div class="ev-title">线索依据</div>
                <div v-for="(e, i) in pick.evidence" :key="i" class="ev-item">· {{ e }}</div>
              </div>

              <div class="card-actions" v-if="pick.code">
                <router-link :to="'/stock/' + pick.code" class="act-btn" target="_blank" rel="noopener">个股详情</router-link>
                <router-link :to="'/backtest?symbols=' + pick.code" class="act-btn" target="_blank" rel="noopener">回测</router-link>
              </div>
            </div>
          </div>
        </template>

        <!-- 官方业绩预告增幅榜（参考） -->
        <div v-if="preinc.forecast_top?.length" class="forecast-ref">
          <button class="ref-toggle" @click="showForecast = !showForecast">
            {{ showForecast ? '收起' : '展开' }}官方业绩预告增幅榜（{{ preinc.forecast_count }} 只）
          </button>
          <div v-if="showForecast" class="table-scroll">
            <table class="preinc-table">
              <thead>
                <tr><th>#</th><th>名称</th><th>代码</th><th class="num">净利同比</th><th>类型</th><th>公告日</th><th></th></tr>
              </thead>
              <tbody>
                <tr v-for="(r, i) in preinc.forecast_top" :key="r.code">
                  <td class="dim">{{ i + 1 }}</td>
                  <td class="t-name">{{ r.name }}</td>
                  <td class="t-code">{{ r.code }}</td>
                  <td class="num strong up">{{ fmtPct(r.growth) }}</td>
                  <td class="dim">{{ r.predict_type || '—' }}</td>
                  <td class="dim">{{ r.notice_date }}</td>
                  <td><router-link :to="'/stock/' + r.code" class="t-link" target="_blank" rel="noopener">详情</router-link></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>
    </template>

    <!-- ════════════════ 季报预亏 ════════════════ -->
    <template v-if="!loading && !error && tab === 'preloss' && preloss">
      <div class="q-meta">
        <span class="meta-period">{{ preloss.period_label }}</span>
        <span class="meta-sep" v-if="preloss.generated_at">·</span>
        <span v-if="preloss.generated_at">生成于 {{ fmtTime(preloss.generated_at) }}</span>
        <span class="meta-sep">·</span>
        <span>{{ preloss.count || 0 }} 只预亏预警</span>
      </div>

      <div class="q-explain preloss">
        <strong>季报预亏 · 多源线索 + AI 预警当季业绩风险</strong>
        从<b>机构荐股 / 研报 / 公众号 / 韭研公社</b>等渠道搜索「预亏 / 大幅下滑 / 不及预期 / 暴雷」等线索，
        结合东方财富<b>官方业绩预告</b>（预减 / 首亏 / 续亏 或 净利同比大幅下降），对<b>本季度（{{ preloss.period_label || '当季' }}）</b>逐个<b>预测</b>每个标的的
        <b>下滑幅度（同比）、环比趋势与理由</b>后给出风险预警——仅预测有预亏/下滑/不及预期线索的标的，全部列出不删减。
        推荐分两组：<b>机构预测 / 媒体观点在前</b>，<b>官方业绩预告在后</b>（权威排雷数据）；每只标注<b>首次推荐时间</b>。
      </div>

      <!-- 线索源统计 -->
      <div v-if="preloss.by_source && Object.keys(preloss.by_source).length" class="src-bar">
        <span class="src-bar-lbl">线索源：</span>
        <span v-for="(n, src) in preloss.by_source" :key="src" class="src-chip">{{ src }} {{ n }}</span>
        <span class="src-chip total" v-if="preloss.signal_count">共 {{ preloss.signal_count }} 条 · 官方预亏预告 {{ preloss.forecast_count || 0 }} 只</span>
      </div>

      <!-- 生成中 -->
      <div v-if="preloss.pending" class="state-card">
        <div class="loading-ring"></div>
        <div class="state-text">{{ preloss.summary }}</div>
        <div class="state-sub">AI 正在逐个分析下滑幅度与理由</div>
      </div>

      <template v-else>
        <div class="q-summary">{{ preloss.summary }}</div>

        <div v-if="!preloss.picks?.length" class="empty-card">
          近期暂未从机构荐股/研报/公众号/韭研公社捕捉到明显的业绩预亏/不及预期线索。
        </div>

        <template v-for="grp in prelossGroups" :key="grp.key">
          <div class="grp-head" :class="'grp-' + grp.key">
            <span class="grp-title">{{ grp.label }}</span>
            <span class="grp-cnt">{{ grp.picks.length }} 只</span>
            <span class="grp-desc">{{ grp.desc }}</span>
          </div>
          <div class="picks-grid">
            <div v-for="pick in grp.picks" :key="pick.code || pick.name" class="pick-card">
              <div class="card-head">
                <div class="card-rank">#{{ pick.rank }}</div>
                <span class="entry-badge" :class="confBadge(pick.confidence)">{{ pick.confidence || '中' }}信心</span>
                <div class="card-stock">
                  <div class="stock-name">{{ pick.name }}</div>
                  <div class="stock-code">{{ pick.code || '—' }}</div>
                </div>
                <span class="src-tag" :class="pick.decrease_source === '官方预告' ? 'src-rp' : 'src-fc'">
                  {{ pick.decrease_source || '机构预测' }}
                </span>
              </div>

              <div class="card-price" v-if="pick.price">
                <span class="price-val">¥{{ pick.price?.toFixed(2) }}</span>
                <span v-if="pick.change_pct != null" :class="['price-change', pick.change_pct >= 0 ? 'up' : 'down']">
                  {{ pick.change_pct >= 0 ? '+' : '' }}{{ pick.change_pct?.toFixed(2) }}%
                </span>
              </div>

              <div class="gap-chips">
                <span class="g-chip g-loss">预亏 {{ pick.decrease || '—' }}</span>
                <span v-if="pick.qoq" class="g-chip g-qoq">环比 {{ pick.qoq }}</span>
                <span v-if="pick.notice_date" class="g-chip g-date">{{ pick.notice_date }} 预告</span>
                <span v-if="pick.catalyst" class="g-chip g-src">{{ pick.catalyst }}</span>
                <span v-if="pick.first_rec_date" class="g-chip g-rec">
                  推荐 {{ pick.first_rec_date }}<span v-if="pick.is_new_today" class="rec-new">今日新增</span>
                </span>
              </div>

              <div class="card-reason">{{ pick.reason }}</div>

              <!-- 概念逻辑：行业 + 最相关概念标签 + 3 句话概念逻辑（参考研报/调研纪要/韭研公社） -->
              <div class="card-concept" v-if="pick.concept_logic || conceptTags(pick).length || pickIndustry(pick) !== '其他'">
                <div class="concept-tags" v-if="pickIndustry(pick) !== '其他' || conceptTags(pick).length">
                  <span class="ct-ind" v-if="pickIndustry(pick) !== '其他'">{{ pickIndustry(pick) }}</span>
                  <span class="ct-concept" v-for="c in conceptTags(pick)" :key="c">{{ c }}</span>
                </div>
                <div class="concept-logic" v-if="pick.concept_logic">{{ pick.concept_logic }}</div>
              </div>

              <div v-if="pick.evidence?.length" class="evidence-box">
                <div class="ev-title">线索依据</div>
                <div v-for="(e, i) in pick.evidence" :key="i" class="ev-item">· {{ e }}</div>
              </div>

              <div class="card-actions" v-if="pick.code">
                <router-link :to="'/stock/' + pick.code" class="act-btn" target="_blank" rel="noopener">个股详情</router-link>
                <router-link :to="'/backtest?symbols=' + pick.code" class="act-btn" target="_blank" rel="noopener">回测</router-link>
              </div>
            </div>
          </div>
        </template>

        <!-- 官方业绩预亏预告榜（参考） -->
        <div v-if="preloss.forecast_top?.length" class="forecast-ref">
          <button class="ref-toggle" @click="showForecastLoss = !showForecastLoss">
            {{ showForecastLoss ? '收起' : '展开' }}官方业绩预亏预告榜（{{ preloss.forecast_count }} 只）
          </button>
          <div v-if="showForecastLoss" class="table-scroll">
            <table class="preinc-table">
              <thead>
                <tr><th>#</th><th>名称</th><th>代码</th><th class="num">净利同比</th><th>类型</th><th>公告日</th><th></th></tr>
              </thead>
              <tbody>
                <tr v-for="(r, i) in preloss.forecast_top" :key="r.code">
                  <td class="dim">{{ i + 1 }}</td>
                  <td class="t-name">{{ r.name }}</td>
                  <td class="t-code">{{ r.code }}</td>
                  <td class="num strong down">{{ fmtPct(r.growth) }}</td>
                  <td class="dim">{{ r.predict_type || '—' }}</td>
                  <td class="dim">{{ r.notice_date }}</td>
                  <td><router-link :to="'/stock/' + r.code" class="t-link" target="_blank" rel="noopener">详情</router-link></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>
    </template>

    <!-- ════════════════ 每日线索日志 ════════════════ -->
    <div v-if="!loading && !error && currentClue.length" class="clue-log">
      <button class="ref-toggle" @click="showClue = !showClue">
        {{ showClue ? '收起' : '展开' }}每日线索日志 · 每天新增推荐（近 {{ currentClue.length }} 天）
      </button>
      <div v-if="showClue" class="clue-body">
        <div v-for="e in currentClue" :key="e.date" class="clue-day">
          <div class="clue-date">{{ e.date }} <span class="clue-cnt">新增 {{ e.count }} 只</span></div>
          <div class="clue-items">
            <router-link
              v-for="it in e.new" :key="it.code"
              :to="'/stock/' + it.code" class="clue-chip" target="_blank" rel="noopener"
            >
              <b>{{ it.name }}</b>
              <span class="clue-code">{{ it.code }}</span>
              <span class="clue-brief">{{ it.brief }}</span>
            </router-link>
          </div>
        </div>
      </div>
    </div>

    <div v-if="!loading && !error" class="disclaimer">
      ⚠️ 以上为基于多源公开线索 + 东方财富业绩预告的 AI 归纳结果（非投资建议）。预增/预亏幅度以官方预告为准，
      卖方/媒体预估存在不确定性；季报预亏仅作风险预警 / 排雷参考，不构成做空建议；净利润断层「净利同比 &gt; 20%」
      为「超分析师预期」的近似替代，断层判定依赖本地日 K 缓存。披露日历的预约时间为公司自主预约、可能变更，
      实际披露以交易所公告为准。请结合业绩可持续性自行判断。
    </div>

    <!-- 预告详情弹窗：官方预告=原文+公告链接；机构预测=来源说明 -->
    <div v-if="fcDlg" class="dlg-mask" @click.self="fcDlg = null">
      <div class="dlg-card">
        <div class="dlg-head">
          <b>{{ fcDlg.name }}</b>
          <span class="cc-code">{{ fcDlg.code }}</span>
          <span class="cc-fc" :class="fcCls(fcDlg.forecast_type)">{{ fcDlg.forecast_type }}</span>
          <span class="dlg-src">{{ fcDlg.forecast_source === '官方预告' ? '官方业绩预告' : '机构预测 / 媒体观点' }}</span>
          <button class="dlg-x" @click="fcDlg = null">✕</button>
        </div>
        <template v-if="fcDlg.forecast_source === '官方预告'">
          <div class="dlg-meta" v-if="fcDlg.forecast_info?.date">公告日期：{{ fcDlg.forecast_info.date }}</div>
          <div class="dlg-meta" v-if="dlgAmp">净利同比增幅：{{ dlgAmp }}</div>
          <div class="dlg-sec">预告原文</div>
          <p class="dlg-p">{{ fcDlg.forecast_info?.content || '（数据源未收录原文摘要，可点下方链接看公告全文）' }}</p>
          <template v-if="fcDlg.forecast_info?.reason">
            <div class="dlg-sec">变动原因</div>
            <p class="dlg-p">{{ fcDlg.forecast_info.reason }}</p>
          </template>
          <div class="dlg-actions">
            <a v-if="noticeUrl" :href="noticeUrl" target="_blank" rel="noopener" class="ref-toggle">查看公告原文 ↗</a>
            <span v-else class="ref-toggle is-dim">{{ noticeLoading ? '查找公告中…' : '查找公告原文…' }}</span>
          </div>
        </template>
        <template v-else>
          <p class="dlg-p">该标的当季业绩预告来自机构预测 / 媒体观点（AI 多源研判，非官方口径），官方预告尚未披露。<br />
            推理依据与线索可在「季报预增 / 季报预亏」页查看；官方预告披露后此处将自动改为官方口径。</p>
        </template>
      </div>
    </div>

  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import axios from 'axios'
import StockMiniChart from '../components/StockMiniChart.vue'

const TABS = [
  { key: 'calendar', label: '披露日历' },
  { key: 'jegap', label: '净利润断层' },
  { key: 'preincrease', label: '季报预增' },
  { key: 'preloss', label: '季报预亏' },
]
const tab = ref('calendar')
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const cal = ref(null)
const jegap = ref(null)
const preinc = ref(null)
const preloss = ref(null)
const showForecast = ref(false)
const showForecastLoss = ref(false)
const showClue = ref(false)
const clueLog = ref({ jegap: [], preincrease: [], preloss: [] })
let preincTimer = null
let prelossTimer = null

const currentClue = computed(() => clueLog.value?.[tab.value] || [])

// ── 披露日历 ──────────────────────────────────────────────────────────────────
const upcomingLimit = ref(10)     // 默认展示最近 10 个披露日
const publishedLimit = ref(5)     // 已披露默认展示最近 5 个披露日

const todayStr = (() => {
  const d = new Date()
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0')
})()
const tomorrowStr = (() => {
  const d = new Date(Date.now() + 86400000)
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0')
})()

const cpPct = computed(() => {
  const c = cal.value
  if (!c || !c.total) return 0
  return Math.round((c.published_count || 0) / c.total * 1000) / 10
})

// 披露节奏：从今天起的未来 12 个预约披露日
const calRhythm = computed(() => {
  const daily = cal.value?.daily || []
  return daily.filter(d => d.date >= todayStr).slice(0, 12)
})
const rhythmMax = computed(() => Math.max(...calRhythm.value.map(d => d.count || 0), 1))
function rhythmPct(n) { return Math.max(4, Math.round((n || 0) / rhythmMax.value * 100)) }

// 按日期分组（后端已按时间排好序：upcoming 升序 / published 降序，按出现顺序分组）
function groupByDate(rows) {
  const map = new Map()
  for (const s of rows || []) {
    if (!map.has(s.date)) map.set(s.date, [])
    map.get(s.date).push(s)
  }
  return [...map.entries()].map(([date, items]) => ({ date, items }))
}
const upcomingGroups = computed(() => groupByDate(cal.value?.upcoming))
const publishedGroups = computed(() => groupByDate(cal.value?.published))
const upcomingShown = computed(() => upcomingGroups.value.slice(0, upcomingLimit.value))
const publishedShown = computed(() => publishedGroups.value.slice(0, publishedLimit.value))

// 预告专列：机构预测 / 官方预告 单列两个模块（从 upcoming 拎出已标注标的，用户要求）
const instOpen = ref(true)
const officialOpen = ref(true)
const calInstFc = computed(() => (cal.value?.upcoming || []).filter(s => s.forecast_source === '机构预测'))
const calOfficialFc = computed(() => (cal.value?.upcoming || []).filter(s => s.forecast_source === '官方预告'))
function fcRange(s) {
  const i = s.forecast_info
  if (!i || (i.add_low == null && i.add_high == null)) return ''
  const f = v => (v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(0) + '%')
  return `${f(i.add_low)} ~ ${f(i.add_high)}`
}

function calDateLabel(d) {
  if (!d) return ''
  const dt = new Date(d.replace(/-/g, '/'))
  return d.slice(5) + ' 周' + '日一二三四五六'[dt.getDay()]
}
function isWeekend(d) {
  const wd = new Date((d || '').replace(/-/g, '/')).getDay()
  return wd === 0 || wd === 6
}
// 预告类型着色：增/盈/扭亏=利好(A股红)，减/亏=利空(绿)
function fcCls(t) {
  if (!t) return ''
  if (t === '扭亏' || t.includes('增') || t.includes('盈')) return 'cc-up'
  if (t.includes('减') || t.includes('亏')) return 'cc-down'
  return ''
}

// 披露日历：点预告标签看详情（官方=预告原文+公告原文链接；机构预测=来源说明）
const fcDlg = ref(null)
const noticeUrl = ref('')
const noticeLoading = ref(false)
const dlgAmp = computed(() => {
  const i = fcDlg.value?.forecast_info
  if (!i || (i.add_low == null && i.add_high == null)) return ''
  const f = v => (v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(1) + '%')
  return `${f(i.add_low)} ~ ${f(i.add_high)}`
})
async function onFcClick(s) {
  fcDlg.value = s
  noticeUrl.value = ''
  if (s.forecast_source !== '官方预告') return
  noticeLoading.value = true
  try {
    const res = await axios.get(`/api/quarterly/notice/${s.code}`, {
      params: { date: (s.forecast_info?.date || '').replace(/-/g, '') },
      timeout: 15000,
    })
    noticeUrl.value = res.data?.url || ''
  } catch { noticeUrl.value = '' } finally { noticeLoading.value = false }
}

// 季报预增：把官方预告与机构预测分开，机构预测在前（用户要求）；仅官方预告清单内的标的标『官方预告』
const preincGroups = computed(() => {
  const picks = preinc.value?.picks || []
  const sell = picks.filter(p => p.increase_source !== '官方预告')
  const official = picks.filter(p => p.increase_source === '官方预告')
  const groups = []
  if (sell.length) groups.push({
    key: 'sell', label: '机构预测 / 媒体观点', picks: sell,
    desc: '机构研报、韭研公社等渠道对当季业绩的预增判断（有弹性，需自行甄别，非官方口径）',
  })
  if (official.length) groups.push({
    key: 'official', label: '官方业绩预告', picks: official,
    desc: '上市公司官方披露的净利同比预告（权威，但市场多已部分反应）',
  })
  return groups
})

// 季报预亏：与预增对称，机构预测在前、官方预告在后（风险预警 / 排雷口径）
const prelossGroups = computed(() => {
  const picks = preloss.value?.picks || []
  const sell = picks.filter(p => p.decrease_source !== '官方预告')
  const official = picks.filter(p => p.decrease_source === '官方预告')
  const groups = []
  if (sell.length) groups.push({
    key: 'sell', label: '机构预测 / 媒体观点', picks: sell,
    desc: '机构研报、韭研公社等渠道对当季业绩预亏/不及预期的判断（有弹性，需自行甄别，非官方口径）',
  })
  if (official.length) groups.push({
    key: 'official', label: '官方业绩预告', picks: official,
    desc: '上市公司官方披露的预减/首亏/续亏预告（权威，排雷参考）',
  })
  return groups
})

async function loadClueLog() {
  try {
    const res = await axios.get('/api/quarterly/clue-log', { params: { days: 30 } })
    clueLog.value = res.data || { jegap: [], preincrease: [], preloss: [] }
  } catch { /* 静默 */ }
}

// 漏斗（净利润断层）
const jegapStages = computed(() => {
  const f = jegap.value?.funnel
  if (!f) return []
  const raw = [
    { key: 'a', label: '预增公告', value: f.market_total, color: '#64748b', desc: '财报+预告抓取条数' },
    { key: 'b', label: '全市场预增', value: f.after_filter, color: '#0891b2', desc: '全市场·净利同比>20%·去重' },
    { key: 'c', label: '可判定', value: f.scored, color: '#2563eb', desc: '有日 K 缓存可算断层' },
    { key: 'd', label: '形成断层', value: f.buy_points, color: '#7c3aed', desc: '公告后首日高开≥3%且收阳' },
    { key: 'e', label: '近窗断层', value: f.selected, color: '#d97706', desc: '断层日落在近窗口内' },
    { key: 'f', label: '入选排序', value: f.recommended ?? (jegap.value?.picks?.length || 0), color: '#dc2626', desc: `可参与 ${f.actionable ?? '—'} 只 + 已兑现/回补(观察)` },
  ]
  const max = Math.max(...raw.map(s => s.value || 0), 1)
  return raw.map(s => ({ ...s, barPct: Math.max(6, Math.round(Math.log10((s.value || 0) + 1) / Math.log10(max + 1) * 100)) }))
})

function fmtPct(v) {
  if (v == null) return '—'
  return (v >= 0 ? '+' : '') + Number(v).toFixed(1) + '%'
}
// 概念逻辑卡片：行业取申万一级>新浪行业>断层 sector；最相关概念优先 AI 选的 key_concepts
function pickIndustry(p) { return (p?.sw_industry || p?.industry || p?.sector || '').trim() || '其他' }
function conceptTags(p) {
  const kc = Array.isArray(p?.key_concepts) ? p.key_concepts.filter(Boolean) : []
  const cs = Array.isArray(p?.concepts) ? p.concepts.filter(Boolean) : []
  return (kc.length ? kc : cs).slice(0, 2)
}
function fmtTime(t) {
  if (!t) return ''
  try { return new Date(t).toLocaleString('zh-CN', { hour12: false }).slice(5) } catch { return t }
}
function confColor(c) {
  if (c >= 80) return '#16a34a'
  if (c >= 65) return '#65a30d'
  if (c >= 50) return '#d97706'
  return '#dc2626'
}
function confBadge(c) {
  return { '高': 'eb-buy', '中': 'eb-hold', '低': 'eb-sell' }[c] || 'eb-hold'
}

async function load() {
  loading.value = true; error.value = ''
  try {
    if (tab.value === 'calendar') {
      const res = await axios.get('/api/quarterly/calendar')
      cal.value = res.data
    } else if (tab.value === 'jegap') {
      const res = await axios.get('/api/quarterly/jegap')
      jegap.value = res.data
    } else if (tab.value === 'preincrease') {
      const res = await axios.get('/api/quarterly/preincrease')
      preinc.value = res.data
      // 季报预增首次为 AI 后台生成，pending 时轮询拉取结果
      if (preinc.value?.pending) schedulePreincPoll()
    } else if (tab.value === 'preloss') {
      const res = await axios.get('/api/quarterly/preloss')
      preloss.value = res.data
      // 季报预亏首次为 AI 后台生成，pending 时轮询拉取结果
      if (preloss.value?.pending) schedulePrelossPoll()
    }
  } catch (e) {
    error.value = e.response?.data?.detail || '加载失败，请稍后重试'
  } finally {
    loading.value = false
  }
}

function schedulePreincPoll() {
  if (preincTimer) clearTimeout(preincTimer)
  preincTimer = setTimeout(async () => {
    try {
      const res = await axios.get('/api/quarterly/preincrease')
      preinc.value = res.data
      if (preinc.value?.pending) schedulePreincPoll()
    } catch { /* 静默重试下一轮 */ schedulePreincPoll() }
  }, 15000)
}

function schedulePrelossPoll() {
  if (prelossTimer) clearTimeout(prelossTimer)
  prelossTimer = setTimeout(async () => {
    try {
      const res = await axios.get('/api/quarterly/preloss')
      preloss.value = res.data
      if (preloss.value?.pending) schedulePrelossPoll()
    } catch { /* 静默重试下一轮 */ schedulePrelossPoll() }
  }, 15000)
}

async function switchTab(key) {
  if (key === tab.value || loading.value) return
  tab.value = key
  if ((key === 'calendar' && !cal.value) || (key === 'jegap' && !jegap.value) || (key === 'preincrease' && !preinc.value) || (key === 'preloss' && !preloss.value)) {
    await load()
  }
}

async function refresh() {
  if (busy.value) return
  busy.value = true
  try {
    const ep = {
      calendar: '/api/quarterly/calendar/refresh',
      jegap: '/api/quarterly/jegap/refresh',
      preincrease: '/api/quarterly/preincrease/refresh',
      preloss: '/api/quarterly/preloss/refresh',
    }[tab.value] || '/api/quarterly/calendar/refresh'
    await axios.post(ep, null, { params: { force: true } })
    // 后台生成，轮询拉取最新（日历无 AI，10 秒足够；其余 30 秒）
    const wait = tab.value === 'calendar' ? 10000 : 30000
    setTimeout(async () => { await load(); busy.value = false }, wait)
  } catch (e) {
    error.value = e.response?.data?.detail || '触发失败'
    busy.value = false
  }
}

onMounted(() => { load(); loadClueLog() })
onUnmounted(() => { if (preincTimer) clearTimeout(preincTimer); if (prelossTimer) clearTimeout(prelossTimer) })
</script>

<style scoped>
.quarterly-wrap { max-width: 1180px; margin: 0 auto; padding: 18px 20px 60px; }

/* Header */
.q-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
.q-title-row { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.q-badge { display: inline-flex; align-items: center; gap: 6px; font-weight: 700; font-size: 15px; color: var(--text-1); }
.q-badge svg { color: var(--cyan); }
.q-tabs { display: flex; gap: 6px; background: var(--bg-2, var(--bg-hover)); padding: 3px; border-radius: 10px; }
.q-tab { border: none; background: transparent; padding: 7px 16px; border-radius: 8px; font-size: 13px; font-weight: 600; color: var(--text-2); cursor: pointer; transition: all .15s; }
.q-tab.active { background: var(--bg-card, #fff); color: var(--cyan); box-shadow: 0 1px 3px rgba(0,0,0,.08); }
.q-tab:disabled { opacity: .5; cursor: not-allowed; }
.q-refresh { display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--border, var(--border-light)); background: var(--bg-card, #fff); color: var(--text-2); padding: 7px 14px; border-radius: 8px; font-size: 12.5px; cursor: pointer; }
.q-refresh:disabled { opacity: .5; cursor: not-allowed; }

/* State */
.state-card { display: flex; flex-direction: column; align-items: center; gap: 10px; padding: 60px 20px; color: var(--text-2); }
.state-card.error { color: var(--danger); }
.loading-ring { width: 32px; height: 32px; border: 3px solid var(--border, var(--border-light)); border-top-color: var(--cyan); border-radius: 50%; animation: spin .8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.state-sub { font-size: 12px; opacity: .7; }

/* Meta + explain */
.q-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12.5px; color: var(--text-2); margin-bottom: 12px; }
.meta-period { font-weight: 700; color: var(--cyan); }
.meta-sep { opacity: .4; }
.q-explain { border-radius: var(--radius-lg, 12px); padding: 12px 16px; font-size: 12.5px; line-height: 1.7; color: var(--text-2); margin-bottom: 14px; }
.q-explain strong { margin-right: 6px; }
.q-explain b { color: var(--text-1); }
.q-explain.jegap { background: rgba(8,145,178,0.06); border: 1px solid rgba(8,145,178,0.25); }
.q-explain.jegap strong { color: var(--cyan); }
.q-explain.preinc { background: rgba(22,163,74,0.06); border: 1px solid rgba(22,163,74,0.25); }
.q-explain.preinc strong { color: var(--success); }
.q-explain.preloss { background: rgba(220,38,38,0.06); border: 1px solid rgba(220,38,38,0.25); }
.q-explain.preloss strong { color: var(--danger); }
.q-explain.calendar { background: rgba(79,70,229,0.06); border: 1px solid rgba(79,70,229,0.25); }
.q-explain.calendar strong { color: #4f46e5; }
.meta-hot { color: var(--danger); font-weight: 700; }

/* 披露日历：进度 + 未来节奏 */
.cal-progress { background: var(--bg-card, #fff); border: 1px solid var(--border, var(--border-light)); border-radius: var(--radius-lg, 12px); padding: 12px 16px; margin-bottom: 14px; display: flex; flex-direction: column; gap: 8px; }
.cp-row { display: flex; align-items: center; gap: 10px; }
.cp-lbl { font-size: 12px; font-weight: 700; color: var(--text-1); flex-shrink: 0; }
.cp-bar { flex: 1; height: 8px; background: var(--bg-2, var(--bg-hover)); border-radius: 4px; overflow: hidden; }
.cp-fill { height: 100%; background: linear-gradient(90deg, #6366f1, #4f46e5); border-radius: 4px; }
.cp-val { font-size: 12px; font-weight: 600; color: #4f46e5; flex-shrink: 0; }
.cp-stats { display: flex; flex-wrap: wrap; gap: 6px; }
.cp-chip { font-size: 11.5px; font-weight: 600; color: var(--text-2); background: var(--bg-2, var(--bg-hover)); padding: 3px 10px; border-radius: 12px; }
.cal-rhythm { display: flex; flex-direction: column; gap: 3px; margin-top: 2px; }
.rhythm-row { display: flex; align-items: center; gap: 8px; }
.rhythm-date { width: 74px; flex-shrink: 0; font-size: 11px; color: var(--text-2); font-variant-numeric: tabular-nums; }
.rhythm-date.is-today { color: var(--danger); font-weight: 700; }
.rhythm-date.is-weekend { color: var(--text-3, #94a3b8); }
.rhythm-bar-wrap { flex: 1; height: 10px; background: var(--bg-2, var(--bg-elevated)); border-radius: 3px; overflow: hidden; }
.rhythm-bar { height: 100%; background: linear-gradient(90deg, rgba(99,102,241,.45), #4f46e5); border-radius: 3px; min-width: 2px; }
.rhythm-cnt { width: 52px; flex-shrink: 0; font-size: 11px; color: var(--text-2); text-align: right; font-variant-numeric: tabular-nums; }

/* 披露日历：按日分组 chips */
.cal-groups { display: flex; flex-direction: column; gap: 10px; }
.cal-day { background: var(--bg-card, #fff); border: 1px solid var(--border, var(--border-light)); border-radius: var(--radius-lg, 12px); padding: 10px 14px; }
.cal-day-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.cal-date { font-size: 13px; font-weight: 800; color: var(--text-1); font-variant-numeric: tabular-nums; }
.cal-date.is-past { color: var(--text-3, #94a3b8); }
.cal-date.is-today { color: var(--danger); }
.cal-flag { font-size: 10px; font-weight: 700; padding: 1px 7px; border-radius: 8px; }
.cf-overdue { background: rgba(220,38,38,.12); color: var(--danger); }
.cf-today { background: rgba(220,38,38,.12); color: var(--danger); }
.cf-tomorrow { background: rgba(217,119,6,.12); color: var(--warning); }
.cal-day-cnt { font-size: 11px; font-weight: 600; color: var(--text-2); background: var(--bg-2, var(--bg-hover)); padding: 1px 8px; border-radius: 10px; margin-left: auto; }
.cal-stocks { display: flex; flex-wrap: wrap; gap: 6px; }
.cal-chip { display: inline-flex; align-items: center; gap: 5px; background: var(--bg-2, var(--bg-elevated)); border: 1px solid var(--border, var(--border-light)); border-radius: 8px; padding: 4px 9px; text-decoration: none; font-size: 12px; transition: border-color .12s; }
.cal-chip:hover { border-color: #4f46e5; }
.cal-chip b { color: var(--text-1); font-weight: 700; }
.cc-code { font-size: 10.5px; color: var(--text-2); }
.cc-fc { font-size: 10px; font-weight: 700; padding: 0 5px; border-radius: 6px; background: var(--bg-2, var(--bg-hover)); color: var(--text-2); }
.cc-fc.cc-up { background: rgba(220,38,38,.1); color: var(--danger); }
.cc-fc.cc-down { background: rgba(22,163,74,.1); color: var(--success); }
/* 机构预测：虚线空心（与官方预告实心区分），颜色随预增红/预亏绿 */
.cc-fc.cc-inst { background: transparent; border: 1px dashed currentColor; padding: 0 4px; }
.cc-fc { cursor: pointer; }
/* 预告专列模块：机构预测 / 官方预告 单列（用户要求） */
.src-mods { display: flex; flex-direction: column; gap: 10px; margin: 12px 0 4px; }
.src-mod { background: var(--bg-card, #fff); border: 1px solid var(--border, var(--border-light)); border-radius: 10px; overflow: hidden; }
.sm-head { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; padding: 9px 12px; cursor: pointer; user-select: none; }
.sm-inst .sm-head { border-left: 3px solid var(--warning); }
.sm-official .sm-head { border-left: 3px solid #7c3aed; }
.sm-title { font-weight: 800; font-size: 13.5px; }
.sm-inst .sm-title { color: var(--warning); }
.sm-official .sm-title { color: #7c3aed; }
.sm-cnt { font-size: 12px; font-weight: 700; color: var(--text-1); background: var(--bg-2, var(--bg-hover)); border-radius: 6px; padding: 1px 7px; }
.sm-desc { font-size: 11.5px; color: var(--text-3, #94a3b8); }
.sm-fold { margin-left: auto; font-size: 11.5px; color: var(--text-2); }
.sm-body { border-top: 1px dashed var(--border, var(--border-light)); padding: 6px 12px 8px; display: flex; flex-direction: column; }
.sm-scroll { max-height: 360px; overflow-y: auto; }
.sm-row { display: flex; align-items: center; gap: 8px; padding: 4px 0; font-size: 12.5px; border-bottom: 1px dashed var(--border-weak, var(--bg-hover)); }
.sm-row:last-child { border-bottom: none; }
.sm-date { flex: 0 0 78px; color: var(--text-2); font-size: 12px; }
.sm-name { font-weight: 700; color: var(--text-1); text-decoration: none; white-space: nowrap; }
.sm-name:hover { color: #4f46e5; }
.sm-name i { font-style: normal; font-size: 11px; color: var(--text-3, #94a3b8); margin-left: 4px; font-weight: 400; }
.sm-amp { font-size: 12px; font-weight: 700; color: var(--danger); }

/* 预告详情弹窗（官方原文 / 机构来源说明） */
.dlg-mask { position: fixed; inset: 0; background: rgba(15,23,42,.45); z-index: 90; display: flex; align-items: center; justify-content: center; padding: 16px; }
.dlg-card { background: var(--bg-1, #fff); border: 1px solid var(--border, var(--border-light)); border-radius: 14px; max-width: 560px; width: 100%; max-height: 80vh; overflow: auto; padding: 16px 18px; box-shadow: 0 20px 50px rgba(15,23,42,.25); }
.dlg-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.dlg-head b { font-size: 15px; color: var(--text-1); }
.dlg-src { font-size: 11px; color: var(--text-3, #94a3b8); margin-left: auto; }
.dlg-x { border: none; background: transparent; color: var(--text-3, #94a3b8); font-size: 14px; cursor: pointer; padding: 2px 4px; }
.dlg-meta { font-size: 12px; color: var(--text-2); margin-bottom: 4px; }
.dlg-sec { font-size: 12px; font-weight: 700; color: var(--text-1); margin: 10px 0 4px; }
.dlg-p { font-size: 12.5px; line-height: 1.7; color: var(--text-2); margin: 0; white-space: pre-wrap; word-break: break-word; }
.dlg-actions { margin-top: 14px; text-align: right; }
.dlg-actions .ref-toggle { display: inline-block; text-decoration: none; }
.is-dim { color: var(--text-3, #94a3b8); cursor: default; }
.cc-chg { font-size: 10px; font-weight: 700; padding: 0 5px; border-radius: 6px; background: rgba(217,119,6,.12); color: var(--warning); }
.cc-board { font-size: 10.5px; color: var(--text-2); }
.cal-more { font-size: 11px; color: var(--text-3, #94a3b8); align-self: center; padding: 4px 6px; }
.cal-expand { text-align: center; }
.grp-head.grp-cal-up { border-left-color: #4f46e5; }
.grp-head.grp-cal-up .grp-title { color: #4f46e5; }
.grp-head.grp-cal-pub { border-left-color: var(--cyan); }
.grp-head.grp-cal-pub .grp-title { color: var(--cyan); }
.q-summary { font-size: 13px; line-height: 1.7; color: var(--text-1); margin-bottom: 6px; }
.q-op { font-size: 12.5px; line-height: 1.7; color: var(--text-2); margin-bottom: 14px; }

/* Funnel */
.funnel-card { background: var(--bg-card, #fff); border: 1px solid var(--border, var(--border-light)); border-radius: var(--radius-lg, 12px); padding: 14px 16px; margin-bottom: 14px; }
.funnel-head { display: flex; align-items: baseline; gap: 10px; margin-bottom: 12px; }
.funnel-title { font-weight: 700; font-size: 13px; color: var(--text-1); }
.funnel-sub { font-size: 11.5px; color: var(--text-2); }
.funnel-flow { display: flex; align-items: stretch; gap: 4px; overflow-x: auto; padding-bottom: 4px; }
.fn-stage { position: relative; flex: 1; min-width: 96px; background: var(--bg-2, var(--bg-elevated)); border-radius: 8px; padding: 10px 10px 12px; overflow: hidden; }
.fn-bar { position: absolute; left: 0; bottom: 0; height: 3px; border-radius: 2px; }
.fn-val { font-size: 18px; font-weight: 800; color: var(--text-1); line-height: 1; }
.fn-unit { font-size: 11px; font-weight: 500; color: var(--text-2); margin-left: 2px; }
.fn-lbl { font-size: 12px; font-weight: 600; color: var(--text-1); margin-top: 4px; }
.fn-desc { font-size: 10.5px; color: var(--text-2); margin-top: 3px; line-height: 1.4; }
.fn-arrow { display: flex; align-items: center; color: var(--text-3, #94a3b8); font-size: 20px; }

/* Cards */
.picks-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 14px; }
.pick-card { background: var(--bg-card, #fff); border: 1px solid var(--border, var(--border-light)); border-radius: var(--radius-lg, 12px); padding: 14px; display: flex; flex-direction: column; gap: 10px; }
.card-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.card-rank { font-weight: 800; color: var(--cyan); font-size: 14px; }
.entry-badge { font-size: 10.5px; padding: 1px 7px; border-radius: 5px; font-weight: 600; }
.eb-buy { background: rgba(22,163,74,.15); color: var(--success); }
.eb-hold { background: rgba(245,158,11,.15); color: #b45309; }
.eb-sell { background: rgba(220,38,38,.12); color: var(--danger); }
.g-rise { background: rgba(217,119,6,.1); color: var(--warning); }
.card-stock { flex: 1; }
.stock-name { font-weight: 700; font-size: 14px; color: var(--text-1); text-decoration: none; cursor: pointer; }
.stock-name:hover { color: var(--cyan); text-decoration: underline; }
.stock-code { font-size: 11px; color: var(--text-2); }
.card-tags { display: flex; gap: 5px; }
.tag-sector { font-size: 11px; background: rgba(8,145,178,.12); color: #0e7490; padding: 2px 7px; border-radius: 5px; }
.tag-sector.sm { font-size: 10.5px; padding: 1px 5px; }
.tag-risk { font-size: 11px; padding: 2px 7px; border-radius: 5px; }
.risk-低 { background: rgba(22,163,74,.12); color: var(--success); }
.risk-中 { background: rgba(217,119,6,.12); color: var(--warning); }
.risk-高 { background: rgba(220,38,38,.12); color: var(--danger); }
.card-price { display: flex; align-items: baseline; gap: 8px; }
.price-val { font-size: 18px; font-weight: 800; color: var(--text-1); }
.price-change.up { color: var(--danger); } .price-change.down { color: var(--success); }
.price-pe { font-size: 11px; color: var(--text-2); margin-left: auto; }
.card-chart { width: 100%; background: var(--bg-2, var(--bg-elevated)); border-radius: 8px; padding: 4px 0; }
.gap-chips { display: flex; flex-wrap: wrap; gap: 5px; }
.g-chip { font-size: 11px; padding: 2px 8px; border-radius: 6px; font-weight: 600; }
.g-growth { background: rgba(220,38,38,.1); color: var(--danger); }
.g-loss { background: rgba(22,163,74,.1); color: var(--success); }
.g-qoq { background: rgba(124,58,237,.1); color: #7c3aed; }
.g-gap { background: rgba(234,88,12,.1); color: #ea580c; }
.g-date { background: rgba(8,145,178,.1); color: var(--cyan); }
.g-src { background: var(--bg-2, var(--bg-hover)); color: var(--text-2); }
.g-rec { background: rgba(22,163,74,.1); color: var(--success); display: inline-flex; align-items: center; gap: 5px; }
.rec-new { background: var(--danger); color: #fff; font-size: 9.5px; padding: 0 5px; border-radius: 8px; line-height: 15px; }

/* 季报预增：分组标题（机构预测 / 官方预告） */
.grp-head { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; margin: 18px 0 10px; padding-left: 10px; border-left: 3px solid var(--border, var(--border-light)); }
.grp-head:first-of-type { margin-top: 4px; }
.grp-head.grp-sell { border-left-color: var(--success); }
.grp-head.grp-official { border-left-color: #7c3aed; }
.grp-title { font-size: 14px; font-weight: 700; color: var(--text-1); }
.grp-head.grp-sell .grp-title { color: var(--success); }
.grp-head.grp-official .grp-title { color: #7c3aed; }
.grp-cnt { font-size: 11.5px; font-weight: 600; color: var(--text-2); background: var(--bg-2, var(--bg-hover)); padding: 1px 8px; border-radius: 10px; }
.grp-desc { font-size: 11.5px; color: var(--text-2); }
.card-reason { font-size: 12.5px; line-height: 1.65; color: var(--text-2); }
/* 概念逻辑：行业 + 最相关概念标签 + 3 句话 */
.card-concept { border-left: 2px solid rgba(8,145,178,.35); padding: 6px 0 6px 9px; display: flex; flex-direction: column; gap: 5px; }
.concept-tags { display: flex; flex-wrap: wrap; gap: 5px; }
.ct-ind { font-size: 10px; padding: 2px 8px; border-radius: 10px; font-weight: 600; color: #0e7490; background: rgba(8,145,178,.12); }
.ct-concept { font-size: 10px; padding: 2px 8px; border-radius: 10px; color: var(--text-2); background: var(--bg-2, var(--bg-hover)); border: 1px solid var(--border, var(--border-light)); }
.concept-logic { font-size: 12px; color: var(--text-2); line-height: 1.65; }
.card-levels { display: flex; gap: 8px; }
.lv-item { flex: 1; text-align: center; background: var(--bg-2, var(--bg-elevated)); border-radius: 8px; padding: 7px 4px; }
.lv-lbl { font-size: 10px; color: var(--text-2); }
.lv-val { font-size: 14px; font-weight: 700; margin-top: 2px; }
.lv-buy .lv-val { color: var(--danger); } .lv-stop .lv-val { color: var(--success); } .lv-target .lv-val { color: var(--cyan); }
.card-checklist { background: var(--bg-2, var(--bg-elevated)); border-radius: 8px; padding: 9px 11px; }
.cl-title { font-size: 11px; font-weight: 700; color: var(--text-1); margin-bottom: 5px; }
.cl-item { display: flex; align-items: flex-start; gap: 5px; font-size: 11.5px; line-height: 1.55; color: var(--text-2); margin-top: 3px; }
.cl-item svg { color: var(--success); flex-shrink: 0; margin-top: 3px; }
.card-targets { display: flex; gap: 10px; font-size: 11.5px; font-weight: 600; }
.t-up { color: var(--danger); } .t-down { color: var(--success); } .t-hold { color: var(--text-2); margin-left: auto; }
.card-conf .conf-row { display: flex; justify-content: space-between; font-size: 11.5px; color: var(--text-2); margin-bottom: 4px; }
.conf-bar { height: 5px; background: var(--bg-2, var(--border-light)); border-radius: 3px; overflow: hidden; }
.conf-fill { height: 100%; border-radius: 3px; }
.card-actions { display: flex; gap: 8px; }
.act-btn { flex: 1; text-align: center; font-size: 12px; padding: 7px; border-radius: 8px; background: var(--bg-2, var(--bg-hover)); color: var(--text-1); text-decoration: none; }
.act-btn:hover { background: rgba(8,145,178,.12); color: var(--cyan); }

/* 季报预增：线索源条 + 证据 + 官方预告参考 */
.src-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: 12px; font-size: 12px; }
.src-bar-lbl { color: var(--text-2); }
.src-chip { background: var(--bg-2, var(--bg-hover)); color: var(--text-2); padding: 3px 9px; border-radius: 20px; }
.src-chip.total { background: rgba(22,163,74,.1); color: var(--success); }
.evidence-box { background: var(--bg-2, var(--bg-elevated)); border-radius: 8px; padding: 8px 11px; }
.ev-title { font-size: 11px; font-weight: 700; color: var(--text-1); margin-bottom: 4px; }
.ev-item { font-size: 11.5px; line-height: 1.55; color: var(--text-2); }
.forecast-ref { margin-top: 18px; }
.ref-toggle { border: 1px solid var(--border, var(--border-light)); background: var(--bg-card, #fff); color: var(--text-2); padding: 7px 14px; border-radius: 8px; font-size: 12.5px; cursor: pointer; margin-bottom: 10px; }
.ref-toggle:hover { color: var(--cyan); border-color: var(--cyan); }
.table-scroll { overflow-x: auto; border: 1px solid var(--border, var(--border-light)); border-radius: var(--radius-lg, 12px); }
.preinc-table { width: 100%; border-collapse: collapse; font-size: 12.5px; min-width: 760px; }
.preinc-table th, .preinc-table td { padding: 9px 12px; text-align: left; border-bottom: 1px solid var(--border, var(--bg-hover)); white-space: nowrap; }
.preinc-table th { background: var(--bg-2, var(--bg-elevated)); font-weight: 600; color: var(--text-2); font-size: 11.5px; position: sticky; top: 0; }
.preinc-table th.num, .preinc-table td.num { text-align: right; }
.preinc-table tbody tr:hover { background: rgba(8,145,178,.04); }
.t-name { font-weight: 600; color: var(--text-1); }
.t-code { font-size: 10.5px; color: var(--text-2); }
.t-ind { font-size: 11px; color: var(--text-2); }
.num.strong { font-weight: 700; }
.up { color: var(--danger); } .down { color: var(--success); } .dim { color: var(--text-2); }
.src-tag { font-size: 10.5px; padding: 1px 6px; border-radius: 5px; }
.src-fc { background: rgba(124,58,237,.12); color: #7c3aed; }
.src-rp { background: rgba(8,145,178,.12); color: var(--cyan); }
.t-link { color: var(--cyan); text-decoration: none; font-size: 12px; }

/* 每日线索日志 */
.clue-log { margin-top: 18px; }
.clue-body { border: 1px solid var(--border, var(--border-light)); border-radius: var(--radius-lg, 12px); padding: 10px 14px; }
.clue-day { padding: 10px 0; border-bottom: 1px dashed var(--border, #eef2f7); }
.clue-day:last-child { border-bottom: none; }
.clue-date { font-size: 12.5px; font-weight: 700; color: var(--text-1); margin-bottom: 7px; }
.clue-cnt { font-size: 11px; font-weight: 600; color: var(--success); background: rgba(22,163,74,.1); padding: 1px 7px; border-radius: 10px; margin-left: 6px; }
.clue-items { display: flex; flex-wrap: wrap; gap: 7px; }
.clue-chip { display: inline-flex; align-items: center; gap: 6px; background: var(--bg-2, var(--bg-elevated)); border: 1px solid var(--border, var(--border-light)); border-radius: 8px; padding: 5px 9px; text-decoration: none; font-size: 12px; }
.clue-chip:hover { border-color: var(--cyan); }
.clue-chip b { color: var(--text-1); font-weight: 700; }
.clue-code { font-size: 10.5px; color: var(--text-2); }
.clue-brief { font-size: 11px; color: var(--cyan); }

.empty-card { padding: 40px 20px; text-align: center; color: var(--text-2); background: var(--bg-2, var(--bg-elevated)); border-radius: var(--radius-lg, 12px); }
.disclaimer { margin-top: 18px; font-size: 11.5px; line-height: 1.6; color: var(--text-3, #94a3b8); }

/* 移动端适配 */
@media (max-width: 768px) {
  .quarterly-wrap { padding: 14px 12px 50px; }
  .q-header { flex-direction: column; align-items: stretch; }
  .q-title-row { justify-content: space-between; }
  .q-tabs { flex: 1; }
  .q-tab { flex: 1; text-align: center; padding: 8px 10px; }
  .picks-grid { grid-template-columns: 1fr; }
  .funnel-flow { gap: 2px; }
  .fn-stage { min-width: 84px; }
}
</style>
