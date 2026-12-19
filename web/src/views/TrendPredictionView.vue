<template>
  <div class="tp-root">
    <!-- 顶部标题栏 -->
    <div class="tp-header">
      <div class="tp-header-left">
        <h1 class="tp-title">趋势预测 <span class="qf-en">Trend Forecast</span></h1>
        <span class="tp-subtitle">三维度(技术/情绪/信息)·曲线预测 · AI 研判 · 到期结算命中率</span>
      </div>
      <div class="tp-header-right">
        <span v-if="updatedAt" class="tp-updated">{{ updatedAt }}</span>
        <button class="tp-btn-refresh" :class="{ loading: refreshing }" @click="refresh" :disabled="refreshing">
          <svg v-if="!refreshing" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 2v6h-6"/><path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M3 22v-6h6"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/>
          </svg>
          <svg v-else class="spin" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 12a9 9 0 1 1-6.2-8.6"/>
          </svg>
          {{ refreshing ? '刷新中…' : '刷新' }}
        </button>
      </div>
    </div>

    <!-- 模式切换 -->
    <div class="tp-mode-tabs">
      <button class="tp-mode-tab" :class="{ active: mode === 'forecast' }" @click="switchMode('forecast')">今日预测</button>
      <button class="tp-mode-tab" :class="{ active: mode === 'accuracy' }" @click="switchMode('accuracy')">准确率</button>
      <button class="tp-mode-tab" :class="{ active: mode === 'history' }" @click="switchMode('history')">历史存档</button>
    </div>

    <!-- 今日预测 -->
    <div v-if="mode === 'forecast'">
      <div v-if="loading" class="tp-loading"><div class="tp-spinner"></div><span>计算趋势信号…(首次约 10s)</span></div>
      <div v-else-if="!forecast.index?.length" class="tp-empty"><p>暂无预测数据,点右上角刷新生成</p></div>
      <template v-else>
        <!-- 头条:上证指数 -->
        <section class="tp-headline" v-if="headline">
          <div class="tp-headline-main">
            <div class="tp-headline-id">
              <span class="tp-headline-name">{{ headline.name }}</span>
              <span class="tp-dir-badge" :class="dirClass(fdir(headline))">{{ dirLabel(fdir(headline)) }} {{ dirArrow(fdir(headline)) }}</span>
              <span class="tp-agree-tag" v-if="headline.agreement != null" :class="{ high: headline.agreement >= 0.99, low: headline.agreement < 0.5 }">
                {{ headline.agreement >= 0.99 ? '三维共振' : headline.agreement < 0.5 ? '维度分歧' : '部分一致' }} · {{ Math.round(headline.agreement*100) }}%
              </span>
            </div>
            <div class="tp-conf-row">
              <div class="tp-conf-gauge">
                <v-chart :option="gaugeOption(fconf(headline))" autoresize style="height:120px" />
              </div>
              <div class="tp-conf-meta">
                <span class="tp-conf-num">{{ fconf(headline) }}</span>
                <span class="tp-conf-label">置信度 · {{ strengthLabel(headline.strength) }} · 综合分 {{ headline.final_score ?? '-' }}</span>
                <span class="tp-vote">技术倾向 {{ voteLabel(headline.vote) }}</span>
              </div>
            </div>

            <!-- 三维度面板 -->
            <div class="tp-dim-panel" v-if="headline.dimensions_3">
              <div class="tp-dim-row" v-for="d in dimRows(headline)" :key="d.key">
                <div class="tp-dim-head">
                  <span class="tp-dim-name">{{ d.name }}</span>
                  <span class="tp-dim-score" :class="scoreClass(d.score)">{{ d.score ?? '-' }} <small>{{ d.label }}</small></span>
                </div>
                <div class="tp-dim-bar">
                  <div class="tp-dim-bar-mid"></div>
                  <div class="tp-dim-bar-fill" :class="scoreClass(d.score)" :style="dimFillStyle(d.score)"></div>
                </div>
                <div class="tp-dim-reasons" v-if="d.reasons?.length">
                  <span class="tp-dim-reason" v-for="(r,i) in d.reasons" :key="i">{{ r }}</span>
                </div>
              </div>
            </div>

            <div class="tp-outlook-row">
              <span class="tp-section-label">未来展望</span>
              <span class="tp-path-chip" v-if="headline.path">{{ headline.path }}</span>
              <span class="tp-outlook-chip" v-for="h in [['1d','1日'],['2d','2日']]" :key="h[0]"
                :class="dirClass(headline['outlook_'+h[0]])">
                {{ h[1] }}·{{ dirLabel(headline['outlook_'+h[0]]) }}
              </span>
            </div>
            <div class="tp-signals-row" v-if="headline.key_signals?.length">
              <span class="tp-section-label">关键信号</span>
              <span class="tp-signal-chip" v-for="(s,i) in headline.key_signals" :key="i">{{ s }}</span>
            </div>
            <div class="tp-levels-row" v-if="headline.levels">
              <span class="tp-section-label">关键位</span>
              <span class="tp-level"><em>支撑</em><b>{{ fmtPrice(headline.levels.support) }}</b></span>
              <span class="tp-level"><em>阻力</em><b>{{ fmtPrice(headline.levels.resistance) }}</b></span>
              <span class="tp-level"><em>ATR</em><b>{{ fmtPrice(headline.levels.atr) }}</b></span>
            </div>
          </div>

          <!-- 趋势曲线图 -->
          <div class="tp-curve-wrap">
            <div class="tp-curve-head">
              <span class="tp-section-label">趋势曲线 · 未来 2 日预测延伸</span>
              <span class="tp-curve-legend">
                <i class="lg lg-hist"></i>历史K线
                <i class="lg lg-fc" :class="dirClass(fdir(headline))"></i>预测K线
                <i class="lg lg-ma5"></i>MA5/20
              </span>
            </div>
            <v-chart v-if="headlineBars.length" :option="curveOption(headlineBars, headline)" autoresize style="height:300px" />
            <div v-else class="tp-curve-loading"><div class="tp-spinner sm"></div><span>加载曲线…</span></div>
          </div>

          <div class="tp-headline-narrative" v-if="headline.narrative">
            <span class="tp-section-label">AI 综合研判</span>
            <p>{{ headline.narrative }}</p>
          </div>
        </section>

        <!-- 其他指数(紧凑卡) -->
        <section class="tp-panel" v-if="otherIndices.length">
          <div class="tp-panel-head"><span class="tp-panel-title">其他指数</span><span class="tp-hint">点击查看曲线与原因</span></div>
          <div class="tp-card-grid">
            <div v-for="f in otherIndices" :key="f.code" class="tp-mini-card" @click="openDetail('index', f.code, f.name)">
              <div class="tp-mini-head">
                <span class="tp-mini-name">{{ f.name }}</span>
                <span class="tp-dir-badge sm" :class="dirClass(fdir(f))">{{ dirArrow(fdir(f)) }}</span>
              </div>
              <div class="tp-mini-conf">
                <div class="tp-mini-bar"><div class="tp-mini-bar-fill" :class="dirClass(fdir(f))" :style="{width: (fconf(f)||0)+'%'}"></div></div>
                <span class="tp-mini-conf-num">{{ fconf(f) }}</span>
              </div>
              <div class="tp-dim-dots" v-if="f.dimensions_3">
                <span class="tp-dim-dot" v-for="d in dimRows(f)" :key="d.key" :class="scoreClass(d.score)" :title="`${d.name}: ${d.score}`"></span>
              </div>
              <div class="tp-mini-outlook">
                <span :class="dirClass(f.outlook_1d)">1d</span><span :class="dirClass(f.outlook_2d)">2d</span><span class="tp-mini-path" v-if="f.path">{{ f.path }}</span>
              </div>
            </div>
          </div>
        </section>

        <!-- 板块趋势榜 -->
        <section class="tp-panel">
          <div class="tp-panel-head"><span class="tp-panel-title">板块趋势榜</span><span class="tp-badge info">{{ forecast.sectors?.length || 0 }} 个</span><span class="tp-hint">点击查看曲线与原因</span></div>
          <div v-if="!forecast.sectors?.length" class="tp-panel-empty">暂无板块数据(成分股缓存未预热)</div>
          <div v-else class="tp-sector-list">
            <div v-for="f in forecast.sectors" :key="f.code" class="tp-sector-row" @click="openDetail('sector', f.code, f.name)">
              <span class="tp-dir-badge sm" :class="dirClass(fdir(f))">{{ dirArrow(fdir(f)) }}</span>
              <span class="tp-sector-name">{{ f.name }}</span>
              <span class="tp-strength-tag" :class="dirClass(fdir(f))">{{ strengthLabel(f.strength) }}</span>
              <div class="tp-mini-bar grow"><div class="tp-mini-bar-fill" :class="dirClass(fdir(f))" :style="{width: (fconf(f)||0)+'%'}"></div></div>
              <span class="tp-mini-conf-num">{{ fconf(f) }}</span>
              <div class="tp-dim-dots inline" v-if="f.dimensions_3">
                <span class="tp-dim-dot" v-for="d in dimRows(f)" :key="d.key" :class="scoreClass(d.score)"></span>
              </div>
            </div>
          </div>
        </section>

        <!-- 个股多空榜 -->
        <section class="tp-panel">
          <div class="tp-panel-head"><span class="tp-panel-title">个股趋势榜</span><span class="tp-badge info">多 {{ forecast.stocks?.bull?.length || 0 }} · 空 {{ forecast.stocks?.bear?.length || 0 }}</span><span class="tp-hint">点击查看曲线与原因</span></div>
          <div class="tp-stock-cols">
            <div class="tp-stock-col">
              <div class="tp-stock-col-head up">看多 Top</div>
              <div v-for="f in (forecast.stocks?.bull||[])" :key="f.code" class="tp-stock-row" @click="openDetail('stock', f.code, f.name)">
                <span class="tp-dir-badge sm up">▲</span>
                <span class="tp-stock-name">{{ f.name }}</span>
                <span class="tp-stock-code">{{ f.code }}</span>
                <span class="tp-mini-conf-num up">{{ fconf(f) }}</span>
              </div>
              <div v-if="!(forecast.stocks?.bull?.length)" class="tp-panel-empty sm">无看多标的</div>
            </div>
            <div class="tp-stock-col">
              <div class="tp-stock-col-head down">看空 Top</div>
              <div v-for="f in (forecast.stocks?.bear||[])" :key="f.code" class="tp-stock-row" @click="openDetail('stock', f.code, f.name)">
                <span class="tp-dir-badge sm down">▼</span>
                <span class="tp-stock-name">{{ f.name }}</span>
                <span class="tp-stock-code">{{ f.code }}</span>
                <span class="tp-mini-conf-num down">{{ fconf(f) }}</span>
              </div>
              <div v-if="!(forecast.stocks?.bear?.length)" class="tp-panel-empty sm">无看空标的</div>
            </div>
          </div>
        </section>
      </template>
    </div>

    <!-- 准确率 -->
    <div v-if="mode === 'accuracy'">
      <div v-if="accLoading" class="tp-loading"><div class="tp-spinner"></div><span>统计准确率…</span></div>
      <div v-else class="tp-acc-wrap">
        <div class="tp-acc-overview">
          <div class="tp-acc-big">
            <span class="tp-acc-big-num" :class="hitRateClass(acc.hit_rate)">{{ acc.hit_rate == null ? '-' : Math.round(acc.hit_rate*100) + '%' }}</span>
            <span class="tp-acc-big-label">整体命中率<br><small>{{ acc.hit }} 命中 / {{ acc.decided }} 已判定 · {{ acc.open }} 待结算</small></span>
          </div>
          <div class="tp-acc-chart" v-if="(acc.recent_30d||[]).length">
            <v-chart :option="accLineOption(acc.recent_30d)" autoresize style="height:160px" />
          </div>
        </div>
        <div class="tp-acc-buckets">
          <div class="tp-acc-bucket">
            <div class="tp-acc-bucket-title">按标的</div>
            <div class="tp-acc-bucket-row" v-for="(v,k) in acc.by_kind" :key="k">
              <span class="tp-acc-key">{{ kindLabel(k) }}</span>
              <span class="tp-acc-val">{{ v.hit_rate == null ? '-' : Math.round(v.hit_rate*100)+'%' }}</span>
              <span class="tp-acc-sub">{{ v.hit }}/{{ v.decided }} · {{ v.total }}条</span>
            </div>
          </div>
          <div class="tp-acc-bucket">
            <div class="tp-acc-bucket-title">按置信度</div>
            <div class="tp-acc-bucket-row" v-for="(v,k) in acc.by_confidence" :key="k">
              <span class="tp-acc-key">{{ confLabel(k) }}</span>
              <span class="tp-acc-val">{{ v.hit_rate == null ? '-' : Math.round(v.hit_rate*100)+'%' }}</span>
              <span class="tp-acc-sub">{{ v.hit }}/{{ v.decided }}</span>
            </div>
          </div>
          <div class="tp-acc-bucket">
            <div class="tp-acc-bucket-title">按窗口</div>
            <div class="tp-acc-bucket-row" v-for="(v,k) in acc.by_horizon" :key="k">
              <span class="tp-acc-key">{{ k }}日</span>
              <span class="tp-acc-val">{{ v.hit_rate == null ? '-' : Math.round(v.hit_rate*100)+'%' }}</span>
              <span class="tp-acc-sub">{{ v.hit }}/{{ v.decided }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 历史存档 -->
    <div v-if="mode === 'history'">
      <div class="tp-date-bar">
        <div v-if="datesLoading" class="tp-date-bar-loading">加载历史…</div>
        <div v-else-if="!dates.length" class="tp-date-bar-empty">暂无历史存档,每日生成后将自动归档</div>
        <button v-for="d in dates" :key="d.date" class="tp-date-chip" :class="{ active: selectedDate === d.date }" @click="selectDate(d.date)">
          <span class="tp-date-chip-d">{{ fmtDate(d.date) }}</span>
          <span class="tp-date-chip-n">{{ d.count }}条</span>
        </button>
      </div>
      <div v-if="histLoading" class="tp-loading"><div class="tp-spinner"></div><span>回放历史…</span></div>
      <template v-else-if="selectedDate && (histHeadline || histForecast.sectors?.length || histForecast.stocks)">
        <!-- 头条:上证指数(存档回放,与今日预测同款) -->
        <section class="tp-headline" v-if="histHeadline">
          <div class="tp-headline-main">
            <div class="tp-headline-id">
              <span class="tp-headline-name">{{ histHeadline.name }}</span>
              <span class="tp-dir-badge" :class="dirClass(fdir(histHeadline))">{{ dirLabel(fdir(histHeadline)) }} {{ dirArrow(fdir(histHeadline)) }}</span>
              <span class="tp-agree-tag" v-if="histHeadline.agreement != null" :class="{ high: histHeadline.agreement >= 0.99, low: histHeadline.agreement < 0.5 }">
                {{ histHeadline.agreement >= 0.99 ? '三维共振' : histHeadline.agreement < 0.5 ? '维度分歧' : '部分一致' }} · {{ Math.round(histHeadline.agreement*100) }}%
              </span>
              <span class="tp-hist-outcome" :class="histHeadline.verified ? outcomeClass(histHeadline.outcome) : 'pending'">
                {{ histHeadline.verified ? outcomeLabel(histHeadline.outcome) : '待结算' }}<template v-if="histHeadline.verified && histHeadline.actual_return_pct != null"> {{ histHeadline.actual_return_pct>0?'+':'' }}{{ histHeadline.actual_return_pct.toFixed(2) }}%</template>
              </span>
            </div>
            <div class="tp-conf-row">
              <div class="tp-conf-gauge">
                <v-chart :option="gaugeOption(fconf(histHeadline))" autoresize style="height:120px" />
              </div>
              <div class="tp-conf-meta">
                <span class="tp-conf-num">{{ fconf(histHeadline) }}</span>
                <span class="tp-conf-label">置信度 · {{ strengthLabel(histHeadline.strength) }} · 综合分 {{ histHeadline.final_score ?? '-' }}</span>
                <span class="tp-vote">技术倾向 {{ voteLabel(histHeadline.vote) }}</span>
              </div>
            </div>

            <!-- 三维度面板 -->
            <div class="tp-dim-panel" v-if="histHeadline.dimensions_3">
              <div class="tp-dim-row" v-for="d in dimRows(histHeadline)" :key="d.key">
                <div class="tp-dim-head">
                  <span class="tp-dim-name">{{ d.name }}</span>
                  <span class="tp-dim-score" :class="scoreClass(d.score)">{{ d.score ?? '-' }} <small>{{ d.label }}</small></span>
                </div>
                <div class="tp-dim-bar">
                  <div class="tp-dim-bar-mid"></div>
                  <div class="tp-dim-bar-fill" :class="scoreClass(d.score)" :style="dimFillStyle(d.score)"></div>
                </div>
                <div class="tp-dim-reasons" v-if="d.reasons?.length">
                  <span class="tp-dim-reason" v-for="(r,i) in d.reasons" :key="i">{{ r }}</span>
                </div>
              </div>
            </div>

            <div class="tp-outlook-row">
              <span class="tp-section-label">未来展望</span>
              <span class="tp-path-chip" v-if="histHeadline.path">{{ histHeadline.path }}</span>
              <span class="tp-outlook-chip" v-for="h in [['1d','1日'],['2d','2日']]" :key="h[0]"
                :class="dirClass(histHeadline['outlook_'+h[0]])">
                {{ h[1] }}·{{ dirLabel(histHeadline['outlook_'+h[0]]) }}
              </span>
            </div>
            <div class="tp-signals-row" v-if="histHeadline.key_signals?.length">
              <span class="tp-section-label">关键信号</span>
              <span class="tp-signal-chip" v-for="(s,i) in histHeadline.key_signals" :key="i">{{ s }}</span>
            </div>
            <div class="tp-levels-row" v-if="histHeadline.levels">
              <span class="tp-section-label">关键位</span>
              <span class="tp-level"><em>支撑</em><b>{{ fmtPrice(histHeadline.levels.support) }}</b></span>
              <span class="tp-level"><em>阻力</em><b>{{ fmtPrice(histHeadline.levels.resistance) }}</b></span>
              <span class="tp-level"><em>ATR</em><b>{{ fmtPrice(histHeadline.levels.atr) }}</b></span>
            </div>
          </div>

          <!-- 趋势曲线(截止所选日,5日预测延伸) -->
          <div class="tp-curve-wrap">
            <div class="tp-curve-head">
              <span class="tp-section-label">趋势曲线 · {{ fmtDate(selectedDate) }} 预测延伸</span>
              <span class="tp-curve-legend">
                <i class="lg lg-hist"></i>历史K线
                <i class="lg lg-fc" :class="dirClass(fdir(histHeadline))"></i>预测K线
                <i class="lg lg-ma5"></i>MA5/20
              </span>
            </div>
            <v-chart v-if="histHeadlineBars.length" :option="curveOption(histHeadlineBars, histHeadline)" autoresize style="height:300px" />
            <div v-else class="tp-curve-loading"><div class="tp-spinner sm"></div><span>加载曲线…</span></div>
          </div>

          <div class="tp-headline-narrative" v-if="histHeadline.narrative">
            <span class="tp-section-label">AI 综合研判</span>
            <p>{{ histHeadline.narrative }}</p>
          </div>
        </section>

        <!-- 其他指数(紧凑卡) -->
        <section class="tp-panel" v-if="histOtherIndices.length">
          <div class="tp-panel-head"><span class="tp-panel-title">其他指数</span><span class="tp-hint">点击查看曲线与原因</span></div>
          <div class="tp-card-grid">
            <div v-for="f in histOtherIndices" :key="f.code" class="tp-mini-card" @click="openDetail('index', f.code, f.name, f)">
              <div class="tp-mini-head">
                <span class="tp-mini-name">{{ f.name }}</span>
                <span class="tp-dir-badge sm" :class="dirClass(fdir(f))">{{ dirArrow(fdir(f)) }}</span>
              </div>
              <div class="tp-mini-conf">
                <div class="tp-mini-bar"><div class="tp-mini-bar-fill" :class="dirClass(fdir(f))" :style="{width: (fconf(f)||0)+'%'}"></div></div>
                <span class="tp-mini-conf-num">{{ fconf(f) }}</span>
              </div>
              <div class="tp-dim-dots" v-if="f.dimensions_3">
                <span class="tp-dim-dot" v-for="d in dimRows(f)" :key="d.key" :class="scoreClass(d.score)" :title="`${d.name}: ${d.score}`"></span>
              </div>
              <div class="tp-mini-outcome">
                <span class="tp-hist-outcome sm" :class="f.verified ? outcomeClass(f.outcome) : 'pending'">{{ f.verified ? outcomeLabel(f.outcome) : '待结算' }}<template v-if="f.verified && f.actual_return_pct != null"> {{ f.actual_return_pct>0?'+':'' }}{{ f.actual_return_pct.toFixed(2) }}%</template></span>
              </div>
            </div>
          </div>
        </section>

        <!-- 板块趋势榜 -->
        <section class="tp-panel" v-if="histForecast.sectors?.length">
          <div class="tp-panel-head"><span class="tp-panel-title">板块趋势榜</span><span class="tp-badge info">{{ histForecast.sectors.length }} 个</span><span class="tp-hint">点击查看曲线与原因</span></div>
          <div class="tp-sector-list">
            <div v-for="f in histForecast.sectors" :key="f.code" class="tp-sector-row" @click="openDetail('sector', f.code, f.name, f)">
              <span class="tp-dir-badge sm" :class="dirClass(fdir(f))">{{ dirArrow(fdir(f)) }}</span>
              <span class="tp-sector-name">{{ f.name }}</span>
              <span class="tp-strength-tag" :class="dirClass(fdir(f))">{{ strengthLabel(f.strength) }}</span>
              <div class="tp-mini-bar grow"><div class="tp-mini-bar-fill" :class="dirClass(fdir(f))" :style="{width: (fconf(f)||0)+'%'}"></div></div>
              <span class="tp-mini-conf-num">{{ fconf(f) }}</span>
              <span class="tp-hist-outcome sm" :class="f.verified ? outcomeClass(f.outcome) : 'pending'">{{ f.verified ? outcomeLabel(f.outcome) : '待结' }}<template v-if="f.verified && f.actual_return_pct != null"> {{ f.actual_return_pct>0?'+':'' }}{{ f.actual_return_pct.toFixed(2) }}%</template></span>
            </div>
          </div>
        </section>

        <!-- 个股多空榜 -->
        <section class="tp-panel" v-if="histForecast.stocks">
          <div class="tp-panel-head"><span class="tp-panel-title">个股趋势榜</span><span class="tp-badge info">多 {{ histForecast.stocks.bull?.length || 0 }} · 空 {{ histForecast.stocks.bear?.length || 0 }}</span><span class="tp-hint">点击查看曲线与原因</span></div>
          <div class="tp-stock-cols">
            <div class="tp-stock-col">
              <div class="tp-stock-col-head up">看多 Top</div>
              <div v-for="f in (histForecast.stocks.bull||[])" :key="f.code" class="tp-stock-row" @click="openDetail('stock', f.code, f.name, f)">
                <span class="tp-dir-badge sm up">▲</span>
                <span class="tp-stock-name">{{ f.name }}</span>
                <span class="tp-stock-code">{{ f.code }}</span>
                <span class="tp-mini-conf-num up">{{ fconf(f) }}</span>
                <span class="tp-hist-outcome sm" :class="f.verified ? outcomeClass(f.outcome) : 'pending'">{{ f.verified ? outcomeLabel(f.outcome) : '待结' }}<template v-if="f.verified && f.actual_return_pct != null"> {{ f.actual_return_pct>0?'+':'' }}{{ f.actual_return_pct.toFixed(2) }}%</template></span>
              </div>
              <div v-if="!(histForecast.stocks.bull?.length)" class="tp-panel-empty sm">无看多标的</div>
            </div>
            <div class="tp-stock-col">
              <div class="tp-stock-col-head down">看空 Top</div>
              <div v-for="f in (histForecast.stocks.bear||[])" :key="f.code" class="tp-stock-row" @click="openDetail('stock', f.code, f.name, f)">
                <span class="tp-dir-badge sm down">▼</span>
                <span class="tp-stock-name">{{ f.name }}</span>
                <span class="tp-stock-code">{{ f.code }}</span>
                <span class="tp-mini-conf-num down">{{ fconf(f) }}</span>
                <span class="tp-hist-outcome sm" :class="f.verified ? outcomeClass(f.outcome) : 'pending'">{{ f.verified ? outcomeLabel(f.outcome) : '待结' }}<template v-if="f.verified && f.actual_return_pct != null"> {{ f.actual_return_pct>0?'+':'' }}{{ f.actual_return_pct.toFixed(2) }}%</template></span>
              </div>
              <div v-if="!(histForecast.stocks.bear?.length)" class="tp-panel-empty sm">无看空标的</div>
            </div>
          </div>
        </section>
      </template>
      <div v-else-if="selectedDate" class="tp-empty"><p>该日无存档</p></div>
    </div>

    <!-- 详情弹窗 -->
    <div v-if="detailOpen" class="tp-modal-mask" @click.self="closeDetail">
      <div class="tp-modal">
        <div class="tp-modal-head">
          <div class="tp-modal-title">
            <span>{{ detail?.name || detailCode }}</span>
            <span v-if="detail" class="tp-dir-badge sm" :class="dirClass(fdir(detail))">{{ dirLabel(fdir(detail)) }} {{ dirArrow(fdir(detail)) }}</span>
            <span class="tp-modal-kind">{{ kindLabel(detailKind) }}</span>
          </div>
          <button class="tp-modal-close" @click="closeDetail">✕</button>
        </div>
        <div v-if="detailLoading" class="tp-loading"><div class="tp-spinner"></div><span>加载三维度与信息面…</span></div>
        <div v-else-if="detail" class="tp-modal-body">
          <div class="tp-modal-conf">
            <span class="tp-conf-num sm">{{ fconf(detail) }}</span>
            <span class="tp-conf-label">置信度 · 综合分 {{ detail.final_score ?? '-' }} · 一致性 {{ detail.agreement != null ? Math.round(detail.agreement*100)+'%' : '-' }}</span>
          </div>
          <!-- 曲线 -->
          <div class="tp-curve-wrap modal">
            <div class="tp-curve-head">
              <span class="tp-section-label">趋势曲线 · 未来 2 日预测延伸</span>
            </div>
            <v-chart v-if="detailBars.length" :option="curveOption(detailBars, detail)" autoresize style="height:280px" />
          </div>
          <!-- 三维度 -->
          <div class="tp-dim-panel" v-if="detail.dimensions_3">
            <div class="tp-dim-row" v-for="d in dimRows(detail)" :key="d.key">
              <div class="tp-dim-head">
                <span class="tp-dim-name">{{ d.name }}</span>
                <span class="tp-dim-score" :class="scoreClass(d.score)">{{ d.score ?? '-' }} <small>{{ d.label }}</small></span>
              </div>
              <div class="tp-dim-bar">
                <div class="tp-dim-bar-mid"></div>
                <div class="tp-dim-bar-fill" :class="scoreClass(d.score)" :style="dimFillStyle(d.score)"></div>
              </div>
              <div class="tp-dim-reasons" v-if="d.reasons?.length">
                <span class="tp-dim-reason" v-for="(r,i) in d.reasons" :key="i">{{ r }}</span>
              </div>
              <!-- 信息面证据(详情完整模式才有) -->
              <div class="tp-evidence" v-if="d.key === 'info' && d.evidence">
                <div class="tp-ev-col" v-if="d.evidence.cls?.length">
                  <span class="tp-ev-title">财联社电报</span>
                  <a v-for="(it,i) in d.evidence.cls" :key="'c'+i" class="tp-ev-item" :href="it.url||'#'" target="_blank" :class="evClass(it.sentiment)">
                    <span class="tp-ev-sent">{{ evMark(it.sentiment) }}</span>{{ it.title }}
                  </a>
                </div>
                <div class="tp-ev-col" v-if="d.evidence.news?.length">
                  <span class="tp-ev-title">个股新闻</span>
                  <a v-for="(it,i) in d.evidence.news" :key="'n'+i" class="tp-ev-item" :href="it.url||'#'" target="_blank" :class="evClass(it.sentiment)">
                    <span class="tp-ev-sent">{{ evMark(it.sentiment) }}</span>{{ it.title }}
                  </a>
                </div>
                <div class="tp-ev-col" v-if="d.evidence.web?.length">
                  <span class="tp-ev-title">外部搜索</span>
                  <a v-for="(it,i) in d.evidence.web" :key="'w'+i" class="tp-ev-item" :href="it.url||'#'" target="_blank">
                    <span class="tp-ev-site">{{ it.site }}</span>{{ it.title }}
                  </a>
                </div>
                <div class="tp-ev-col" v-if="d.evidence.reports">
                  <span class="tp-ev-title">研报覆盖</span>
                  <span class="tp-ev-item static">{{ d.evidence.reports }} 篇</span>
                </div>
              </div>
            </div>
          </div>
          <!-- 关键位 + 展望 -->
          <div class="tp-modal-foot">
            <div class="tp-levels-row" v-if="detail.levels">
              <span class="tp-section-label">关键位</span>
              <span class="tp-level"><em>支撑</em><b>{{ fmtPrice(detail.levels.support) }}</b></span>
              <span class="tp-level"><em>阻力</em><b>{{ fmtPrice(detail.levels.resistance) }}</b></span>
              <span class="tp-level"><em>ATR</em><b>{{ fmtPrice(detail.levels.atr) }}</b></span>
            </div>
            <div class="tp-outlook-row">
              <span class="tp-section-label">展望</span>
              <span class="tp-path-chip" v-if="detail.path">{{ detail.path }}</span>
              <span class="tp-outlook-chip" v-for="h in [['1d','1日'],['2d','2日']]" :key="h[0]" :class="dirClass(detail['outlook_'+h[0]])">{{ h[1] }}·{{ dirLabel(detail['outlook_'+h[0]]) }}</span>
            </div>
          </div>
          <div class="tp-headline-narrative" v-if="detail.narrative">
            <span class="tp-section-label">AI 综合研判</span>
            <p>{{ detail.narrative }}</p>
          </div>
          <button v-if="detailKind === 'stock'" class="tp-btn-stock" @click="goStock(detailCode)">进入个股详情页 →</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'
import VChart from '../charts'
import * as TA from '../utils/indicators.js'

const router = useRouter()
const mode = ref('forecast')
const loading = ref(false)
const refreshing = ref(false)
const forecast = ref({})
const updatedAt = ref('')

const acc = ref({})
const accLoading = ref(false)

const dates = ref([])
const datesLoading = ref(false)
const selectedDate = ref('')
const histForecast = ref({})
const histLoading = ref(false)

// 头条曲线 bars
const headlineBars = ref([])
// 历史头条曲线 bars(截止所选日,不泄漏未来 K 线)
const histHeadlineBars = ref([])

// 详情弹窗
const detailOpen = ref(false)
const detailLoading = ref(false)
const detail = ref(null)
const detailBars = ref([])
const detailKind = ref('index')
const detailCode = ref('')

const headline = computed(() => forecast.value.index?.[0] || null)
const otherIndices = computed(() => (forecast.value.index || []).slice(1))

// 历史回放(与 forecast 同形状,数据来自存档记录)
const histHeadline = computed(() => histForecast.value.index?.[0] || null)
const histOtherIndices = computed(() => (histForecast.value.index || []).slice(1))

// ── 字段读取(final_* 优先,回退技术面)──
const fdir = f => f?.final_direction || f?.direction
const fconf = f => f?.final_confidence ?? f?.confidence ?? 0

// ── 格式化 ──
const dirClass = d => d === 'up' ? 'up' : d === 'down' ? 'down' : 'flat'
const dirLabel = d => d === 'up' ? '偏多' : d === 'down' ? '偏空' : '震荡'
const dirArrow = d => d === 'up' ? '▲' : d === 'down' ? '▼' : '●'
const strengthLabel = s => s === 'strong' ? '强' : s === 'moderate' ? '中' : '弱'
const voteLabel = v => v == null ? '-' : (v > 0 ? '+' : '') + (v * 100).toFixed(0)
const kindLabel = k => ({ index: '指数', sector: '板块', stock: '个股' }[k] || k)
const confLabel = k => ({ high: '高(≥70)', mid: '中(50-69)', low: '低(<50)' }[k] || k)
const outcomeLabel = o => ({ hit: '命中', miss: '未中', neutral: '平', open: '待结' }[o] || o)
const outcomeClass = o => o === 'hit' ? 'hit' : o === 'miss' ? 'miss' : 'neutral'
const hitRateClass = r => r == null ? '' : r >= 0.6 ? 'up' : r >= 0.5 ? 'flat' : 'down'
const fmtPrice = v => v == null ? '-' : Number(v).toFixed(2)
const fmtVol = v => (v == null || isNaN(v)) ? '-' : (v / 1e4).toFixed(0) + '万'
const fmtDate = d => d ? d.slice(5) : ''

// ── 三维度 ──
const dimRows = f => {
  const d = f?.dimensions_3
  if (!d) return []
  return [
    { key: 'technical', name: '技术面', score: d.technical?.score, label: d.technical?.label, reasons: d.technical?.reasons, evidence: null },
    { key: 'sentiment', name: '情绪面', score: d.sentiment?.score, label: d.sentiment?.label, reasons: d.sentiment?.reasons, evidence: null },
    { key: 'info', name: '信息面', score: d.info?.score, label: d.info?.label, reasons: d.info?.reasons, evidence: d.info?.evidence },
  ]
}
const scoreClass = s => s == null ? '' : s >= 55 ? 'up' : s <= 45 ? 'down' : 'flat'
const dimFillStyle = s => {
  if (s == null) return { width: '0%' }
  // 双向条:50 为中点,>50 向右(红),<50 向左(绿)
  if (s >= 50) return { left: '50%', width: (s - 50) + '%' }
  return { width: (50 - s) + '%' }
}
const evClass = s => s === 'positive' ? 'up' : s === 'negative' ? 'down' : ''
const evMark = s => s === 'positive' ? '↑' : s === 'negative' ? '↓' : '·'

// ── 图表:仪表盘 ──
const gaugeOption = (conf) => ({
  series: [{
    type: 'gauge', startAngle: 200, endAngle: -20, min: 0, max: 100,
    radius: '95%', center: ['50%', '65%'],
    progress: { show: true, width: 12, roundCap: true,
      itemStyle: { color: conf >= 70 ? '#dc2626' : conf >= 50 ? '#f59e0b' : '#64748b' } },
    axisLine: { lineStyle: { width: 12, color: [[1, '#34465f']] } },
    pointer: { show: false }, axisTick: { show: false },
    splitLine: { show: false }, axisLabel: { show: false },
    detail: { valueAnimation: true, fontSize: 22, fontWeight: 700, offsetCenter: [0, '10%'],
      formatter: '{value}', color: '#eaf0fc' },
    data: [{ value: conf || 0 }],
  }],
})

// ── 图表:准确率折线 ──
const accLineOption = (recent) => ({
  grid: { left: 36, right: 16, top: 16, bottom: 28 },
  tooltip: { trigger: 'axis', formatter: p => `${p[0].name}<br/>命中率 ${p[0].value == null ? '-' : Math.round(p[0].value*100)+'%'}<br/>${p[0].data?.n}条` },
  xAxis: { type: 'category', data: recent.map(r => fmtDate(r.date)), axisLabel: { fontSize: 10, color: '#64748b' } },
  yAxis: { type: 'value', max: 1, axisLabel: { formatter: v => Math.round(v*100)+'%', fontSize: 10, color: '#64748b' }, splitLine: { lineStyle: { color: '#34465f' } } },
  series: [{
    type: 'line', smooth: true, symbol: 'circle', symbolSize: 5,
    data: recent.map(r => ({ value: r.hit_rate, n: r.n })),
    lineStyle: { color: '#2563eb', width: 2 }, itemStyle: { color: '#2563eb' },
    areaStyle: { color: 'rgba(37,99,235,0.08)' },
    markLine: { silent: true, symbol: 'none', lineStyle: { color: '#94a3b8', type: 'dashed' },
      data: [{ yAxis: 0.5, label: { formatter: '50%', fontSize: 10, color: '#94a3b8' } }] },
  }],
})

// ── 图表:趋势曲线(K线 + 2日预测K线,与指数详情同款)──
const CUP = '#dc2626', CDOWN = '#16a34a', CGRID = '#eef1f5', CAXIS = '#8a94a6'
const curveOption = (bars, fc) => {
  if (!bars?.length || !fc) return {}
  const N = Math.min(bars.length, 60)
  const hist = bars.slice(-N)
  const dates = hist.map(b => (b.date || '').slice(5))
  const future = ['D+1', 'D+2']
  const xData = [...dates, ...future]
  const nHist = dates.length

  const lastClose = Number(hist[hist.length - 1].close)
  const dir = fdir(fc)
  const conf = fconf(fc) || 50
  const levels = fc.levels || {}
  const atr = Number(levels.atr) || (lastClose * 0.02)

  // 预测斜率:final_score(0-100,50中点)连续方向 + ATR 真实波动,避免分类方向 flat 画成平线
  const drift = fc.final_score != null ? (fc.final_score - 50) / 50
    : (dir === 'up' ? 0.5 : dir === 'down' ? -0.5 : 0)
  const atrPct = atr / lastClose
  let dailyPct = drift * atrPct * 0.8
  dailyPct = Math.max(-0.03, Math.min(0.03, dailyPct)) // 单日 ±3% 上限
  // 近端偏 outlook_1d、远端偏 outlook_2d,让路径弯曲(先扬后抑/先抑后扬)
  const nearUp = fc.outlook_1d === 'up' ? 1 : fc.outlook_1d === 'down' ? -1 : 0
  const farUp = fc.outlook_2d === 'up' ? 1 : fc.outlook_2d === 'down' ? -1 : 0
  // 置信度越低 -> 预测K线影线越长(不确定体现在 candle 自身)
  const rangeBase = atr * (1.2 - (conf / 100) * 0.8)

  // 生成 2 根预测 K 线 [open, close, low, high]
  let prevClose = lastClose
  const fcCandles = []
  for (let i = 1; i <= 2; i++) {
    const bend = (nearUp * (1 - i / 3) + farUp * (i / 3)) * atrPct * 0.4
    const dayPct = Math.max(-0.03, Math.min(0.03, dailyPct + bend))
    const close = prevClose * (1 + dayPct)
    const open = prevClose
    const wig = rangeBase * (0.5 + 0.3 * Math.abs(Math.sin(i * 1.7)))
    const high = Math.max(open, close) + wig * (0.3 + 0.2 * Math.abs(Math.cos(i * 2.1)))
    const low = Math.min(open, close) - wig * (0.3 + 0.2 * Math.abs(Math.sin(i * 1.3)))
    fcCandles.push([+open.toFixed(2), +close.toFixed(2), +low.toFixed(2), +high.toFixed(2)])
    prevClose = close
  }

  // 单 candlestick series:历史实心 + 预测半透明(per-item itemStyle,避免多 series 簇式布局)
  const candleData = hist.map(b => ({ value: [Number(b.open), Number(b.close), Number(b.low), Number(b.high)] }))
    .concat(fcCandles.map(c => ({ value: c, itemStyle: { color: CUP + '66', color0: CDOWN + '66', borderColor: CUP, borderColor0: CDOWN } })))
  const closes = hist.map(b => Number(b.close))
  const ma5 = TA.MA(closes, 5).concat(new Array(2).fill(null))
  const ma20 = TA.MA(closes, 20).concat(new Array(2).fill(null))
  // 量能预测:近 5 日均量 × 衰减微扰,颜色跟随预测K线方向(半透明)
  const recentVol = hist.slice(-5).map(b => Number(b.volume || 0))
  const avgVol = recentVol.length ? recentVol.reduce((a, b) => a + b, 0) / recentVol.length : 0
  const fcVol = fcCandles.map((c, i) => Math.round(avgVol * (0.85 + 0.12 * Math.abs(Math.sin(i * 2.3))) * (c[1] >= c[0] ? 1.05 : 0.95)))
  const vol = hist.map(b => Number(b.volume || 0)).concat(fcVol)
  const fcColor = drift > 0.02 ? CUP : drift < -0.02 ? CDOWN : CAXIS

  return {
    backgroundColor: 'transparent', animation: false,
    tooltip: { trigger: 'axis', axisPointer: { type: 'cross', link: [{ xAxisIndex: 'all' }] },
      backgroundColor: '#101a2a', borderColor: CGRID, textStyle: { color: '#eaf0fc', fontSize: 11 },
      formatter: ps => {
        if (!ps?.length) return ''
        const idx = ps[0].dataIndex
        const isFuture = idx >= nHist
        let html = `<div style="font-weight:600;margin-bottom:2px">${isFuture ? '预测 ' : ''}${ps[0].axisValue}</div>`
        // OHLC 直接取本地 candleData(value=[open,close,low,high]),不依赖 ECharts p.data 结构
        const item = candleData[idx]
        if (item && item.value) {
          const d = item.value
          const c = d[1] >= d[0] ? CUP : CDOWN
          html += `<div style="color:${c}">开 <b>${fmtPrice(d[0])}</b>&nbsp; 收 <b>${fmtPrice(d[1])}</b><br/>低 <b>${fmtPrice(d[2])}</b>&nbsp; 高 <b>${fmtPrice(d[3])}</b></div>`
        }
        for (const p of ps) {
          if (p.seriesName === '量' && p.value != null) {
            html += `<div>${p.marker}量 <b>${fmtVol(p.value)}</b></div>`
          } else if ((p.seriesName === 'MA5' || p.seriesName === 'MA20') && p.value != null) {
            html += `<div>${p.marker}${p.seriesName} <b>${Number(p.value).toFixed(2)}</b></div>`
          }
        }
        return html
      } },
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    grid: [
      { left: 8, right: 16, top: 12, height: '62%', containLabel: true },
      { left: 8, right: 16, top: '78%', height: '14%', containLabel: true },
    ],
    xAxis: [
      { type: 'category', data: xData, gridIndex: 0, boundaryGap: true,
        axisLine: { lineStyle: { color: CGRID } }, axisLabel: { show: false } },
      { type: 'category', data: xData, gridIndex: 1, boundaryGap: true,
        axisLine: { lineStyle: { color: CGRID } },
        axisLabel: { color: CAXIS, fontSize: 10, interval: Math.floor(nHist / 6) } },
    ],
    yAxis: [
      { scale: true, gridIndex: 0, splitLine: { lineStyle: { color: CGRID } },
        axisLabel: { color: CAXIS, fontSize: 10, formatter: v => Number(v).toFixed(0) }, axisLine: { show: false } },
      { scale: true, gridIndex: 1, splitNumber: 2, splitLine: { show: false },
        axisLabel: { color: CAXIS, fontSize: 9, formatter: v => fmtVol(v) }, axisLine: { show: false } },
    ],
    dataZoom: [{ type: 'inside', xAxisIndex: [0, 1], start: Math.max(0, 100 - 70 / xData.length * 100) }],
    series: [
      // K 线(历史实心 + 预测半透明,单 series per-item itemStyle)
      { name: 'K', type: 'candlestick', data: candleData, xAxisIndex: 0, yAxisIndex: 0,
        itemStyle: { color: CUP, color0: CDOWN, borderColor: CUP, borderColor0: CDOWN },
        markLine: { silent: true, symbol: 'none',
          lineStyle: { color: fcColor, type: 'dotted', width: 1, opacity: 0.6 },
          data: [
            levels.support != null ? { yAxis: Number(levels.support), label: { formatter: '支撑 ' + fmtPrice(levels.support), fontSize: 10, color: CDOWN, position: 'start' } } : null,
            levels.resistance != null ? { yAxis: Number(levels.resistance), label: { formatter: '阻力 ' + fmtPrice(levels.resistance), fontSize: 10, color: CUP, position: 'start' } } : null,
          ].filter(Boolean) },
        markArea: { silent: true, itemStyle: { color: fcColor + '0c' },
          data: [[{ xAxis: xData[nHist] }, { xAxis: xData[xData.length - 1] }]] } },
      { name: 'MA5', type: 'line', data: ma5, xAxisIndex: 0, yAxisIndex: 0,
        showSymbol: false, lineStyle: { color: '#f59e0b', width: 1, opacity: 0.8 } },
      { name: 'MA20', type: 'line', data: ma20, xAxisIndex: 0, yAxisIndex: 0,
        showSymbol: false, lineStyle: { color: '#a855f7', width: 1, opacity: 0.8 } },
      { name: '量', type: 'bar', data: vol, xAxisIndex: 1, yAxisIndex: 1,
        itemStyle: { color: p => {
          const i = p.dataIndex
          if (i < nHist && hist[i]) return Number(hist[i].close) >= Number(hist[i].open) ? CUP + '99' : CDOWN + '99'
          const cd = fcCandles[i - nHist]
          return cd ? (cd[1] >= cd[0] ? CUP + '66' : CDOWN + '66') : CDOWN + '99'
        } } },
    ],
  }
}

// ── 数据加载 ──
async function loadHeadlineBars() {
  if (!headline.value) return
  try {
    const { data } = await axios.get(`/api/trend/bars/index/${headline.value.code}`)
    headlineBars.value = data.bars || []
  } catch (e) { console.debug('headline bars failed', e) }
}
async function loadForecast(silent = false) {
  if (!silent) loading.value = true
  try {
    const { data } = await axios.get('/api/trend/forecast')
    forecast.value = data
    updatedAt.value = data.generated_at ? new Date(data.generated_at).toLocaleString('zh-CN') : ''
    loadHeadlineBars()
  } catch (e) {
    console.error('trend forecast failed', e)
  } finally {
    loading.value = false
  }
}
async function refresh() {
  refreshing.value = true
  try {
    const { data } = await axios.get('/api/trend/forecast', { params: { refresh: true } })
    forecast.value = data
    updatedAt.value = data.generated_at ? new Date(data.generated_at).toLocaleString('zh-CN') : ''
    loadHeadlineBars()
  } catch (e) {
    console.error('trend refresh failed', e)
  } finally {
    refreshing.value = false
  }
}
async function loadAccuracy() {
  accLoading.value = true
  try {
    const { data } = await axios.get('/api/trend/accuracy')
    acc.value = data
  } catch (e) { console.error('trend accuracy failed', e) }
  finally { accLoading.value = false }
}
async function loadDates() {
  datesLoading.value = true
  try {
    const { data } = await axios.get('/api/trend/history')
    dates.value = data.dates || []
    if (dates.value.length && !selectedDate.value) selectDate(dates.value[0].date)
  } catch (e) { console.error('trend dates failed', e) }
  finally { datesLoading.value = false }
}
async function selectDate(d) {
  selectedDate.value = d
  histLoading.value = true
  histHeadlineBars.value = []
  try {
    const { data } = await axios.get('/api/trend/history', { params: { date: d } })
    histForecast.value = data || {}
    loadHistHeadlineBars()
  } catch (e) {
    console.error('trend history failed', e)
    histForecast.value = {}
  } finally {
    histLoading.value = false
  }
}
async function loadHistHeadlineBars() {
  if (!histHeadline.value) return
  try {
    const { data } = await axios.get(`/api/trend/bars/index/${histHeadline.value.code}`,
      { params: { to_date: selectedDate.value, count: 240 } })
    // 回放只画到预测日:截断未来 K 线
    histHeadlineBars.value = (data.bars || []).filter(b => (b.date || '').slice(0, 10) <= selectedDate.value)
  } catch (e) { console.debug('hist headline bars failed', e) }
}
function switchMode(m) {
  mode.value = m
  if (m === 'accuracy' && !acc.value.total) loadAccuracy()
  if (m === 'history' && !dates.value.length) loadDates()
}
function goStock(code) {
  router.push({ path: `/stock/${code}` })
}

// ── 详情弹窗 ──
async function openDetail(kind, code, name, rec = null) {
  detailKind.value = kind
  detailCode.value = code
  detailOpen.value = true
  detailLoading.value = true
  detail.value = rec || null
  detailBars.value = []
  // sector 的 code 即名称;bars 端点 sector 用名称
  const barsCode = kind === 'sector' ? (name || code) : code
  try {
    if (rec) {
      // 历史回放:直接用存档记录(已是 forecast 形状),不重算、不触网;
      // bars 截止预测日(to_date),曲线不泄漏未来 K 线。
      const barsRes = await axios.get(`/api/trend/bars/${kind}/${encodeURIComponent(barsCode)}`,
        { params: { to_date: selectedDate.value, count: 240 } })
      detailBars.value = (barsRes.data?.bars || [])
        .filter(b => (b.date || '').slice(0, 10) <= selectedDate.value)
    } else {
      const detailParams = kind === 'sector' ? { name: name || code } : {}
      const [barsRes, detailRes] = await Promise.all([
        axios.get(`/api/trend/bars/${kind}/${encodeURIComponent(barsCode)}`),
        axios.get(`/api/trend/forecast/${kind}/${encodeURIComponent(code)}`, { params: detailParams }),
      ])
      detailBars.value = barsRes.data?.bars || []
      detail.value = detailRes.data?.forecast || null
    }
  } catch (e) {
    console.error('trend detail failed', e)
  } finally {
    detailLoading.value = false
  }
}
function closeDetail() {
  detailOpen.value = false
}

onMounted(() => loadForecast())
</script>

<style scoped>
.tp-root { padding: 16px; max-width: 1100px; margin: 0 auto; }
.tp-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; flex-wrap: wrap; gap: 8px; }
.tp-title { font-size: 20px; font-weight: 700; color: var(--text-1); margin: 0; }
.tp-subtitle { font-size: 12px; color: var(--text-3); margin-left: 8px; }
.tp-updated { font-size: 11px; color: var(--text-3); margin-right: 8px; }
.tp-btn-refresh { display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; border: 1px solid var(--border); background: var(--bg-surface); border-radius: 8px; font-size: 12px; color: var(--text-2); cursor: pointer; }
.tp-btn-refresh:hover { background: var(--bg-hover); }
.tp-btn-refresh.loading { opacity: 0.6; cursor: wait; }
.spin { animation: tp-spin 0.8s linear infinite; }
@keyframes tp-spin { to { transform: rotate(360deg); } }

.tp-mode-tabs { display: flex; gap: 4px; margin-bottom: 16px; border-bottom: 1px solid var(--border); }
.tp-mode-tab { padding: 8px 16px; border: none; background: none; font-size: 13px; color: var(--text-3); cursor: pointer; border-bottom: 2px solid transparent; }
.tp-mode-tab.active { color: var(--accent); border-bottom-color: var(--accent); font-weight: 600; }

.tp-loading, .tp-empty { display: flex; align-items: center; justify-content: center; gap: 10px; padding: 48px; color: var(--text-3); font-size: 13px; }
.tp-spinner { width: 22px; height: 22px; border: 2px solid var(--border); border-top-color: var(--accent); border-radius: 50%; animation: tp-spin 0.8s linear infinite; }
.tp-spinner.sm { width: 16px; height: 16px; }

/* 头条 */
.tp-headline { background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; margin-bottom: 16px; }
.tp-headline-main { margin-bottom: 14px; }
.tp-headline-id { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
.tp-headline-name { font-size: 18px; font-weight: 700; color: var(--text-1); }
.tp-agree-tag { font-size: 11px; padding: 2px 8px; border-radius: 10px; background: var(--bg-hover); color: var(--text-3); }
.tp-agree-tag.high { background: rgba(220,38,38,0.1); color: var(--up); }
.tp-agree-tag.low { background: rgba(245,158,11,0.12); color: var(--warning); }
.tp-conf-row { display: flex; gap: 16px; align-items: center; margin-bottom: 14px; }
.tp-conf-gauge { width: 160px; }
.tp-conf-meta { display: flex; flex-direction: column; gap: 2px; }
.tp-conf-num { font-size: 28px; font-weight: 700; color: var(--text-1); }
.tp-conf-num.sm { font-size: 22px; }
.tp-conf-label { font-size: 12px; color: var(--text-3); }
.tp-vote { font-size: 11px; color: var(--text-2); }
.tp-section-label { font-size: 11px; color: var(--text-3); margin-right: 8px; }
.tp-outlook-row, .tp-signals-row, .tp-levels-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 8px; }
.tp-outlook-chip { font-size: 11px; padding: 2px 8px; border-radius: 10px; background: var(--bg-hover); }
.tp-outlook-chip.up { background: rgba(220,38,38,0.1); color: var(--up); }
.tp-outlook-chip.down { background: rgba(22,163,74,0.1); color: var(--down); }
.tp-outlook-chip.flat { background: var(--bg-hover); color: var(--text-3); }
.tp-path-chip { font-size: 12px; font-weight: 600; padding: 2px 10px; border-radius: 10px; background: linear-gradient(135deg, rgba(220,38,38,0.12), rgba(37,99,235,0.12)); color: var(--text-1); border: 1px solid var(--border); }
.tp-mini-path { font-size: 10px; color: var(--text-2); }
.tp-signal-chip { font-size: 11px; padding: 2px 8px; border-radius: 10px; background: var(--accent-dim); color: var(--accent); }
.tp-level { font-size: 11px; color: var(--text-2); }
.tp-level em { color: var(--text-3); font-style: normal; margin-right: 3px; }
.tp-level b { color: var(--text-1); font-weight: 600; margin-right: 10px; }
.tp-headline-narrative { background: var(--bg-hover); border-radius: 8px; padding: 12px; margin-top: 12px; }
.tp-headline-narrative p { margin: 6px 0 0; font-size: 13px; line-height: 1.7; color: var(--text-2); }

/* 三维度面板 */
.tp-dim-panel { display: flex; flex-direction: column; gap: 10px; background: var(--bg-hover); border-radius: 8px; padding: 12px; margin-bottom: 12px; }
.tp-dim-row { display: flex; flex-direction: column; gap: 4px; }
.tp-dim-head { display: flex; justify-content: space-between; align-items: baseline; }
.tp-dim-name { font-size: 12px; font-weight: 600; color: var(--text-2); }
.tp-dim-score { font-size: 14px; font-weight: 700; }
.tp-dim-score small { font-size: 10px; font-weight: 400; color: var(--text-3); margin-left: 3px; }
.tp-dim-score.up { color: var(--up); }
.tp-dim-score.down { color: var(--down); }
.tp-dim-score.flat { color: var(--text-3); }
.tp-dim-bar { position: relative; height: 8px; background: var(--bg-card); border-radius: 4px; overflow: hidden; }
.tp-dim-bar-mid { position: absolute; left: 50%; top: 0; bottom: 0; width: 1px; background: var(--text-3); opacity: 0.4; z-index: 2; }
.tp-dim-bar-fill { position: absolute; top: 0; bottom: 0; border-radius: 4px; z-index: 1; }
.tp-dim-bar-fill.up { background: var(--up); }
.tp-dim-bar-fill.down { background: var(--down); left: 0; }
.tp-dim-bar-fill.flat { background: var(--text-3); }
.tp-dim-reasons { display: flex; flex-wrap: wrap; gap: 4px; }
.tp-dim-reason { font-size: 10px; padding: 1px 6px; border-radius: 8px; background: var(--bg-card); color: var(--text-3); border: 1px solid var(--border); }

/* 三维小圆点(卡片用) */
.tp-dim-dots { display: flex; gap: 3px; margin-top: 4px; }
.tp-dim-dots.inline { margin-top: 0; margin-left: 4px; }
.tp-dim-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--text-3); }
.tp-dim-dot.up { background: var(--up); }
.tp-dim-dot.down { background: var(--down); }
.tp-dim-dot.flat { background: var(--text-3); opacity: 0.4; }

/* 曲线图 */
.tp-curve-wrap { background: var(--bg-hover); border-radius: 8px; padding: 10px 12px 6px; margin-bottom: 12px; }
.tp-curve-wrap.modal { background: var(--bg-card); border: 1px solid var(--border); }
.tp-curve-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px; }
.tp-curve-legend { font-size: 10px; color: var(--text-3); display: flex; align-items: center; gap: 8px; }
.tp-curve-legend .lg { display: inline-block; width: 14px; height: 2px; margin-right: 2px; vertical-align: middle; }
.tp-curve-legend .lg-hist { background: var(--accent); }
.tp-curve-legend .lg-fc { background: var(--text-3); }
.tp-curve-legend .lg-fc.up { background: var(--up); }
.tp-curve-legend .lg-fc.down { background: var(--down); }
.tp-curve-legend .lg-ma5 { width: 14px; height: 0; border-top: 2px solid #f59e0b; border-bottom: 1px solid #a855f7; }
.tp-curve-loading { display: flex; align-items: center; justify-content: center; gap: 8px; height: 200px; color: var(--text-3); font-size: 12px; }

/* 方向徽章 */
.tp-dir-badge { font-size: 13px; font-weight: 600; padding: 3px 10px; border-radius: 12px; }
.tp-dir-badge.up { background: rgba(220,38,38,0.12); color: var(--up); }
.tp-dir-badge.down { background: rgba(22,163,74,0.12); color: var(--down); }
.tp-dir-badge.flat { background: var(--bg-hover); color: var(--text-3); }
.tp-dir-badge.sm { font-size: 11px; padding: 2px 6px; }

/* 面板 */
.tp-panel { background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; margin-bottom: 14px; }
.tp-panel-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; flex-wrap: wrap; }
.tp-panel-title { font-size: 14px; font-weight: 600; color: var(--text-1); }
.tp-badge { font-size: 11px; padding: 2px 8px; border-radius: 10px; }
.tp-badge.info { background: var(--accent-dim); color: var(--accent); }
.tp-hint { font-size: 11px; color: var(--text-3); margin-left: auto; }
.tp-panel-empty { font-size: 12px; color: var(--text-3); padding: 16px; text-align: center; }
.tp-panel-empty.sm { padding: 10px; }

/* 指数卡 */
.tp-card-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 10px; }
.tp-mini-card { border: 1px solid var(--border); border-radius: 8px; padding: 10px; cursor: pointer; transition: border-color 0.15s; }
.tp-mini-card:hover { border-color: var(--accent); }
.tp-mini-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
.tp-mini-name { font-size: 13px; font-weight: 600; color: var(--text-1); }
.tp-mini-conf { display: flex; align-items: center; gap: 6px; }
.tp-mini-bar { flex: 1; height: 6px; background: var(--bg-hover); border-radius: 3px; overflow: hidden; }
.tp-mini-bar.grow { flex: 1; }
.tp-mini-bar-fill { height: 100%; }
.tp-mini-bar-fill.up { background: var(--up); }
.tp-mini-bar-fill.down { background: var(--down); }
.tp-mini-bar-fill.flat { background: var(--text-3); }
.tp-mini-conf-num { font-size: 12px; font-weight: 600; color: var(--text-1); min-width: 22px; text-align: right; }
.tp-mini-conf-num.up { color: var(--up); }
.tp-mini-conf-num.down { color: var(--down); }
.tp-mini-outlook { display: flex; gap: 6px; font-size: 10px; margin-top: 4px; }
.tp-mini-outlook span.up { color: var(--up); }
.tp-mini-outlook span.down { color: var(--down); }
.tp-mini-outlook span.flat { color: var(--text-3); }

/* 板块榜 */
.tp-sector-list { display: flex; flex-direction: column; gap: 4px; }
.tp-sector-row { display: flex; align-items: center; gap: 8px; padding: 7px 8px; border-radius: 6px; font-size: 13px; cursor: pointer; }
.tp-sector-row:hover { background: var(--bg-hover); }
.tp-sector-name { flex: 0 0 90px; color: var(--text-1); font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tp-strength-tag { font-size: 10px; padding: 1px 6px; border-radius: 8px; }
.tp-strength-tag.up { background: rgba(220,38,38,0.1); color: var(--up); }
.tp-strength-tag.down { background: rgba(22,163,74,0.1); color: var(--down); }
.tp-strength-tag.flat { background: var(--bg-hover); color: var(--text-3); }

/* 个股榜 */
.tp-stock-cols { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.tp-stock-col-head { font-size: 12px; font-weight: 600; padding: 4px 8px; margin-bottom: 4px; border-radius: 6px; }
.tp-stock-col-head.up { color: var(--up); background: rgba(220,38,38,0.06); }
.tp-stock-col-head.down { color: var(--down); background: rgba(22,163,74,0.06); }
.tp-stock-row { display: flex; align-items: center; gap: 6px; padding: 6px 8px; border-radius: 6px; cursor: pointer; font-size: 13px; }
.tp-stock-row:hover { background: var(--bg-hover); }
.tp-stock-name { flex: 1; color: var(--text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tp-stock-code { font-size: 11px; color: var(--text-3); }

/* 准确率 */
.tp-acc-overview { display: flex; gap: 16px; background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; margin-bottom: 14px; flex-wrap: wrap; align-items: center; }
.tp-acc-big { display: flex; align-items: center; gap: 14px; }
.tp-acc-big-num { font-size: 40px; font-weight: 700; line-height: 1; }
.tp-acc-big-num.up { color: var(--up); }
.tp-acc-big-num.down { color: var(--down); }
.tp-acc-big-num.flat { color: var(--text-3); }
.tp-acc-big-label { font-size: 13px; color: var(--text-2); }
.tp-acc-big-label small { color: var(--text-3); font-size: 11px; }
.tp-acc-chart { flex: 1; min-width: 280px; }
.tp-acc-buckets { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
.tp-acc-bucket { background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; }
.tp-acc-bucket-title { font-size: 13px; font-weight: 600; color: var(--text-1); margin-bottom: 8px; }
.tp-acc-bucket-row { display: flex; align-items: center; gap: 8px; padding: 4px 0; font-size: 12px; }
.tp-acc-key { flex: 0 0 70px; color: var(--text-2); }
.tp-acc-val { font-weight: 600; color: var(--text-1); min-width: 44px; }
.tp-acc-sub { font-size: 11px; color: var(--text-3); }

/* 历史 */
.tp-date-bar { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 14px; }
.tp-date-bar-loading, .tp-date-bar-empty { font-size: 12px; color: var(--text-3); padding: 8px; }
.tp-date-chip { border: 1px solid var(--border); background: var(--bg-surface); border-radius: 8px; padding: 6px 10px; cursor: pointer; display: flex; flex-direction: column; align-items: center; gap: 2px; }
.tp-date-chip.active { border-color: var(--accent); background: var(--accent-dim); }
.tp-date-chip-d { font-size: 12px; font-weight: 600; color: var(--text-1); }
.tp-date-chip-n { font-size: 10px; color: var(--text-3); }
.tp-hist-list { background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; padding: 8px 14px; }
.tp-hist-row { display: flex; align-items: center; gap: 8px; padding: 7px 0; border-bottom: 1px solid var(--border); font-size: 13px; }
.tp-hist-row:last-child { border-bottom: none; }
.tp-hist-name { flex: 1; color: var(--text-1); }
.tp-hist-kind { font-size: 11px; color: var(--text-3); padding: 1px 6px; background: var(--bg-hover); border-radius: 8px; }
.tp-hist-outcome { font-size: 12px; font-weight: 600; min-width: 80px; text-align: right; }
.tp-hist-outcome.hit { color: var(--up); }
.tp-hist-outcome.miss { color: var(--down); }
.tp-hist-outcome.neutral { color: var(--text-3); }
.tp-hist-outcome.pending { color: var(--text-3); font-weight: 400; }
/* 紧凑结算徽标(历史卡/行用) */
.tp-hist-outcome.sm { font-size: 10px; font-weight: 600; min-width: 0; padding: 1px 6px; border-radius: 8px; background: var(--bg-hover); white-space: nowrap; }
.tp-hist-outcome.sm.hit { background: rgba(220,38,38,0.12); color: var(--up); }
.tp-hist-outcome.sm.miss { background: rgba(22,163,74,0.12); color: var(--down); }
.tp-hist-outcome.sm.neutral { background: var(--bg-hover); color: var(--text-3); }
.tp-hist-outcome.sm.pending { background: var(--bg-hover); color: var(--text-3); font-weight: 400; }
.tp-mini-outcome { margin-top: 4px; }

/* 详情弹窗 */
.tp-modal-mask { position: fixed; inset: 0; background: rgba(15,23,42,0.5); z-index: 1000; display: flex; align-items: flex-start; justify-content: center; padding: 24px 12px; overflow-y: auto; }
.tp-modal { background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; width: 100%; max-width: 760px; padding: 16px 18px; box-shadow: 0 12px 40px rgba(0,0,0,0.2); }
.tp-modal-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; padding-bottom: 10px; border-bottom: 1px solid var(--border); }
.tp-modal-title { display: flex; align-items: center; gap: 8px; font-size: 16px; font-weight: 700; color: var(--text-1); flex-wrap: wrap; }
.tp-modal-kind { font-size: 11px; color: var(--text-3); padding: 1px 6px; background: var(--bg-hover); border-radius: 8px; font-weight: 400; }
.tp-modal-close { border: none; background: none; font-size: 16px; color: var(--text-3); cursor: pointer; padding: 4px 8px; border-radius: 6px; }
.tp-modal-close:hover { background: var(--bg-hover); }
.tp-modal-body { display: flex; flex-direction: column; gap: 12px; }
.tp-modal-conf { display: flex; align-items: baseline; gap: 10px; }
.tp-modal-foot { display: flex; flex-direction: column; gap: 6px; }
.tp-btn-stock { align-self: flex-start; padding: 6px 12px; border: 1px solid var(--accent); background: var(--accent-dim); color: var(--accent); border-radius: 8px; font-size: 12px; cursor: pointer; }

/* 信息面证据 */
.tp-evidence { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px; margin-top: 6px; }
.tp-ev-col { display: flex; flex-direction: column; gap: 4px; }
.tp-ev-title { font-size: 11px; font-weight: 600; color: var(--text-3); }
.tp-ev-item { font-size: 11px; color: var(--text-2); line-height: 1.5; text-decoration: none; padding: 3px 6px; border-radius: 4px; display: flex; gap: 4px; align-items: flex-start; }
.tp-ev-item:hover { background: var(--bg-hover); }
.tp-ev-item.up .tp-ev-sent { color: var(--up); }
.tp-ev-item.down .tp-ev-sent { color: var(--down); }
.tp-ev-item.static { color: var(--text-3); cursor: default; }
.tp-ev-sent { flex: 0 0 12px; font-weight: 700; }
.tp-ev-site { font-size: 9px; color: var(--text-3); background: var(--bg-hover); padding: 0 4px; border-radius: 3px; flex: 0 0 auto; margin-top: 1px; }

@media (max-width: 640px) {
  .tp-stock-cols { grid-template-columns: 1fr; }
  .tp-conf-gauge { width: 140px; }
  .tp-curve-legend { display: none; }
}
</style>
