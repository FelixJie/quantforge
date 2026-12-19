<template>
  <div class="admin-view">

    <!-- ── 页头（全站统一双语眉批）──────────────────────────────── -->
    <div class="qf-page-head">
      <div>
        <div class="qf-title">管理后台 <span class="qf-en">Admin Console</span></div>
        <p class="qf-desc">全站运营视角：用户与活跃、AI 用量与费用、数据源授权与推送链路。仅管理员可见。</p>
      </div>
      <div class="qf-actions">
        <button class="hdr-refresh" @click="loadAll" :disabled="loading">
          <svg :class="['ri', { spin: loading }]" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 2v6h-6"/><path d="M3 12a9 9 0 0 1 15-6.7L21 8"/>
            <path d="M3 22v-6h6"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/>
          </svg>
          {{ loading ? '加载中…' : '刷新' }}
        </button>
      </div>
    </div>

    <!-- ── 顶部指标卡片 ────────────────────────────────────────── -->
    <div class="metric-grid">
      <!-- 用户 -->
      <div class="mc">
        <div class="mc-icon mc-blue">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
        </div>
        <div class="mc-body">
          <div class="mc-label">注册用户</div>
          <div class="mc-val">{{ overview.user_count ?? '—' }}</div>
          <div class="mc-sub">管理员 {{ overview.admin_count ?? 0 }}</div>
        </div>
      </div>
      <!-- 今日活跃 -->
      <div class="mc mc-accent">
        <div class="mc-icon mc-green">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
        </div>
        <div class="mc-body">
          <div class="mc-label">
            今日活跃
            <span v-if="overview.dau != null" class="delta" :class="deltaClass">{{ deltaText }}</span>
          </div>
          <div class="mc-val">{{ overview.dau ?? '—' }}</div>
          <div class="mc-sub">周活 {{ overview.wau ?? 0 }} · 月活 {{ overview.mau ?? 0 }}</div>
        </div>
      </div>
      <!-- 在线 -->
      <div class="mc mc-online">
        <div class="mc-icon mc-emerald">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="3"/></svg>
        </div>
        <div class="mc-body">
          <div class="mc-label">当前在线</div>
          <div class="mc-val">{{ onlineUsers.length }}</div>
          <div class="mc-sub mc-online-names">
            <template v-if="onlineUsers.length">
              <span v-for="u in onlineUsers.slice(0,4)" :key="u.username" class="online-pip">{{ u.username }}</span>
              <span v-if="onlineUsers.length > 4" class="mc-sub">+{{ onlineUsers.length - 4 }}</span>
            </template>
            <span v-else>暂无在线 · 今日活跃 {{ overview.dau ?? 0 }} 人</span>
          </div>
        </div>
      </div>
      <!-- 粘性 -->
      <div class="mc">
        <div class="mc-icon mc-purple">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20V10"/><path d="M18 20V4"/><path d="M6 20v-4"/></svg>
        </div>
        <div class="mc-body">
          <div class="mc-label">用户粘性</div>
          <div class="mc-val">{{ overview.stickiness != null ? (overview.stickiness * 100).toFixed(0) + '%' : '—' }}</div>
          <div class="mc-sub">DAU / MAU</div>
        </div>
      </div>
      <!-- LLM -->
      <div class="mc">
        <div class="mc-icon mc-orange">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
        </div>
        <div class="mc-body">
          <div class="mc-label">LLM 调用</div>
          <div class="mc-val">{{ overview.total_calls ?? '—' }}</div>
          <div class="mc-sub">累计次数</div>
        </div>
      </div>
      <!-- Token -->
      <div class="mc">
        <div class="mc-icon mc-cyan">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><polyline points="13 2 13 9 20 9"/></svg>
        </div>
        <div class="mc-body">
          <div class="mc-label">Token 用量</div>
          <div class="mc-val">{{ fmtK((overview.total_input_tokens||0)+(overview.total_output_tokens||0)) }}</div>
          <div class="mc-sub">入 {{ fmtK(overview.total_input_tokens) }} · 出 {{ fmtK(overview.total_output_tokens) }}</div>
        </div>
      </div>
      <!-- 费用 -->
      <div class="mc mc-cost">
        <div class="mc-icon mc-red">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg>
        </div>
        <div class="mc-body">
          <div class="mc-label">预估费用</div>
          <div class="mc-val">{{ fmtUsd(overview.total_cost_usd) }}</div>
          <svg v-if="costSpark.pts" class="mc-spark" viewBox="0 0 120 24" preserveAspectRatio="none">
            <polyline class="spark-area" :points="costSpark.area" />
            <polyline class="spark-line" :points="costSpark.pts" />
          </svg>
          <div v-else class="mc-sub">近 14 天趋势</div>
        </div>
      </div>
      <!-- 自选 -->
      <div class="mc">
        <div class="mc-icon mc-blue">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z"/></svg>
        </div>
        <div class="mc-body">
          <div class="mc-label">自选股总数</div>
          <div class="mc-val">{{ overview.watchlist_total ?? '—' }}</div>
          <div class="mc-sub">跨所有账号</div>
        </div>
      </div>
    </div>

    <!-- ── 分类导航（两级：分组 → 该组下的页签）─────────────────── -->
    <div class="grp-nav">
      <div class="grp-nav-scroll">
        <div class="qf-seg">
          <button v-for="g in visibleGroups" :key="g.key"
                  :class="['qf-seg-item', { active: activeGroup === g.key }]"
                  @click="selectGroup(g.key)">
            <span class="grp-ico">{{ g.icon }}</span>{{ g.label }}
            <span v-if="g.key === 'user' && onlineUsers.length" class="grp-dot"></span>
          </button>
        </div>
      </div>
    </div>
    <div class="tab-nav">
      <div class="tab-nav-scroll">
        <button v-for="t in groupTabs" :key="t.key"
                :class="['tab-btn', { active: tab === t.key }]"
                @click="tab = t.key">
          {{ t.label }}
          <span v-if="t.key === 'users' && onlineUsers.length" class="tab-badge">{{ onlineUsers.length }} 在线</span>
        </button>
      </div>
    </div>

    <!-- ══════════════════ 活跃统计 ══════════════════════════════ -->
    <div v-if="tab === 'activity'" class="content-area">

      <!-- DAU 趋势 -->
      <div class="card chart-card">
        <div class="card-head">
          <span class="card-title">每日活跃趋势（DAU）</span>
          <div class="seg-group">
            <button v-for="d in [7, 30, 90]" :key="d"
                    :class="['seg', { active: actDays === d }]"
                    @click="setActDays(d)">{{ d }}天</button>
          </div>
        </div>
        <svg v-if="dauChart.pts" class="dau-svg" :viewBox="`0 0 ${dauW} ${dauH}`" preserveAspectRatio="none">
          <defs>
            <linearGradient id="dauGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="var(--accent)" stop-opacity="0.18"/>
              <stop offset="100%" stop-color="var(--accent)" stop-opacity="0"/>
            </linearGradient>
          </defs>
          <polyline class="dau-area" :points="dauChart.area" fill="url(#dauGrad)" stroke="none"/>
          <polyline class="dau-line" :points="dauChart.pts" />
        </svg>
        <div v-else class="chart-empty">暂无数据</div>
        <div class="chart-foot">
          <span>{{ activity.dau_series[0]?.day?.slice(5) }}</span>
          <span class="chart-peak">峰值 {{ dauChart.max }} 人</span>
          <span>{{ activity.dau_series.at(-1)?.day?.slice(5) }}</span>
        </div>
      </div>

      <!-- 查询量级 + 小时分布 -->
      <div class="two-col" v-if="queryDist.volume?.total || queryDist.hourly?.length">
        <!-- 量级摘要 -->
        <div class="card" v-if="queryDist.volume?.total">
          <div class="card-head"><span class="card-title">请求量统计</span>
            <div class="seg-group">
              <button v-for="d in [7, 30, 90]" :key="d"
                      :class="['seg', { active: queryDays === d }]"
                      @click="setQueryDays(d)">{{ d }}天</button>
            </div>
          </div>
          <div class="vol-grid">
            <div class="vol-item">
              <div class="vol-label">总请求量</div>
              <div class="vol-val">{{ queryDist.volume.total.toLocaleString() }}</div>
            </div>
            <div class="vol-item">
              <div class="vol-label">日均</div>
              <div class="vol-val">{{ queryDist.volume.daily_avg }}</div>
            </div>
            <div class="vol-item">
              <div class="vol-label">单日峰值</div>
              <div class="vol-val">{{ queryDist.volume.peak }}</div>
              <div class="vol-sub">{{ queryDist.volume.peak_day?.slice(5) }}</div>
            </div>
            <div class="vol-item" :class="queryDist.volume.week_over_week_pct >= 0 ? 'vol-up' : 'vol-down'">
              <div class="vol-label">周环比</div>
              <div class="vol-val">{{ queryDist.volume.week_over_week_pct >= 0 ? '+' : '' }}{{ queryDist.volume.week_over_week_pct }}%</div>
              <div class="vol-sub">{{ queryDist.volume.recent_7d }} vs {{ queryDist.volume.prev_7d }}</div>
            </div>
          </div>
        </div>

        <!-- 小时分布 -->
        <div class="card" v-if="queryDist.hourly?.length">
          <div class="card-head"><span class="card-title">请求量 · 24小时分布</span>
            <span class="card-meta">峰值 {{ peakHour }}:00 · {{ peakHourEvents }} 次</span>
          </div>
          <div class="hour-chart">
            <div v-for="h in queryDist.hourly" :key="h.hour" class="hc-col"
                 :title="`${h.hour}:00 — ${h.events} 次`">
              <div class="hc-bar" :class="{ peak: h.hour === peakHour }"
                   :style="{ height: hourBarH(h.events) + '%' }"></div>
              <span class="hc-x">{{ h.hour % 6 === 0 ? String(h.hour).padStart(2,'0') : '' }}</span>
            </div>
          </div>
        </div>
      </div>

      <!-- 功能热度 + 留存 -->
      <div class="two-col">
        <div class="card">
          <div class="card-head">
            <span class="card-title">功能热度</span>
            <span class="card-meta">近 {{ activity.window_days }} 天</span>
          </div>
          <div v-for="f in activity.by_feature" :key="f.feature" class="heat-row">
            <span class="heat-name">{{ f.feature }}</span>
            <div class="heat-track">
              <div class="heat-fill" :style="{ width: heatPct(f.events) + '%' }"></div>
            </div>
            <span class="heat-num">{{ f.events }}<span class="heat-u">·{{ f.users }}人</span></span>
          </div>
          <div v-if="!activity.by_feature?.length" class="empty-state">暂无活跃记录</div>
        </div>

        <div class="card">
          <div class="card-head">
            <span class="card-title">新增 / 次日留存</span>
            <span class="card-meta">近 14 天</span>
          </div>
          <table class="tbl compact">
            <thead><tr><th>日期</th><th class="r">新增</th><th class="r">次日留存</th><th class="r">留存率</th></tr></thead>
            <tbody>
              <tr v-for="r in retentionRows" :key="r.day">
                <td class="mono muted">{{ r.day.slice(5) }}</td>
                <td class="r bold">{{ r.new_users }}</td>
                <td class="r">{{ r.retained_d1 }}</td>
                <td class="r" :class="{ muted: !r.new_users }">
                  {{ r.new_users ? r.retention_d1_pct + '%' : '—' }}
                </td>
              </tr>
              <tr v-if="!retentionRows.length"><td colspan="4" class="empty-state">暂无新增</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- ══════════════════ 用户与自选 ══════════════════════════════ -->
    <div v-if="tab === 'users'" class="content-area">
      <div class="card no-pad">
        <div class="toolbar">
          <input v-model="userQuery" class="search-box" placeholder="搜索账号 / 邮箱…" />
          <div class="filter-pills">
            <button :class="['pill', { active: userFilter==='all' }]" @click="userFilter='all'">全部 {{ users.length }}</button>
            <button :class="['pill', { active: userFilter==='online' }]" @click="userFilter='online'">
              <span class="pill-dot"></span>在线 {{ onlineUsers.length }}
            </button>
            <button :class="['pill', { active: userFilter==='today' }]" @click="userFilter='today'">今日活跃 {{ todayCount }}</button>
          </div>
          <span class="toolbar-count">显示 {{ displayUsers.length }} / {{ users.length }}</span>
        </div>
        <div class="tbl-wrap">
          <table class="tbl">
            <thead>
              <tr>
                <th :class="thCls('username')" @click="sortUsers('username')">账号{{ sortInd('username') }}</th>
                <th>角色</th>
                <th :class="thCls('last_seen')" @click="sortUsers('last_seen')">在线状态{{ sortInd('last_seen') }}</th>
                <th :class="[...thCls('days_30',true), 'hide-mobile']" @click="sortUsers('days_30')">活跃天(30d){{ sortInd('days_30') }}</th>
                <th :class="thCls('watchlist',true)" @click="sortUsers('watchlist')">自选股{{ sortInd('watchlist') }}</th>
                <th :class="thCls('calls',true)" @click="sortUsers('calls')">调用{{ sortInd('calls') }}</th>
                <th class="r hide-mobile">入 token</th>
                <th class="r hide-mobile">出 token</th>
                <th :class="[...thCls('cost',true), 'hide-mobile']" @click="sortUsers('cost')">费用{{ sortInd('cost') }}</th>
                <th :class="[...thCls('created'), 'hide-mobile']" @click="sortUsers('created')">注册{{ sortInd('created') }}</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="u in displayUsers" :key="u.id" :class="{ 'row-online': isOnline(u.username) }">
                <td>
                  <div class="user-cell">
                    <span v-if="isOnline(u.username)" class="live-dot"></span>
                    <span class="bold">{{ u.username }}</span>
                  </div>
                  <div class="user-email">{{ u.phone || u.email || '' }}</div>
                </td>
                <td>
                  <span v-if="u.is_super" class="badge super">超管</span>
                  <span v-else-if="u.is_admin" class="badge admin">管理员</span>
                  <span v-else class="badge">普通</span>
                </td>
                <td>
                  <span v-if="isOnline(u.username)" class="status-online" :title="'最近心跳 ' + fmtTime(u.activity?.last_seen)">● 在线中{{ onlineDurText(u.username) }}</span>
                  <span v-else-if="u.activity?.active_today" class="status-today">今日活跃<span class="today-time">{{ fmtHM(u.activity?.today_last_seen || u.activity?.last_seen) }}</span></span>
                  <span v-else class="muted mono text-xs">{{ fmtTime(u.activity?.last_seen) || '—' }}</span>
                </td>
                <td class="r hide-mobile">{{ u.activity?.days_30 || 0 }}</td>
                <td class="r">{{ u.watchlist_count }}</td>
                <td class="r">{{ u.tokens.calls }}</td>
                <td class="r hide-mobile">{{ fmtK(u.tokens.input_tokens) }}</td>
                <td class="r hide-mobile">{{ fmtK(u.tokens.output_tokens) }}</td>
                <td class="r hide-mobile">{{ fmtUsd(u.tokens.cost_usd) }}</td>
                <td class="muted text-xs hide-mobile">{{ fmtDate(u.created_at) }}</td>
                <td class="row-actions">
                  <button class="act-btn" @click="openWatchlist(u)">自选</button>
                  <button class="act-btn" @click="openUserChats(u)">对话</button>
                  <template v-if="isSuper">
                    <button v-if="u.env_admin" class="act-btn muted" disabled>锁定</button>
                    <button v-else-if="u.username === myUsername" class="act-btn muted" disabled>本人</button>
                    <button v-else-if="u.is_admin" class="act-btn danger"
                            :disabled="adminBusyId === u.id" @click="toggleAdmin(u, false)">撤权</button>
                    <button v-else class="act-btn"
                            :disabled="adminBusyId === u.id" @click="toggleAdmin(u, true)">设管</button>
                  </template>
                </td>
              </tr>
              <tr v-if="!displayUsers.length && !loading">
                <td colspan="11" class="empty-state">{{ userQuery ? '没有匹配的用户' : '暂无用户' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- ══════════════════ 管理员配置 ══════════════════════════════ -->
    <div v-if="tab === 'admins'" class="content-area">
      <div class="card">
        <div class="card-head"><span class="card-title">添加管理员</span></div>
        <p class="hint-text">按用户名添加管理员，未注册账号也可预授权（登录后即生效）。仅超级管理员可操作。</p>
        <div class="form-row">
          <input v-model="newAdmin" class="form-input" placeholder="输入用户名，如 zhangsan"
                 @keyup.enter="addAdmin" :disabled="adminCfgBusy" />
          <button class="btn-primary" @click="addAdmin" :disabled="adminCfgBusy || !newAdmin.trim()">
            {{ adminCfgBusy ? '添加中…' : '设为管理员' }}
          </button>
        </div>
        <div v-if="adminCfgMsg" :class="['form-msg', adminCfgMsgType]">{{ adminCfgMsg }}</div>
      </div>

      <div class="card no-pad">
        <div class="card-head" style="padding:14px 16px 0">
          <span class="card-title">当前管理员</span>
          <span class="card-meta">共 {{ adminList.length }} 个</span>
        </div>
        <table class="tbl compact" style="margin-top:8px">
          <thead><tr><th>用户名</th><th>级别</th><th>来源</th><th>状态</th><th></th></tr></thead>
          <tbody>
            <tr v-for="a in adminList" :key="a.username">
              <td class="bold">{{ a.username }}</td>
              <td><span :class="['badge', a.super ? 'super' : 'admin']">{{ a.super ? '超级管理员' : '管理员' }}</span></td>
              <td class="muted">{{ a.super ? '系统最高' : (a.locked ? '内置/环境' : '后台配置') }}</td>
              <td class="muted">{{ a.registered ? '已注册' : '预授权' }}</td>
              <td class="row-actions">
                <button v-if="a.super || a.locked" class="act-btn muted" disabled>锁定</button>
                <button v-else-if="a.username === myUsername" class="act-btn muted" disabled>本人</button>
                <button v-else class="act-btn danger" :disabled="adminCfgBusy" @click="removeAdmin(a)">撤销</button>
              </td>
            </tr>
            <tr v-if="!adminList.length && !loading"><td colspan="5" class="empty-state">暂无管理员</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ══════════════════ AI 对话 ══════════════════════════════════ -->
    <div v-if="tab === 'chats'" class="content-area">
      <div class="card no-pad">
        <div v-if="chatFilterUser" class="filter-notice">
          正在查看 <strong>{{ chatFilterUser }}</strong> 的对话
          <button class="link-btn" @click="clearChatFilter">查看全部</button>
        </div>
        <table class="tbl">
          <thead><tr><th>账号</th><th>会话标题</th><th class="r">消息数</th><th>开始</th><th>最近</th><th></th></tr></thead>
          <tbody>
            <tr v-for="s in chatSessions" :key="s.session_id">
              <td class="bold">{{ s.username || '匿名' }}</td>
              <td>{{ s.title }}</td>
              <td class="r">{{ s.message_count }}</td>
              <td class="muted mono text-xs">{{ fmtTime(s.first_ts) }}</td>
              <td class="muted mono text-xs">{{ fmtTime(s.last_ts) }}</td>
              <td><button class="act-btn" @click="openChat(s)">查看</button></td>
            </tr>
            <tr v-if="!chatSessions.length && !loading"><td colspan="6" class="empty-state">暂无对话记录</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ══════════════════ AI 荐股 ══════════════════════════════════ -->
    <div v-if="tab === 'aipicks'" class="content-area">
      <div class="card">
        <div class="card-head">
          <span class="card-title">AI 每日荐股</span>
          <span v-if="apStatus.running" class="status-badge running">● 生成中</span>
          <span v-else-if="apStatus.has_current_slot" class="status-badge done">已生成</span>
          <span v-else class="status-badge idle">待生成</span>
        </div>
        <p class="hint-text">例行荐股由后台计划任务自动生成（工作日午盘 11:35 / 收盘后 15:05），对外页面只读最新结果。</p>
        <div class="ap-status-grid">
          <div class="ap-kv"><div class="ap-k">当前时段</div><div class="ap-v">{{ apStatus.slot_label || '—' }}</div></div>
          <div class="ap-kv"><div class="ap-k">最新生成</div><div class="ap-v">{{ apStatus.generated_at ? fmtTime(apStatus.generated_at) : '—' }}</div></div>
          <div class="ap-kv"><div class="ap-k">荐股数</div><div class="ap-v">{{ apStatus.pick_count ?? '—' }}</div></div>
          <div class="ap-kv"><div class="ap-k">扫描覆盖</div><div class="ap-v">{{ apStatus.kline_cached_codes ?? '—' }} / {{ apStatus.market_codes ?? '—' }}</div></div>
        </div>
        <div class="form-row">
          <select v-model="apStrategy" class="form-select" :disabled="apBusy || apStatus.running" @change="onAiStrategyChange">
            <option v-for="s in apStrategies" :key="s.key" :value="s.key">{{ s.label }}</option>
          </select>
          <button class="btn-primary" @click="refreshAiPicks" :disabled="apBusy || apStatus.running">
            {{ apBusy || apStatus.running ? '生成中…' : '立即重跑' }}
          </button>
        </div>
        <div v-if="apMsg" :class="['form-msg', apMsgType]">{{ apMsg }}</div>
      </div>

      <div class="card no-pad">
        <div class="card-head" style="padding:14px 16px 0">
          <span class="card-title">生成记录</span>
          <span class="card-meta">{{ apStrategyLabel }} · {{ apHistory.length }} 次</span>
        </div>
        <table class="tbl compact" style="margin-top:8px">
          <thead><tr><th>日期</th><th>时段</th><th>策略</th><th class="r">荐股数</th><th>大盘研判</th><th>生成时间</th></tr></thead>
          <tbody>
            <tr v-for="h in apHistory" :key="h.key">
              <td class="mono bold">{{ h.date }}</td>
              <td>{{ h.slot_label }}</td>
              <td><span class="badge">{{ h.strategy_label }}</span></td>
              <td class="r">{{ h.pick_count }}<span v-if="h.no_buy_point" class="noteg">无买点</span></td>
              <td class="muted rs-summary">{{ h.market_summary || '—' }}</td>
              <td class="muted mono text-xs">{{ fmtTime(h.generated_at) }}</td>
            </tr>
            <tr v-if="!apHistory.length && !loading"><td colspan="6" class="empty-state">暂无记录</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ══════════════════ 产业链分析 ═══════════════════════════════ -->
    <div v-if="tab === 'research'" class="content-area">

      <!-- MAP 缓存 -->
      <div class="card" v-if="mapCache.total">
        <div class="card-head">
          <span class="card-title">研报 MAP 缓存 · 模型分布</span>
          <span class="card-meta">{{ mapCache.total }} 篇已抽取
            <button class="icon-btn" @click="loadMapCache" title="刷新">↻</button>
          </span>
        </div>
        <div class="mc-model-list">
          <div v-for="m in mapCache.by_model" :key="m.model" class="mc-model-row">
            <span class="tier-badge" :class="mcTierClass(m.model_tier)">{{ m.model_tier }}</span>
            <span class="model-name">{{ m.model }}</span>
            <div class="model-track"><div class="model-fill" :style="{ width: mcPct(m.count) + '%' }"></div></div>
            <span class="model-cnt">{{ m.count }} 篇</span>
          </div>
        </div>
      </div>

      <!-- 启动分析 -->
      <div class="card">
        <div class="card-head"><span class="card-title">启动产业链研报精读</span></div>
        <p class="hint-text">给分析取个名字、添加一个或多个关键词，<b>所有关键词都会作为检索材料</b>一起精读并汇总成一份命名报告。最多 {{ rsMaxConcurrent }} 个并行；超出会自动排队，跑完一个接着跑下一个。</p>
        <div class="form-row slim">
          <input v-model="rsName" class="form-input" placeholder="分析名称（可选，如 光通信产业链）" :disabled="rsBusy" />
        </div>
        <div class="form-row">
          <input v-model="rsKeyword" class="form-input" placeholder="输入关键词后回车添加，可一次输入多个（逗号/空格分隔）"
                 @keyup.enter="addResearchKw" :disabled="rsBusy" />
          <button class="btn-ghost" @click="addResearchKw" :disabled="rsBusy || !rsKeyword.trim()">添加</button>
        </div>
        <div v-if="rsKwList.length" class="tag-list" style="margin:2px 0 10px">
          <span v-for="k in rsKwList" :key="k" class="kw-tag">
            {{ k }}
            <button class="kw-x" @click="removeResearchKw(k)" :disabled="rsBusy">×</button>
          </span>
        </div>
        <div class="form-row">
          <select v-model.number="rsLimit" class="form-select" :disabled="rsBusy">
            <option :value="0">精读全部</option>
            <option :value="100">最多 100 篇</option>
            <option :value="300">最多 300 篇</option>
            <option :value="500">最多 500 篇</option>
          </select>
          <button class="btn-primary" @click="startResearch" :disabled="rsBusy || (!rsKwList.length && !rsKeyword.trim() && !rsName.trim())">
            {{ rsBusy ? '启动中…' : '开始分析' }}
          </button>
        </div>
        <div v-if="rsMsg" :class="['form-msg', rsMsgType]">{{ rsMsg }}</div>
      </div>

      <!-- 每日定时清单 -->
      <div class="card">
        <div class="card-head">
          <span class="card-title">每日定时清单</span>
          <span class="card-meta">共 {{ rsDailyKeywords.length }} 个 · 每天 {{ String(rsDailyStartHour).padStart(2,'0') }}:00 起按顺序连跑</span>
        </div>

        <!-- 今日进度条 + 状态汇总 -->
        <div v-if="rsDailyKeywords.length" class="daily-prog">
          <div class="daily-prog-bar">
            <div class="dp-seg done"    :style="{ width: dailyPct('done') }"></div>
            <div class="dp-seg running" :style="{ width: dailyPct('running') }"></div>
            <div class="dp-seg queued"  :style="{ width: dailyPct('queued') }"></div>
            <div class="dp-seg failed"  :style="{ width: dailyPct('failed') }"></div>
          </div>
          <div class="daily-prog-stats">
            <span class="dp-stat done">今日已跑 {{ rsDailyToday.done }}</span>
            <span v-if="rsDailyToday.running" class="dp-stat running">运行中 {{ rsDailyToday.running }}</span>
            <span v-if="rsDailyToday.queued" class="dp-stat queued">排队中 {{ rsDailyToday.queued }}</span>
            <span class="dp-stat pending">待跑 {{ rsDailyToday.pending }}</span>
            <span v-if="rsDailyToday.failed" class="dp-stat failed">失败 {{ rsDailyToday.failed }}</span>
          </div>
        </div>

        <p class="hint-text">
          <b>默认纳入全部已生成报告</b>，新报告自动加入、按更新时间倒序逐个重跑；可手动新增额外关键词，或把不想每日跑的移出。
          每天 {{ String(rsDailyStartHour).padStart(2,'0') }}:00 起整批进入下方<b>与手动触发同一条「等待队列」</b>，按并发上限依次抽跑——和你手动加的混排，可在队列里调序/置顶/移出。
          <span v-if="rsExcludedCount">当前已移除 <b>{{ rsExcludedCount }}</b> 个。</span>
        </p>
        <!-- 筛选 + 搜索：关键词多了按状态聚焦、按名字定位，不再一屏铺满 -->
        <div v-if="rsDailyKeywords.length" class="daily-toolbar">
          <div class="daily-filters">
            <button v-for="o in dailyFilterOpts" :key="o.key"
                    class="df-chip" :class="[{ on: rsDailyFilter === o.key }, o.key]"
                    @click="setDailyFilter(o.key)">
              {{ o.label }}<span class="df-cnt">{{ rsDailyCounts[o.key] || 0 }}</span>
            </button>
          </div>
          <input v-model="rsDailySearch" class="form-input df-search" placeholder="搜索关键词…" />
        </div>
        <div class="tag-list">
          <span v-for="k in rsDailyVisible" :key="k.slug" class="kw-tag" :class="['st-'+(k.status||'pending'), { manual: k.manual }]"
                :title="dailyTagTitle(k)">
            <span class="kw-dot"></span>
            {{ k.keyword }}
            <button class="kw-x" @click="removeDailyKeyword(k)" title="移出每日定时">×</button>
          </span>
          <span v-if="!rsDailyKeywords.length" class="muted">暂无（生成一份报告后会自动纳入）</span>
          <span v-else-if="!rsDailyVisible.length" class="muted">没有符合「{{ dailyFilterLabel }}」的关键词{{ rsDailySearch ? '· 试试清空搜索' : '' }}</span>
        </div>
        <div v-if="rsDailyFolded || (rsDailyExpanded && rsDailyFiltered.length > rsDailyFoldN)" class="daily-more">
          <button v-if="rsDailyFolded" class="btn-ghost sm" @click="rsDailyExpanded = true">
            展开剩余 {{ rsDailyFiltered.length - rsDailyVisible.length }} 个（共 {{ rsDailyFiltered.length }}）
          </button>
          <button v-else class="btn-ghost sm" @click="rsDailyExpanded = false">收起</button>
        </div>
        <div class="form-row slim">
          <input v-model="rsNewDaily" class="form-input" placeholder="新增每日关键词（尚无报告也可加）"
                 @keyup.enter="addDailyKeyword" :disabled="rsDailyBusy" />
          <button class="btn-primary" @click="addDailyKeyword" :disabled="rsDailyBusy || !rsNewDaily.trim()">
            {{ rsDailyBusy ? '添加中…' : '加入' }}
          </button>
          <button v-if="rsExcludedCount" class="btn-ghost" @click="includeAllDaily" :disabled="rsDailyBusy"
                  title="清空已移除，把全部历史报告重新纳入每日定时">
            一键纳入全部历史
          </button>
        </div>
      </div>

      <!-- 运行中的任务 -->
      <div v-if="rsRunning.length" class="card">
        <div class="card-head"><span class="card-title">正在运行</span><span class="card-meta">{{ rsRunning.length }} / {{ rsMaxConcurrent }} 并行</span></div>
        <div class="job-grid">
          <div v-for="j in rsRunning" :key="j.slug" class="job-card" :class="{ cancelling: isCancelling(j) }">
            <div class="job-top">
              <span class="job-kw">{{ j.keyword }}</span>
              <span class="job-pct">{{ Math.round(j.progress||0) }}%</span>
              <button class="job-cancel" :class="{ force: isCancelling(j) }" @click="cancelResearch(j)">
                {{ isCancelling(j) ? '强制' : '中断' }}
              </button>
            </div>
            <div class="job-bar"><div class="job-fill" :class="{ indet: isCancelling(j) }" :style="{ width:(j.progress||0)+'%' }"></div></div>
            <div class="job-stage-row">
              <span class="job-stage">{{ isCancelling(j) ? '取消中…' : (j.stage||'处理中') }}</span>
              <span v-if="j.started_at" class="chip time" title="已运行时长">🕒 {{ elapsedText(j.started_at) }}</span>
              <span v-if="j.eta_text && !isCancelling(j)" class="chip accent" title="预计剩余">⏳ {{ j.eta_text }}</span>
            </div>
            <div class="job-meta">
              <span v-if="j.report_count" class="chip">研报 {{ j.report_count }} 篇</span>
              <span v-if="j.n_blog" class="chip">机构荐股 {{ j.n_blog }} 篇</span>
              <span v-if="j.pdf_total" class="chip">PDF {{ j.pdf_done||0 }}/{{ j.pdf_total }}</span>
              <span v-if="j.cached_count" class="chip cache">缓存命中 {{ j.cached_count }}</span>
              <span v-if="j.map_total" class="chip">逐篇提取 {{ j.map_done||0 }}/{{ j.map_total }}</span>
              <span v-if="j.read_total" class="chip">精读 {{ j.read_done||0 }}/{{ j.read_total }}</span>
            </div>
          </div>
        </div>
      </div>

      <!-- 等待队列：每日定时 + 手动触发的排队项共用，跑完一个自动顶上 -->
      <div v-if="rsQueue.length" class="card">
        <div class="card-head"><span class="card-title">等待队列</span><span class="card-meta">{{ rsQueue.length }} 个排队中 · 每日定时与手动触发共用 · 有空闲名额自动开始</span></div>
        <div class="queue-list">
          <div v-for="(q, i) in rsQueue" :key="q.slug" class="queue-row">
            <span class="queue-pos">{{ q.position }}</span>
            <span class="queue-kw">{{ q.keyword }}<span v-if="isDailyKeyword(q.slug)" class="daily-badge">每日</span><small v-if="q.keywords && q.keywords.length > 1" class="queue-kws"> · {{ q.keywords.join('、') }}</small></span>
            <span class="queue-meta muted">{{ fmtTime(q.enqueued_at) }} 加入</span>
            <div class="queue-acts">
              <button class="ord-btn" title="置顶" :disabled="i === 0" @click="moveResearch(q, 'top')">⇧</button>
              <button class="ord-btn" title="上移" :disabled="i === 0" @click="moveResearch(q, 'up')">↑</button>
              <button class="ord-btn" title="下移" :disabled="i === rsQueue.length - 1" @click="moveResearch(q, 'down')">↓</button>
              <button class="act-btn danger" @click="dequeueResearch(q)">移出</button>
            </div>
          </div>
        </div>
      </div>

      <!-- 已生成报告 -->
      <div class="card no-pad">
        <div class="card-head" style="padding:14px 16px 0">
          <span class="card-title">已生成报告</span>
          <span class="card-meta">{{ rsReports.length }} 份</span>
        </div>
        <table class="tbl compact" style="margin-top:8px">
          <thead><tr><th>关键词</th><th class="r">研报篇数</th><th>摘要</th><th>最新更新时间</th><th></th></tr></thead>
          <tbody>
            <tr v-for="r in rsReports" :key="r.slug" :class="{ 'row-err': r.status==='error' }">
              <td class="bold">{{ r.display_name||r.keyword }}
                <span v-if="r.status==='error'" class="fail-badge">失败</span>
                <span v-if="isDailyKeyword(r.slug)" class="daily-badge">每日</span>
                <div v-if="r.keywords && r.keywords.length > 1" class="rs-kws">{{ r.keywords.join('、') }}</div>
              </td>
              <td class="r">{{ r.report_count }}</td>
              <td class="muted rs-summary">
                <span v-if="r.status==='error'" class="err-text" :title="r.error">{{ r.error||'未知错误' }}</span>
                <span v-else>{{ r.summary||'—' }}</span>
              </td>
              <td class="muted mono text-xs">{{ fmtTime(r.updated_at || r.created_at) }}</td>
              <td class="row-actions">
                <button v-if="r.status!=='error'" class="act-btn" @click="viewReport(r)">查看</button>
                <button v-if="r.status!=='error'" class="act-btn" @click="rerunResearch(r)" title="用原关键词重新检索精读，覆盖现有报告">重跑</button>
                <button v-else class="act-btn" @click="retryReport(r)">重试</button>
                <button class="act-btn" :class="{ on: isDailyKeyword(r.slug) }" @click="toggleDailyForReport(r)"
                        :title="isDailyKeyword(r.slug) ? '已纳入每日定时，点此移出' : '加入每日定时'">
                  {{ isDailyKeyword(r.slug) ? '每日 ✓' : '加每日' }}
                </button>
                <button class="act-btn danger" @click="deleteReport(r)">删除</button>
              </td>
            </tr>
            <tr v-if="!rsReports.length&&!loading"><td colspan="5" class="empty-state">暂无报告</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ══════════════════ 公众号授权 ══════════════════════════════ -->
    <div v-if="tab === 'fenchuan'" class="content-area">
      <div class="card">
        <div class="card-head">
          <span class="card-title">公众号内容授权（纷传）</span>
          <div class="fc-status-badge" :class="fcStatus.token_set ? 'ok' : 'warn'">
            <span class="fc-dot"></span>{{ fcStatus.token_set ? '已授权' : '未授权' }}
            <span v-if="fcStatus.updated_at" class="muted"> · 上次 {{ fmtTime(fcStatus.updated_at) }}</span>
          </div>
        </div>
        <p class="hint-text">用绑定纷传的微信扫码即可授权，任何管理员扫码全站共享，约 7 天后过期。</p>
        <div class="fc-layout">
          <div class="fc-qr-wrap">
            <div v-if="fcQr" class="fc-qr-box">
              <img :src="fcQr" alt="微信扫码" class="fc-qr-img" :class="{ dim: fcState==='expired' }" />
              <div v-if="fcState==='expired'" class="fc-mask">
                二维码已失效<br/><button class="link-btn" @click="startFcQr">点此刷新</button>
              </div>
              <div v-else-if="fcState==='done'" class="fc-mask done">✅ 授权成功</div>
            </div>
            <div v-else class="fc-placeholder">{{ fcLoadingQr ? '生成中…' : '点右侧获取二维码' }}</div>
          </div>
          <div class="fc-steps">
            <button class="btn-primary" @click="startFcQr" :disabled="fcLoadingQr">
              {{ fcQr ? '刷新二维码' : '获取二维码' }}
            </button>
            <div class="step-list">
              <p class="step">1. 用绑定纷传的微信「扫一扫」</p>
              <p class="step">2. 在手机上点确认登录</p>
              <p class="step">3. 本页显示「授权成功」即可</p>
            </div>
            <p v-if="fcMsg" :class="['form-msg', fcMsgType]">{{ fcMsg }}</p>
          </div>
        </div>
      </div>
    </div>

    <!-- ══════════════════ 飞书授权 ════════════════════════════════ -->
    <div v-if="tab === 'feishu'" class="content-area">
      <div class="card">
        <div class="card-head">
          <span class="card-title">飞书群消息授权（多应用）</span>
          <div class="fc-status-badge" :class="feishuStatus.authed ? 'ok' : 'warn'">
            <span class="fc-dot"></span>
            {{ feishuStatus.authed ? '有应用已授权' : '未授权' }}
          </div>
        </div>

        <!-- 全局状态 -->
        <div class="fc-info-box" style="margin-bottom:14px">
          <div class="info-row">
            <span class="info-label">消息总数</span>
            <span class="info-val">{{ feishuStatus.count?.toLocaleString() ?? '—' }}</span>
          </div>
          <div class="info-row">
            <span class="info-label">应用数</span>
            <span class="info-val">{{ feishuApps.length }}</span>
          </div>
          <div class="info-row">
            <span class="info-label">上次抓取</span>
            <span class="info-val">{{ feishuStatus.last_fetch ? fmtTime(feishuStatus.last_fetch) : '—' }}</span>
          </div>
          <div class="info-row" v-if="feishuStatus.last_run?.error">
            <span class="info-label">上次错误</span>
            <span class="info-val warn-text">{{ feishuStatus.last_run.error }}</span>
          </div>
        </div>

        <div class="btn-row" style="margin-bottom:12px">
          <button class="btn-ghost" @click="refreshFeishu" :disabled="feishuRefreshing">
            {{ feishuRefreshing ? '抓取中…' : '立即抓取全部' }}
          </button>
          <button class="btn-primary" @click="startAddFeishuApp">+ 添加飞书应用</button>
        </div>
        <p v-if="feishuMsg" :class="['form-msg', feishuMsgType]">{{ feishuMsg }}</p>

        <!-- 新建表单 -->
        <div v-if="feishuAdding" class="feishu-app-card">
          <div class="card-title" style="font-size:14px;margin-bottom:8px">新建飞书应用</div>
          <div class="cred-row"><label class="cred-label">名称</label>
            <input v-model="feishuAddForm.name" class="cred-input" placeholder="如：主账号 / 研究群应用" /></div>
          <div class="cred-row"><label class="cred-label">App ID</label>
            <input v-model="feishuAddForm.app_id" class="cred-input" placeholder="cli_xxxxxxxxxxxx" autocomplete="off" spellcheck="false" /></div>
          <div class="cred-row"><label class="cred-label">App Secret</label>
            <input v-model="feishuAddForm.app_secret" class="cred-input" type="password" placeholder="粘贴 App Secret" autocomplete="off" spellcheck="false" /></div>
          <div class="cred-row"><label class="cred-label">重定向 URI</label>
            <input v-model="feishuAddForm.redirect_uri" class="cred-input" placeholder="留空用默认" /></div>
          <div class="cred-row"><label class="cred-label">授权模式</label>
            <div class="seg-row">
              <button class="seg-btn" :class="{active: feishuAddForm.auth_mode!=='user'}" @click="feishuAddForm.auth_mode='tenant'">应用身份（自动）</button>
              <button class="seg-btn" :class="{active: feishuAddForm.auth_mode==='user'}" @click="feishuAddForm.auth_mode='user'">用户 OAuth</button>
            </div>
          </div>
          <div class="btn-row">
            <button class="btn-primary" @click="submitAddFeishuApp" :disabled="feishuAppBusy">{{ feishuAppBusy ? '保存中…' : '创建' }}</button>
            <button class="btn-ghost" @click="feishuAdding=false">取消</button>
          </div>
        </div>

        <!-- 空状态 -->
        <div v-if="!feishuApps.length && !feishuAdding" class="feishu-alert">
          <strong>尚未配置飞书应用</strong>。点「+ 添加飞书应用」填入飞书开放平台应用的 App ID / App Secret；可配置多个应用，各自独立授权、合并抓取。
        </div>

        <!-- 应用列表 -->
        <div v-for="app in feishuApps" :key="app.id" class="feishu-app-card">
          <div class="feishu-app-head">
            <div>
              <span class="card-title" style="font-size:14px">{{ app.name || app.app_id || '未命名' }}</span>
              <span class="muted" style="margin-left:8px">{{ app.auth_mode === 'user' ? '用户OAuth' : '应用身份' }}</span>
              <span v-if="!app.enabled" class="muted"> · 已禁用</span>
            </div>
            <div class="fc-status-badge" :class="appBadge(app)">
              <span class="fc-dot"></span>{{ appStatusText(app) }}
              <span v-if="app.user_name" class="muted"> · {{ app.user_name }}</span>
            </div>
          </div>
          <div class="app-id-line muted">App ID: {{ app.app_id || '—' }} · 重定向: {{ app.redirect_uri || '默认' }}</div>

          <div class="btn-row" style="margin-top:10px">
            <button v-if="app.auth_mode==='user'" class="btn-primary" @click="openFeishuAuth(app)" :disabled="feishuAuthLoading===app.id">
              {{ feishuAuthLoading===app.id ? '获取中…' : '去授权' }}
            </button>
            <button class="btn-ghost" @click="crawlFeishuApp(app)" :disabled="feishuRefreshingApp===app.id">
              {{ feishuRefreshingApp===app.id ? '抓取中…' : '立即抓取' }}
            </button>
            <button class="btn-ghost" @click="toggleFeishuApp(app)">{{ app.enabled ? '禁用' : '启用' }}</button>
            <button class="btn-ghost" @click="toggleEditFeishuApp(app)">{{ feishuEditing===app.id ? '收起' : '编辑' }}</button>
            <button class="btn-ghost danger" @click="deleteFeishuApp(app)">删除</button>
          </div>

          <div v-if="feishuEditing===app.id" class="feishu-edit-form">
            <div class="cred-row"><label class="cred-label">名称</label>
              <input v-model="feishuEditForm.name" class="cred-input" /></div>
            <div class="cred-row"><label class="cred-label">App ID</label>
              <input v-model="feishuEditForm.app_id" class="cred-input" autocomplete="off" spellcheck="false" /></div>
            <div class="cred-row"><label class="cred-label">App Secret</label>
              <input v-model="feishuEditForm.app_secret" class="cred-input" type="password"
                     :placeholder="app.app_secret_set ? '已配置（留空不改）' : '粘贴 App Secret'" autocomplete="off" spellcheck="false" /></div>
            <div class="cred-row"><label class="cred-label">重定向 URI</label>
              <input v-model="feishuEditForm.redirect_uri" class="cred-input" placeholder="留空用默认" /></div>
            <div class="cred-row"><label class="cred-label">授权模式</label>
              <div class="seg-row">
                <button class="seg-btn" :class="{active: feishuEditForm.auth_mode!=='user'}" @click="feishuEditForm.auth_mode='tenant'">应用身份</button>
                <button class="seg-btn" :class="{active: feishuEditForm.auth_mode==='user'}" @click="feishuEditForm.auth_mode='user'">用户 OAuth</button>
              </div>
            </div>
            <div class="btn-row">
              <button class="btn-primary" @click="saveFeishuApp(app)" :disabled="feishuAppBusy">保存</button>
            </div>
            <p v-if="feishuAppMsg && feishuEditing===app.id" :class="['form-msg', feishuAppMsgType]">{{ feishuAppMsg }}</p>
          </div>
        </div>
      </div>

      <!-- 飞书来源群管理（勾选的群作为聚合推送的消息来源） -->
      <div class="card">
        <div class="card-head">
          <span class="card-title">飞书来源群（{{ (qpStatus.source_chats || []).length }} 个）</span>
          <button class="btn-ghost" @click="loadPushChats" :disabled="pushChatsLoading">↻ 刷新群列表</button>
        </div>
        <p class="muted" style="font-size:12px;margin:0 0 10px">
          勾选的群有新消息即转发到聚合推送的目标群（60 秒内）；emoji 是转发时的彩色来源标注，可留空。目标群不可同时作为来源群（防回环）。群列表来自本页的抓取缓存——列表里没有的群先在上方「立即抓取」再回来刷新。
        </p>
        <div v-if="pushChatRows.length" class="push-list">
          <label v-for="c in pushChatRows" :key="c.chat_id" class="push-item" :class="{ on: c.checked }">
            <input type="checkbox" :checked="c.checked" @change="toggleSourceChat(c, $event.target.checked)" />
            <span class="push-item-name">{{ c.name || c.chat_id }}</span>
            <input v-if="c.checked" class="cred-input" style="width:52px;flex:none;text-align:center"
                   :value="c.emoji" placeholder="🟠" @click.stop @change="setSourceEmoji(c, $event.target.value)" />
            <span class="muted">{{ c.chat_id }}</span>
          </label>
        </div>
        <div v-else class="feishu-alert">还没有群列表——先在上方授权应用并「立即抓取」，再回来刷新。</div>
      </div>
    </div>

    <!-- ══════════ QQ 群登录（NapCat 扫码 / 监控群）══════════ -->
    <div v-if="tab === 'qq'" class="content-area">
      <!-- ① 登录状态 / 扫码 -->
      <div class="card">
        <div class="card-head">
          <span class="card-title">QQ 登录（NapCat）</span>
          <button class="btn-ghost" @click="loadQqStatus" :disabled="qqLoading">↻ 刷新</button>
        </div>
        <div class="fc-info-box" style="margin-bottom:14px">
          <div class="info-row">
            <span class="info-label">登录状态</span>
            <span class="info-val">
              <template v-if="qqStatus.napcat_alive">✅ 在线：{{ qqStatus.login_nickname || '已登录' }}<span class="muted">（{{ qqStatus.login_user_id }}）</span></template>
              <template v-else>🔴 离线 —— QQ 会话失效，需手机 QQ 扫码重新登录</template>
            </span>
          </div>
          <div class="info-row">
            <span class="info-label">已收消息</span>
            <span class="info-val">{{ (qqStatus.message_count || 0).toLocaleString() }} 条；待 OCR {{ qqStatus.pending_ocr || 0 }} 条</span>
          </div>
          <div class="info-row">
            <span class="info-label">最近事件</span>
            <span class="info-val">{{ fmtPushTs(qqStatus.last_event_ts) }}</span>
          </div>
        </div>
        <div v-if="!qqStatus.napcat_alive">
          <p class="muted" style="font-size:12px;margin:0 0 8px">NapCat 正在等扫码——二维码约 2 分钟自动轮换，扫不了就点「刷新二维码」重拉最新的：</p>
          <div class="qq-qr-box">
            <img v-if="qqQrUrl" :src="qqQrUrl" alt="QQ 登录二维码" />
            <span v-else class="muted" style="padding:40px">{{ qqQrHint }}</span>
          </div>
          <div class="btn-row" style="margin-top:8px">
            <button class="btn-ghost" @click="loadQqQr" :disabled="qqQrLoading">{{ qqQrLoading ? '拉取中…' : '↻ 刷新二维码' }}</button>
          </div>
        </div>
        <div v-else class="feishu-alert">已在线，群消息会自动经 webhook 入库并转发到聚合推送的目标群。</div>
        <p v-if="qqMsg" :class="['form-msg', qqMsgType]">{{ qqMsg }}</p>
      </div>

      <!-- ② 监控群管理 -->
      <div class="card">
        <div class="card-head">
          <span class="card-title">监控群（{{ qqGroupRows.filter(g => g.monitored).length }}/{{ qqGroupRows.length }}）</span>
        </div>
        <p class="muted" style="font-size:12px;margin:0 0 10px">
          勾选的 QQ 群收到消息即入库转发，标注 🔴；「回填」补拉该群最近历史消息（QQ 在线时可用）。离线时也可勾选历史见过的群，登录后立即生效。
        </p>
        <div v-if="qqGroupRows.length" class="push-list">
          <label v-for="g in qqGroupRows" :key="g.group_id" class="push-item" :class="{ on: g.monitored }">
            <input type="checkbox" :checked="g.monitored" @change="toggleQqGroup(g, $event.target.checked)" />
            <span class="push-item-name">{{ g.group_name || g.group_id }}</span>
            <span class="muted">{{ g.group_id }}</span>
            <button v-if="g.monitored && qqStatus.napcat_alive" class="btn-ghost" style="flex:none"
                    :disabled="qqBfLoading[g.group_id]" @click.prevent="backfillQqGroup(g)">
              {{ qqBfLoading[g.group_id] ? '回填中…' : '回填' }}
            </button>
          </label>
        </div>
        <div v-else class="feishu-alert">还没有见过任何 QQ 群——QQ 在线后点上方「刷新」即可。</div>
      </div>
    </div>

    <!-- ══════════ 聚合推送（公众号新增 → 飞书目标群）══════════ -->
    <div v-if="tab === 'push'" class="content-area">
      <!-- ① 状态卡 -->
      <div class="card">
        <div class="card-head">
          <span class="card-title">公众号 → 飞书群转发状态</span>
          <div class="fc-status-badge" :class="qpStatus.enabled ? 'ok' : 'warn'">
            <span class="fc-dot"></span>
            {{ qpStatus.enabled ? '转发中' : '已暂停' }}
          </div>
        </div>
        <div class="fc-info-box" style="margin-bottom:14px">
          <div class="info-row">
            <span class="info-label">目标群</span>
            <span class="info-val">{{ qpStatus.target_name || qpStatus.target_chat || '未配置' }}<span v-if="qpStatus.target_name" class="muted">（{{ qpStatus.target_chat }}）</span></span>
          </div>
          <div class="info-row">
            <span class="info-label">总结群</span>
            <span class="info-val">{{ qpStatus.target_name_summary || qpStatus.target_chat_summary || '未配置（跟随上方目标群）' }}<span v-if="qpStatus.target_name_summary" class="muted">（{{ qpStatus.target_chat_summary }}）</span></span>
          </div>
          <div class="info-row">
            <span class="info-label">发送应用</span>
            <span class="info-val">{{ qpStatus.send_app ? qpStatus.send_app.name : '未配置（去「飞书授权」tab 添加应用）' }}</span>
          </div>
          <div class="info-row">
            <span class="info-label">已转「Henry」</span>
            <span class="info-val">{{ (qpStatus.count_henry || 0).toLocaleString() }} 帖</span>
          </div>
          <div class="info-row">
            <span class="info-label">已转飞书群</span>
            <span class="info-val">{{ (qpStatus.count_feishu || 0).toLocaleString() }} 条
              <span class="muted">（{{ (qpStatus.source_chats || []).map(c => c.name).join(' / ') || '未配置' }}）</span>
            </span>
          </div>
          <div class="info-row">
            <span class="info-label">已转 QQ 群</span>
            <span class="info-val">{{ (qpStatus.count_qq || 0).toLocaleString() }} 条</span>
          </div>
          <div class="info-row">
            <span class="info-label">待转发</span>
            <span class="info-val">{{ qpStatus.pending_feishu || 0 }} 条（飞书来源）</span>
          </div>
          <div class="info-row">
            <span class="info-label">Henry 帖水位</span>
            <span class="info-val">{{ qpStatus.fenchuan_max_id || '未初始化' }}</span>
          </div>
        </div>
        <div class="btn-row">
          <button class="btn-ghost" @click="loadPushStatus">↻ 刷新状态</button>
          <label class="push-switch"><input type="checkbox" :checked="qpStatus.enabled"
                 @change="savePushConfig({ enabled: $event.target.checked })" /> 启用转发</label>
        </div>
        <p v-if="qpMsg" :class="['form-msg', qpMsgType]">{{ qpMsg }}</p>
      </div>

      <!-- ② 目标群 / 发送应用与链路测试 -->
      <div class="card">
        <div class="card-head"><span class="card-title">目标群 / 发送应用与链路测试</span></div>
        <div class="cred-row">
          <label class="cred-label">目标飞书群</label>
          <select v-model="pushTargetInput" class="cred-input" @change="savePushTarget">
            <option value="">— 选择群（列表来自飞书授权页抓取缓存） —</option>
            <option v-for="c in pushChats" :key="c.chat_id" :value="c.chat_id">{{ c.name || c.chat_id }}</option>
          </select>
        </div>
        <div class="cred-row">
          <label class="cred-label">或手填 chat_id</label>
          <input v-model="pushTargetManual" class="cred-input" placeholder="oc_ 开头；下拉没有时填这里" @keyup.enter="savePushTarget" />
          <button class="btn-ghost" :disabled="qpSaving" @click="savePushTarget">保存</button>
        </div>
        <div class="cred-row">
          <label class="cred-label">总结群</label>
          <select v-model="pushSummaryInput" class="cred-input" @change="savePushSummaryTarget">
            <option value="">— 每日汇总/AI信号 发到这个群（不选=跟随目标群） —</option>
            <option v-for="c in pushChats" :key="c.chat_id" :value="c.chat_id">{{ c.name || c.chat_id }}</option>
          </select>
        </div>
        <div class="cred-row">
          <label class="cred-label">或手填 chat_id</label>
          <input v-model="pushSummaryManual" class="cred-input" placeholder="oc_ 开头；留空=跟随目标群" @keyup.enter="savePushSummaryTarget" />
          <button class="btn-ghost" :disabled="qpSaving" @click="savePushSummaryTarget">保存</button>
        </div>
        <div class="cred-row">
          <label class="cred-label">发送应用</label>
          <select v-model="pushSendAppInput" class="cred-input" @change="savePushConfig({ send_app: pushSendAppInput })">
            <option value="">自动（第一个可用应用）</option>
            <option v-for="a in feishuApps" :key="a.id" :value="a.id">{{ a.name || a.app_id }}{{ a.enabled ? '' : '（已禁用）' }}</option>
          </select>
        </div>
        <div class="btn-row" style="margin-top:10px">
          <button class="btn-ghost" :disabled="qpTesting" @click="sendPushTest()">
            {{ qpTesting ? '发送中…' : '发测试消息' }}
          </button>
          <button class="btn-ghost" :disabled="qpTesting" @click="sendPushTest(true)">
            {{ qpTesting ? '发送中…' : '发测试消息（总结群）' }}
          </button>
        </div>
        <div class="step-list" style="margin-top:10px">
          <p class="step">1. 飞书后台给发送应用开 <b>im:message:send_as_bot</b>（发消息）+ <b>im:resource</b>（传图）权限并<b>发布版本</b>，再把机器人拉进目标群（报 230002 就是没拉群）</p>
          <p class="step">2. 「Henry」tab：纷传圈子新帖自动转发（快照超 90 秒未更新会主动加速抓取），标注<b>【Henry】</b></p>
          <p class="step">3. 飞书来源群（「飞书授权」tab 勾选，含六野会）：新消息自动转发（含图须等 OCR 回填完；图片随消息转发，视频只发扒出的文字），标注<b>【群名】</b></p>
          <p class="step">4. QQ 来源群（「QQ群登录」tab 扫码登录后勾选监控群）：入库消息自动转发，标注<b>🔴</b></p>
          <p class="step">5. 文+图合并为一条飞书 post 富文本（超长正文自动拆「(续)」）；机器人身份发送，与读取授权互不影响</p>
          <p class="step">6. 目标群自身的消息永不回转（防机器人自己发的推送被收回再转发的死循环）</p>
        </div>
      </div>

      <!-- ④ 最近转发列表 -->
      <div class="card">
        <div class="card-head"><span class="card-title">最近转发（{{ (qpStatus.log || []).length }}）</span></div>
        <div v-if="(qpStatus.log || []).length" class="push-list">
          <div v-for="(l, i) in qpStatus.log" :key="i" class="push-item">
            <span class="fc-status-badge" :class="l.ok ? 'ok' : 'warn'" style="flex:none">
              <span class="fc-dot"></span>{{ l.ok ? '成功' : '失败' }}
            </span>
            <span class="push-item-name" style="flex:none">【{{ l.source }}】</span>
            <span class="muted" style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ l.summary }}</span>
            <span class="muted" style="flex:none">{{ fmtPushTs(l.ts) }}</span>
          </div>
        </div>
        <div v-else class="feishu-alert">还没有转发记录——启用后等新消息/新帖，或点上面的「发测试消息」。</div>
      </div>
    </div>

    <!-- ══════════════════ Token 用量 ════════════════════════════════ -->
    <div v-if="tab === 'tokens'" class="content-area">
      <!-- 趋势 -->
      <div class="card" v-if="tokenDaily.length">
        <div class="card-head">
          <span class="card-title">每日成本趋势</span>
          <span class="card-meta">近 {{ tokenDaily.length }} 天 · 峰值 {{ fmtUsd(tokenMaxCost) }}</span>
        </div>
        <div class="cost-bars">
          <div v-for="d in tokenDaily" :key="d.day" class="cb-col"
               :title="`${d.day} · ${d.calls}次 · ${fmtUsd(d.cost_usd)}`">
            <div class="cb-bar" :style="{ height: barH(d.cost_usd) + '%' }"></div>
            <span class="cb-x">{{ d.day.slice(5) }}</span>
          </div>
        </div>
      </div>

      <div class="two-col">
        <div class="card no-pad">
          <div class="card-head" style="padding:14px 16px 0"><span class="card-title">按账号</span></div>
          <table class="tbl compact" style="margin-top:8px">
            <thead><tr><th>账号</th><th class="r">次数</th><th class="r">入</th><th class="r">出</th><th class="r">费用</th></tr></thead>
            <tbody>
              <tr v-for="(v,k) in tokens.by_user" :key="k">
                <td class="bold">{{ k }}</td><td class="r">{{ v.calls }}</td>
                <td class="r">{{ fmtK(v.input_tokens) }}</td><td class="r">{{ fmtK(v.output_tokens) }}</td>
                <td class="r">{{ fmtUsd(v.cost_usd) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="card no-pad">
          <div class="card-head" style="padding:14px 16px 0"><span class="card-title">按功能</span></div>
          <table class="tbl compact" style="margin-top:8px">
            <thead><tr><th>功能</th><th class="r">次数</th><th class="r">入</th><th class="r">出</th><th class="r">费用</th></tr></thead>
            <tbody>
              <tr v-for="(v,k) in tokens.by_caller" :key="k">
                <td class="bold">{{ k }}</td><td class="r">{{ v.calls }}</td>
                <td class="r">{{ fmtK(v.input_tokens) }}</td><td class="r">{{ fmtK(v.output_tokens) }}</td>
                <td class="r">{{ fmtUsd(v.cost_usd) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="card no-pad">
        <div class="card-head" style="padding:14px 16px 0"><span class="card-title">按模型</span></div>
        <table class="tbl compact" style="margin-top:8px">
          <thead><tr><th>模型</th><th class="r">次数</th><th class="r">入</th><th class="r">出</th><th class="r">费用</th></tr></thead>
          <tbody>
            <tr v-for="(v,k) in tokens.by_model" :key="k">
              <td class="bold mono">{{ k }}</td><td class="r">{{ v.calls }}</td>
              <td class="r">{{ fmtK(v.input_tokens) }}</td><td class="r">{{ fmtK(v.output_tokens) }}</td>
              <td class="r">{{ fmtUsd(v.cost_usd) }}</td>
            </tr>
            <tr v-if="!Object.keys(tokens.by_model||{}).length"><td colspan="5" class="empty-state">暂无记录</td></tr>
          </tbody>
        </table>
      </div>

      <div class="card no-pad">
        <div class="card-head" style="padding:14px 16px 0"><span class="card-title">最近调用</span></div>
        <table class="tbl compact" style="margin-top:8px">
          <thead><tr><th>时间</th><th>账号</th><th>功能</th><th>模型</th><th class="r">入</th><th class="r">出</th><th class="r">费用</th></tr></thead>
          <tbody>
            <tr v-for="(c,i) in tokens.recent_calls" :key="i">
              <td class="muted mono text-xs">{{ fmtTime(c.ts) }}</td>
              <td>{{ c.user||'—' }}</td><td>{{ c.caller }}</td><td class="muted">{{ c.model }}</td>
              <td class="r">{{ c.input_tokens }}</td><td class="r">{{ c.output_tokens }}</td>
              <td class="r">{{ fmtUsd(c.cost_usd) }}</td>
            </tr>
            <tr v-if="!tokens.recent_calls?.length&&!loading"><td colspan="7" class="empty-state">暂无调用记录</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ══════════════════ LLM 配置 ════════════════════════════════ -->
    <div v-if="tab === 'llm'" class="content-area llm-wrap">
      <LlmStatsView :config-only="true" />
    </div>

    <!-- ══════ 弹层：自选股 ══════════════════════════════════════════ -->
    <div v-if="wlModal" class="overlay" @click.self="wlModal = null">
      <div class="modal">
        <div class="modal-hdr">
          <div><div class="modal-ttl">{{ wlModal.user.username }} 的自选股</div>
            <div class="modal-sub">{{ wlModal.count }} 只</div></div>
          <button class="modal-x" @click="wlModal = null">×</button>
        </div>
        <div class="modal-body">
          <table class="tbl compact">
            <thead><tr><th>代码</th><th>名称</th><th>标签</th><th>备注</th><th>加入时间</th></tr></thead>
            <tbody>
              <tr v-for="it in wlModal.items" :key="it.code">
                <td class="mono bold">{{ it.code }}</td><td>{{ it.name }}</td>
                <td><span v-for="t in it.tags" :key="t" class="tag">{{ t }}</span></td>
                <td class="muted">{{ it.notes||'—' }}</td>
                <td class="muted mono text-xs">{{ fmtDate(it.added_at) }}</td>
              </tr>
              <tr v-if="!wlModal.items.length"><td colspan="5" class="empty-state">暂无自选股</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- ══════ 弹层：对话内容 ════════════════════════════════════════ -->
    <div v-if="chatModal" class="overlay" @click.self="chatModal = null">
      <div class="modal modal-wide">
        <div class="modal-hdr">
          <div><div class="modal-ttl">{{ chatModal.session.title }}</div>
            <div class="modal-sub">{{ chatModal.session.username||'匿名' }} · {{ chatModal.session.message_count }} 条 · {{ fmtTime(chatModal.session.last_ts) }}</div>
          </div>
          <button class="modal-x" @click="chatModal = null">×</button>
        </div>
        <div class="modal-body chat-body">
          <div v-if="chatModal.loading" class="empty-state">加载中…</div>
          <div v-else-if="chatModal.err" class="empty-state">加载失败：{{ chatModal.err }}</div>
          <template v-else>
            <div v-for="(m,i) in chatModal.messages" :key="i" :class="['chat-msg', m.role]">
              <div class="chat-role">{{ m.role==='user'?'用户':'AI' }}<span class="chat-ts">{{ fmtTime(m.ts) }}</span></div>
              <div class="chat-bubble">{{ m.content }}</div>
            </div>
            <div v-if="!chatModal.messages.length" class="empty-state">该会话无消息</div>
          </template>
        </div>
      </div>
    </div>

    <div v-if="error" class="err-banner">{{ error }}</div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'
import { fmtK, fmtDate, fmtTime, fmtUsd, sparkline } from '../utils/adminFormat'
import { useResearch } from '../composables/useResearch'
import { useDialog } from '../composables/useDialog'
import { useAiPicks } from '../composables/useAiPicks'
import { useFenchuan } from '../composables/useFenchuan'
import { usePush } from '../composables/usePush'
import { useAuthStore } from '../stores/auth'
import LlmStatsView from './LlmStatsView.vue'

const router = useRouter()
const auth = useAuthStore()
const myUsername = computed(() => auth.user?.username || '')
const isSuper = computed(() => !!auth.user?.is_super)

// 飞书授权状态（提前声明，tabs 需据 auth_mode 决定是否展示「飞书授权」tab）
const feishuStatus = ref({ authed: false, uat_expired: true, auth_mode: 'tenant', user_name: '', count: 0, last_fetch: null, last_run: {} })

// 分组定义：把 10 个页签按运营语义归到 5 大类，导航分两级更清晰。
const groups = [
  { key: 'ops',    label: '运营数据', icon: '📊' },
  { key: 'user',   label: '用户管理', icon: '👥' },
  { key: 'ai',     label: 'AI 运营',  icon: '🤖' },
  { key: 'source', label: '数据源',   icon: '🔌' },
  { key: 'sys',    label: '系统配置', icon: '⚙️' },
]
const tabs = computed(() => [
  { key: 'activity', label: '活跃统计',   group: 'ops' },
  { key: 'tokens',   label: 'Token 用量', group: 'ops' },
  { key: 'users',    label: '用户与自选', group: 'user' },
  { key: 'chats',    label: 'AI 对话',    group: 'user' },
  ...(isSuper.value ? [{ key: 'admins', label: '管理员', group: 'user' }] : []),
  { key: 'aipicks',  label: 'AI 荐股',     group: 'ai' },
  { key: 'research', label: '产业链分析', group: 'ai' },
  { key: 'fenchuan', label: '公众号授权', group: 'source' },
  // 飞书授权 tab 始终展示——缺凭据/Token 过期都靠这里修复，不能再被模式隐藏
  { key: 'feishu', label: '飞书授权', group: 'source' },
  { key: 'qq',     label: 'QQ群登录', group: 'source' },
  { key: 'push',   label: '聚合推送', group: 'source' },
  { key: 'llm',      label: 'LLM 配置',    group: 'sys' },
])
const _tabKeys = ['activity', 'users', 'admins', 'chats', 'aipicks', 'research', 'fenchuan', 'feishu', 'qq', 'push', 'tokens', 'llm']
const tab = ref(_tabKeys.includes(router.currentRoute.value.query.tab)
  ? router.currentRoute.value.query.tab : 'activity')

// 当前页签所属分组；点分组切到该组第一个页签。仅展示有可见页签的分组。
const activeGroup = computed(() => tabs.value.find(t => t.key === tab.value)?.group || 'ops')
const groupTabs = computed(() => tabs.value.filter(t => t.group === activeGroup.value))
const visibleGroups = computed(() => {
  const present = new Set(tabs.value.map(t => t.group))
  return groups.filter(g => present.has(g.key))
})
function selectGroup(gkey) {
  if (activeGroup.value === gkey) return
  const first = tabs.value.find(t => t.group === gkey)
  if (first) tab.value = first.key
}

const overview = ref({})
const users = ref([])
const tokens = ref({ by_user: {}, by_caller: {}, by_model: {}, daily_series: [], recent_calls: [] })
const activity = ref({ active: {}, dau_series: [], by_feature: [], retention: [] })
const chatSessions = ref([])
const chatFilterUser = ref('')
const wlModal = ref(null)
const chatModal = ref(null)
const loading = ref(false)
const error = ref('')
const onlineUsers = ref([])
const queryDist = ref({ window_days: 7, hourly: [], volume: {}, by_feature: [] })
const queryDays = ref(7)

const {
  keyword: rsKeyword, name: rsName, kwList: rsKwList,
  limit: rsLimit, busy: rsBusy, msg: rsMsg, msgType: rsMsgType,
  running: rsRunning, queue: rsQueue, reports: rsReports, maxConcurrent: rsMaxConcurrent,
  dailyKeywords: rsDailyKeywords, excludedCount: rsExcludedCount, dailyStartHour: rsDailyStartHour, dailyToday: rsDailyToday, newDaily: rsNewDaily, dailyBusy: rsDailyBusy,
  dailyFilter: rsDailyFilter, dailySearch: rsDailySearch, dailyExpanded: rsDailyExpanded,
  dailyStatusCounts: rsDailyCounts, filteredDailyKeywords: rsDailyFiltered, dailyFolded: rsDailyFolded, visibleDailyKeywords: rsDailyVisible, setDailyFilter, dailyFoldThreshold: rsDailyFoldN,
  cancelling: rsCancelling,
  init: initResearch, addKeyword: addResearchKw, removeKeyword: removeResearchKw,
  addDailyKeyword, isDailyKeyword, removeDailyKeyword, includeAllDaily, toggleDailyForReport,
  start: startResearch, viewReport, deleteReport, retryReport, rerunReport: rerunResearch, cancel: cancelResearch,
  dequeue: dequeueResearch, moveQueue: moveResearch,
} = useResearch()

const { confirm } = useDialog()   // 自定义确认弹窗（替代浏览器原生 confirm）

function isCancelling(j) {
  return !!rsCancelling.value[j.slug] || (j.stage && j.stage.includes('取消'))
}

// 每日定时：进度条各状态段宽度（done/running/failed 占比，pending 留白）
function dailyPct(kind) {
  const t = rsDailyKeywords.value.length || 1
  return ((rsDailyToday.value[kind] || 0) / t * 100).toFixed(1) + '%'
}
const _DAILY_ST_TXT = { done: '今日已生成', running: '正在运行', queued: '排队中（共享队列）', failed: '今日失败', pending: '等待今天起跑/入队' }
function dailyTagTitle(k) {
  return `${_DAILY_ST_TXT[k.status] || '待跑'}${k.manual ? ' · 手动新增' : ''}`
}
// 每日清单筛选 chips：0 计数的非「全部」项隐藏（失败/运行中这类只在出现时才露出，减少噪音）
const DAILY_FILTER_OPTS = [
  { key: 'all', label: '全部' }, { key: 'pending', label: '待跑' }, { key: 'running', label: '运行中' },
  { key: 'queued', label: '排队' }, { key: 'done', label: '已跑' }, { key: 'failed', label: '失败' }, { key: 'manual', label: '手动' },
]
const dailyFilterOpts = computed(() => DAILY_FILTER_OPTS.filter(o => o.key === 'all' || o.key === rsDailyFilter.value || (rsDailyCounts.value[o.key] || 0) > 0))
const dailyFilterLabel = computed(() => (DAILY_FILTER_OPTS.find(o => o.key === rsDailyFilter.value) || {}).label || '')

// 「已用时」计时器：每秒走一格，据 started_at 计算运行时长（mm:ss / h时mm分）
const nowTs = ref(Date.now())
let _elapsedTimer = null
onMounted(() => { _elapsedTimer = setInterval(() => { nowTs.value = Date.now() }, 1000) })
onUnmounted(() => { if (_elapsedTimer) clearInterval(_elapsedTimer) })

function elapsedText(startedAt) {
  if (!startedAt) return ''
  const t = new Date(startedAt).getTime()
  if (!t) return ''
  let s = Math.max(0, Math.floor((nowTs.value - t) / 1000))
  const h = Math.floor(s / 3600); s -= h * 3600
  const m = Math.floor(s / 60); s -= m * 60
  const pad = n => String(n).padStart(2, '0')
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`
}

const {
  status: apStatus, strategy: apStrategy, strategies: apStrategies, history: apHistory, busy: apBusy,
  msg: apMsg, msgType: apMsgType, strategyLabel: apStrategyLabel,
  init: initAiPicks, onStrategyChange: onAiStrategyChange, refresh: refreshAiPicks,
} = useAiPicks()

const {
  status: fcStatus, qr: fcQr, state: fcState, loadingQr: fcLoadingQr,
  msg: fcMsg, msgType: fcMsgType, loadStatus: loadFcStatus, startQr: startFcQr,
} = useFenchuan()

// ── 聚合推送（公众号新增 → 飞书目标群，机器人身份发送）─────────────────────
const {
  status: qpStatus, saving: qpSaving, testing: qpTesting,
  msg: qpMsg, msgType: qpMsgType,
  loadStatus: loadPushStatus, saveConfig: savePushConfig, sendTest: sendPushTest,
} = usePush()
const pushChats = ref([])          // /api/feishu/chats 群列表缓存（目标群下拉/来源群勾选共用）
const pushChatsLoading = ref(false)
const pushTargetInput = ref('')    // 目标群下拉选中 chat_id
const pushTargetManual = ref('')   // 目标群手填 chat_id（下拉没有的群）
const pushSummaryInput = ref('')   // 总结群下拉选中 chat_id（''=跟随目标群）
const pushSummaryManual = ref('')  // 总结群手填 chat_id
const pushSendAppInput = ref('')   // 发送应用 id（''=自动选第一个可用）
watch(() => qpStatus.value.target_chat, v => { pushTargetInput.value = v || '' })
watch(() => qpStatus.value.target_chat_summary, v => { pushSummaryInput.value = v || '' })
watch(() => qpStatus.value.send_app, v => { pushSendAppInput.value = v?.id || '' })
async function loadPushChats() {
  pushChatsLoading.value = true
  try {
    const { data } = await axios.get('/api/feishu/chats')
    pushChats.value = data.chats || []
  } catch { /* 静默 */ } finally { pushChatsLoading.value = false }
}
// 来源群勾选行 = 群列表 ∪ 当前配置（配置里有而列表没有的也显示，避免看不见摘不掉）
const pushChatRows = computed(() => {
  const src = qpStatus.value.source_chats || []
  const byId = new Map(src.map(c => [c.chat_id, c]))
  const target = qpStatus.value.target_chat
  const rows = pushChats.value
    .filter(c => c.chat_id && c.chat_id !== target)
    .map(c => ({ chat_id: c.chat_id, name: c.name || '',
                 emoji: (byId.get(c.chat_id) || {}).emoji || '', checked: byId.has(c.chat_id) }))
  for (const c of src) {
    if (c.chat_id !== target && !rows.some(r => r.chat_id === c.chat_id))
      rows.push({ chat_id: c.chat_id, name: c.name || '', emoji: c.emoji || '', checked: true })
  }
  return rows
})
async function toggleSourceChat(c, on) {
  const cur = (qpStatus.value.source_chats || []).map(x => ({ ...x }))
  const i = cur.findIndex(x => x.chat_id === c.chat_id)
  if (on && i < 0) cur.push({ chat_id: c.chat_id, name: c.name || '', emoji: c.emoji || '' })
  if (!on && i >= 0) cur.splice(i, 1)
  await savePushConfig({ source_chats: cur })
}
async function setSourceEmoji(c, emoji) {
  const cur = (qpStatus.value.source_chats || []).map(x => ({ ...x }))
  const row = cur.find(x => x.chat_id === c.chat_id)
  if (row) { row.emoji = (emoji || '').trim(); await savePushConfig({ source_chats: cur }) }
}
async function savePushTarget() {
  const cid = (pushTargetManual.value || '').trim() || (pushTargetInput.value || '').trim()
  if (!cid) return
  if (await savePushConfig({ target_chat: cid })) pushTargetManual.value = ''
}
async function savePushSummaryTarget() {
  // 手填优先；清空下拉/手填 = 取消独立总结群（跟随目标群）
  const manual = (pushSummaryManual.value || '').trim()
  const cid = manual || (pushSummaryInput.value || '').trim()
  if (!manual && !pushSummaryInput.value) {
    if (!(await confirm('清空总结群？每日汇总/AI信号将跟随上方目标群发送'))) return
  }
  if (await savePushConfig({ target_chat_summary: cid })) pushSummaryManual.value = ''
}
function fmtPushTs(ts) {
  if (!ts) return '—'
  try { return new Date(ts * 1000).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) }
  catch { return '—' }
}
// ── QQ 群来源（NapCat：扫码登录 / 监控群 / 回填）──────────────────────────
const qqStatus = ref({ napcat_alive: false, message_count: 0, pending_ocr: 0 })
const qqLoading = ref(false)
const qqQrUrl = ref('')            // blob objectURL（端点带鉴权，<img src> 直接用会 401）
const qqQrHint = ref('二维码加载中…')
const qqQrLoading = ref(false)
const qqGroupRows = ref([])
const qqMsg = ref('')
const qqMsgType = ref('')
const qqBfLoading = ref({})
let _qqQrTimer = null

function qqFlash(text, type = 'ok') {
  qqMsg.value = text
  qqMsgType.value = type
  setTimeout(() => { if (qqMsg.value === text) qqMsg.value = '' }, 4000)
}

async function loadQqStatus() {
  qqLoading.value = true
  try {
    const { data } = await axios.get('/api/qq/status')
    qqStatus.value = data
    loadQqGroups()          // 离线时也返回历史见过的群（seen 注册表），可先勾好监控
    if (data.napcat_alive) {
      stopQqQrPoll()
    } else {
      loadQqQr()
      startQqQrPoll()      // 离线期间 30s 轮询；二维码过期即重拉，登录成功自动停
    }
  } catch (e) {
    qqFlash('QQ 状态获取失败：' + (e.response?.data?.detail || e.message), 'err')
  } finally { qqLoading.value = false }
}

async function loadQqQr() {
  qqQrLoading.value = true
  try {
    const resp = await axios.get('/api/qq/napcat/qr', { responseType: 'blob' })
    if (qqQrUrl.value) URL.revokeObjectURL(qqQrUrl.value)
    qqQrUrl.value = URL.createObjectURL(resp.data)
    qqQrHint.value = ''
  } catch (e) {
    if (e.response?.status === 404) {
      qqQrHint.value = '暂无有效二维码（可能刚登录成功，点「刷新」确认状态）'
      loadQqStatus()   // 404 ≈ NapCat 已登录/未在登录流程，收敛状态并停轮询
    } else {
      qqQrHint.value = '二维码获取失败：' + (e.response ? `HTTP ${e.response.status}` : e.message)
    }
  } finally { qqQrLoading.value = false }
}

function startQqQrPoll() { if (!_qqQrTimer) _qqQrTimer = setInterval(loadQqQr, 30_000) }
function stopQqQrPoll() {
  if (_qqQrTimer) { clearInterval(_qqQrTimer); _qqQrTimer = null }
  if (qqQrUrl.value) { URL.revokeObjectURL(qqQrUrl.value); qqQrUrl.value = '' }
}

async function loadQqGroups() {
  try {
    const { data } = await axios.get('/api/qq/groups')
    qqGroupRows.value = data.groups || []
  } catch { /* 静默：离线时仅见 seen 注册表 */ }
}

async function toggleQqGroup(g, on) {
  const cur = new Set(qqGroupRows.value.filter(x => x.monitored).map(x => x.group_id))
  if (on) cur.add(g.group_id); else cur.delete(g.group_id)
  try {
    const { data } = await axios.put('/api/qq/config', { groups: [...cur] })
    const okIds = new Set(data.groups || [])
    qqGroupRows.value = qqGroupRows.value.map(x => ({ ...x, monitored: okIds.has(x.group_id) }))
    qqFlash('监控群已保存，即时生效')
  } catch (e) {
    qqFlash('保存失败：' + (e.response?.data?.detail || e.message), 'err')
  }
}

async function backfillQqGroup(g) {
  qqBfLoading.value = { ...qqBfLoading.value, [g.group_id]: true }
  try {
    const { data } = await axios.post('/api/qq/backfill', { group_id: g.group_id, count: 200, page_size: 20 })
    qqFlash(`【${g.group_name || g.group_id}】回填完成：新增 ${data.inserted ?? 0} 条`)
  } catch (e) {
    qqFlash('回填失败：' + (e.response?.data?.detail || e.message), 'err')
  } finally {
    qqBfLoading.value = { ...qqBfLoading.value, [g.group_id]: false }
  }
}
// 懒加载：进入「QQ群登录」tab 才拉状态/二维码，离开即停轮询（不在后台空转）
watch(tab, t => {
  if (t === 'qq') loadQqStatus()
  else stopQqQrPoll()
}, { immediate: true })
// ── 飞书授权（多应用）──────────────────────────────────────────────────────
// feishuStatus 已在 tabs 之前声明（聚合状态：count/last_fetch/last_run/authed/apps）
const feishuApps = ref([])
const feishuMsg = ref('')
const feishuMsgType = ref('')
const feishuRefreshing = ref(false)
const feishuRefreshingApp = ref('')
const feishuAuthLoading = ref('')
const feishuAppBusy = ref(false)
const feishuAppMsg = ref('')
const feishuAppMsgType = ref('')

const feishuAdding = ref(false)
const feishuAddForm = ref({ name: '', app_id: '', app_secret: '', redirect_uri: '', auth_mode: 'tenant' })
const feishuEditing = ref('')
const feishuEditForm = ref({ name: '', app_id: '', app_secret: '', redirect_uri: '', auth_mode: 'tenant' })

function appBadge(app) {
  if (!app.enabled || !app.creds_set) return 'warn'
  if (app.authed && !app.uat_expired) return 'ok'
  return 'warn'
}
function appStatusText(app) {
  if (!app.enabled) return '已禁用'
  if (!app.creds_set) return '缺凭据'
  if (!app.authed) return app.auth_mode === 'user' ? '未授权' : '鉴权失败'
  if (app.uat_expired) return 'Token 过期'
  return '已授权'
}

async function loadFeishuStatus() {
  try {
    const { data } = await axios.get('/api/feishu/status')
    feishuStatus.value = data
    feishuApps.value = data.apps || []
  } catch (e) { /* 静默 */ }
}

async function refreshFeishu() {
  feishuRefreshing.value = true
  feishuMsg.value = ''
  try {
    const { data } = await axios.post('/api/feishu/refresh')
    feishuMsg.value = data.ok
      ? `✅ 抓取完成，新增 ${data.added} 条消息`
      : `⚠️ ${data.error || '抓取失败'}`
    feishuMsgType.value = data.ok ? 'ok' : 'err'
    await loadFeishuStatus()
  } catch (e) {
    feishuMsg.value = '抓取失败：' + (e.response?.data?.detail || e.message)
    feishuMsgType.value = 'err'
  } finally {
    feishuRefreshing.value = false
  }
}

async function crawlFeishuApp(app) {
  feishuRefreshingApp.value = app.id
  feishuMsg.value = ''
  try {
    const { data } = await axios.post(`/api/feishu/apps/${app.id}/crawl`)
    feishuMsg.value = data.ok
      ? `✅ ${app.name}：新增 ${data.added} 条`
      : `⚠️ ${app.name}：${data.error || '抓取失败'}`
    feishuMsgType.value = data.ok ? 'ok' : 'err'
    await loadFeishuStatus()
  } catch (e) {
    feishuMsg.value = `${app.name} 抓取失败：` + (e.response?.data?.detail || e.message)
    feishuMsgType.value = 'err'
  } finally {
    feishuRefreshingApp.value = ''
  }
}

function startAddFeishuApp() {
  feishuAddForm.value = { name: '', app_id: '', app_secret: '', redirect_uri: '', auth_mode: 'tenant' }
  feishuAdding.value = true
}

async function submitAddFeishuApp() {
  if (!feishuAddForm.value.app_id.trim()) {
    feishuMsg.value = '请填入 App ID'; feishuMsgType.value = 'err'; return
  }
  feishuAppBusy.value = true
  try {
    await axios.post('/api/feishu/apps', {
      name: feishuAddForm.value.name.trim(),
      app_id: feishuAddForm.value.app_id.trim(),
      app_secret: feishuAddForm.value.app_secret.trim() || undefined,
      redirect_uri: feishuAddForm.value.redirect_uri.trim() || undefined,
      auth_mode: feishuAddForm.value.auth_mode,
    })
    feishuAdding.value = false
    feishuMsg.value = '✅ 应用已添加'; feishuMsgType.value = 'ok'
    await loadFeishuStatus()
  } catch (e) {
    feishuMsg.value = '添加失败：' + (e.response?.data?.detail || e.message)
    feishuMsgType.value = 'err'
  } finally {
    feishuAppBusy.value = false
  }
}

function toggleEditFeishuApp(app) {
  if (feishuEditing.value === app.id) {
    feishuEditing.value = ''
    return
  }
  feishuEditForm.value = {
    name: app.name, app_id: app.app_id, app_secret: '',
    redirect_uri: app.redirect_uri, auth_mode: app.auth_mode,
  }
  feishuAppMsg.value = ''
  feishuEditing.value = app.id
}

async function saveFeishuApp(app) {
  feishuAppBusy.value = true
  feishuAppMsg.value = ''
  try {
    const body = {
      name: feishuEditForm.value.name.trim(),
      app_id: feishuEditForm.value.app_id.trim(),
      redirect_uri: feishuEditForm.value.redirect_uri.trim(),
      auth_mode: feishuEditForm.value.auth_mode,
    }
    if (feishuEditForm.value.app_secret.trim()) body.app_secret = feishuEditForm.value.app_secret.trim()
    await axios.put(`/api/feishu/apps/${app.id}`, body)
    feishuAppMsg.value = '✅ 已保存'; feishuAppMsgType.value = 'ok'
    await loadFeishuStatus()
  } catch (e) {
    feishuAppMsg.value = '保存失败：' + (e.response?.data?.detail || e.message)
    feishuAppMsgType.value = 'err'
  } finally {
    feishuAppBusy.value = false
  }
}

async function toggleFeishuApp(app) {
  try {
    await axios.put(`/api/feishu/apps/${app.id}`, { enabled: !app.enabled })
    await loadFeishuStatus()
  } catch (e) {
    feishuMsg.value = '切换失败：' + (e.response?.data?.detail || e.message)
    feishuMsgType.value = 'err'
  }
}

async function deleteFeishuApp(app) {
  if (!await confirm(`确定删除应用「${app.name || app.app_id}」？已抓取的消息不会删除。`)) return
  try {
    await axios.delete(`/api/feishu/apps/${app.id}`)
    feishuEditing.value = ''
    await loadFeishuStatus()
  } catch (e) {
    feishuMsg.value = '删除失败：' + (e.response?.data?.detail || e.message)
    feishuMsgType.value = 'err'
  }
}

async function openFeishuAuth(app) {
  feishuAuthLoading.value = app.id
  feishuMsg.value = ''
  try {
    const { data } = await axios.get('/api/feishu/auth-url', { params: { app_id: app.id } })
    window.open(data.url, '_blank', 'width=800,height=600')
    feishuMsg.value = `已打开「${app.name}」授权窗口，完成后点「立即抓取」`
    feishuMsgType.value = 'ok'
  } catch (e) {
    feishuMsg.value = '获取授权链接失败：' + (e.response?.data?.detail || e.message)
    feishuMsgType.value = 'err'
  } finally {
    feishuAuthLoading.value = ''
  }
}

// ── 概览派生 ──────────────────────────────────────────────────────────────────
const deltaText = computed(() => {
  const d = overview.value.dau_delta
  if (d == null) return ''
  if (d > 0) return `↑ ${d}`
  if (d < 0) return `↓ ${-d}`
  return '持平'
})
const deltaClass = computed(() => {
  const d = overview.value.dau_delta || 0
  return d > 0 ? 'up' : d < 0 ? 'down' : 'flat'
})
const costSpark = computed(() =>
  sparkline((overview.value.cost_series || []).map(d => d.cost_usd), 120, 24)
)

// ── 用户表 ────────────────────────────────────────────────────────────────────
const userQuery = ref('')
const userFilter = ref('all')  // all | online | today
const userSort = ref({ key: '', dir: 'desc' })

function sortUsers(key) {
  if (userSort.value.key === key) {
    userSort.value = { key, dir: userSort.value.dir === 'asc' ? 'desc' : 'asc' }
  } else {
    userSort.value = { key, dir: 'desc' }
  }
}
function thCls(key, num = false) {
  return ['sortable', { r: num, sorted: userSort.value.key === key }]
}
function sortInd(key) {
  if (userSort.value.key !== key) return ''
  return userSort.value.dir === 'asc' ? ' ▲' : ' ▼'
}

const _userVal = {
  username:  u => u.username || '',
  last_seen: u => u.activity?.last_seen || '',
  days_30:   u => u.activity?.days_30 || 0,
  watchlist: u => u.watchlist_count || 0,
  calls:     u => u.tokens?.calls || 0,
  cost:      u => u.tokens?.cost_usd || 0,
  created:   u => u.created_at || '',
}
const displayUsers = computed(() => {
  const q = userQuery.value.trim().toLowerCase()
  let arr = users.value
  if (q) arr = arr.filter(u => (u.username||'').toLowerCase().includes(q) || (u.phone||'').includes(q) || (u.email||'').toLowerCase().includes(q))
  if (userFilter.value === 'online') arr = arr.filter(u => isOnline(u.username))
  if (userFilter.value === 'today') arr = arr.filter(u => u.activity?.active_today || isOnline(u.username))
  const { key, dir } = userSort.value
  if (key && _userVal[key]) {
    const get = _userVal[key]
    arr = [...arr].sort((a, b) => {
      const av = get(a), bv = get(b)
      const cmp = typeof av === 'string' ? av.localeCompare(bv) : av - bv
      return dir === 'asc' ? cmp : -cmp
    })
  }
  return arr
})

// ── 活跃统计 ──────────────────────────────────────────────────────────────────
const actDays = ref(30)
const dauW = 600, dauH = 100

const dauChart = computed(() => {
  const s = activity.value.dau_series || []
  if (!s.length) return { pts: '', area: '', max: 0 }
  const max = Math.max(1, ...s.map(d => d.users))
  const n = s.length
  const x = i => (n === 1 ? dauW / 2 : (i / (n - 1)) * dauW)
  const y = v => dauH - 4 - (v / max) * (dauH - 8)
  const pts = s.map((d, i) => `${x(i).toFixed(1)},${y(d.users).toFixed(1)}`).join(' ')
  const area = `0,${dauH} ` + pts + ` ${dauW},${dauH}`
  return { pts, area, max }
})

const retentionRows = computed(() => [...(activity.value.retention || [])].reverse())
const _maxFeature = computed(() => Math.max(1, ...(activity.value.by_feature || []).map(f => f.events)))
function heatPct(v) { return Math.max(2, (v / _maxFeature.value) * 100) }

async function setActDays(d) {
  actDays.value = d
  try {
    const { data } = await axios.get('/api/admin/activity', { params: { days: d } })
    activity.value = data
  } catch (e) { /* 静默 */ }
}

// ── 在线状态 ──────────────────────────────────────────────────────────────────
const _onlineSet = computed(() => new Set(onlineUsers.value.map(u => u.username)))
function isOnline(username) { return _onlineSet.value.has(username) }

// 在线用户当前会话时长文案：35分 / 1.2时（数据来自 /admin/presence 的 duration_mins）
function onlineDurText(username) {
  const u = onlineUsers.value.find(x => x.username === username)
  const m = u?.duration_mins || 0
  if (m >= 60) return ' · ' + (m / 60).toFixed(1) + '时'
  if (m >= 1) return ' · ' + Math.round(m) + '分'
  return ''
}

// ISO 时间取「时:分」：'2026-11-24T14:32:11' → '14:32'（今日最晚在线时间用）
function fmtHM(s) {
  if (!s) return ''
  const t = String(s)
  return t.length >= 16 ? t.slice(11, 16) : ''
}

// 今日活跃人数（在线 ∪ 今日有心跳/功能日志），供「今日活跃」筛选 pill 计数
const todayCount = computed(() =>
  users.value.filter(u => u.activity?.active_today || isOnline(u.username)).length
)

async function loadOnlineUsers() {
  try {
    const { data } = await axios.get('/api/admin/presence')
    onlineUsers.value = data.online || []
  } catch (e) { /* 静默 */ }
}

// ── 查询分布 ──────────────────────────────────────────────────────────────────
const peakHour = computed(() => {
  const h = queryDist.value.hourly || []
  if (!h.length) return 0
  let best = h[0]; h.forEach(x => { if (x.events > best.events) best = x })
  return best.hour
})
const peakHourEvents = computed(() => {
  const h = queryDist.value.hourly || []
  return h.find(x => x.hour === peakHour.value)?.events || 0
})
const _maxHour = computed(() => Math.max(1, ...(queryDist.value.hourly || []).map(h => h.events)))
function hourBarH(v) { return Math.max(2, (v / _maxHour.value) * 100) }

async function setQueryDays(d) {
  queryDays.value = d
  try {
    const { data } = await axios.get('/api/admin/query-distribution', { params: { days: d } })
    queryDist.value = data
  } catch (e) { /* 静默 */ }
}

// ── Token 趋势 ────────────────────────────────────────────────────────────────
const tokenDaily = computed(() => (tokens.value.daily_series || []).slice(-14))
const tokenMaxCost = computed(() => Math.max(0, ...tokenDaily.value.map(d => d.cost_usd || 0)))
function barH(c) {
  const max = tokenMaxCost.value
  if (!max) return 2
  return Math.max(2, (c / max) * 100)
}

// ── 研报 MAP 缓存 ─────────────────────────────────────────────────────────────
const mapCache = ref({ total: 0, by_model: [] })
async function loadMapCache() {
  try {
    const { data } = await axios.get('/api/research/map-cache-stats')
    mapCache.value = data || { total: 0, by_model: [] }
  } catch (e) { /* 静默 */ }
}
function mcPct(c) {
  const max = Math.max(1, ...(mapCache.value.by_model || []).map(m => m.count))
  return Math.max(3, (c / max) * 100)
}
function mcTierClass(t) { return t >= 100 ? 'hi' : t >= 60 ? 'mid' : 'lo' }

// ── 核心加载 ──────────────────────────────────────────────────────────────────
async function loadAll() {
  loading.value = true
  error.value = ''
  try {
    const [ov, us, tk, ac, ch, pres, qd] = await Promise.all([
      axios.get('/api/admin/overview'),
      axios.get('/api/admin/users'),
      axios.get('/api/admin/tokens'),
      axios.get('/api/admin/activity', { params: { days: actDays.value } }),
      axios.get('/api/admin/chats'),
      axios.get('/api/admin/presence'),
      axios.get('/api/admin/query-distribution', { params: { days: queryDays.value } }),
    ])
    overview.value = ov.data
    users.value = us.data.users
    tokens.value = tk.data
    activity.value = ac.data
    chatSessions.value = ch.data.sessions || []
    onlineUsers.value = pres.data.online || []
    queryDist.value = qd.data
  } catch (e) {
    error.value = e.response?.status === 403
      ? '无权访问：仅管理员可查看后台。'
      : ('加载失败：' + (e.response?.data?.detail || e.message))
  } finally {
    loading.value = false
  }
}

// ── 管理员配置 ────────────────────────────────────────────────────────────────
const adminBusyId = ref('')
const adminList = ref([])
const newAdmin = ref('')
const adminCfgBusy = ref(false)
const adminCfgMsg = ref('')
const adminCfgMsgType = ref('ok')

async function loadAdmins() {
  try {
    const { data } = await axios.get('/api/admin/admins')
    adminList.value = data.admins || []
    if (overview.value.admin_count != null) overview.value.admin_count = adminList.value.length
  } catch (e) { /* 静默 */ }
}

async function addAdmin() {
  const name = newAdmin.value.trim()
  if (!name) return
  adminCfgBusy.value = true; adminCfgMsg.value = ''
  try {
    const { data } = await axios.post('/api/admin/admins', { username: name })
    adminList.value = data.admins || []
    if (overview.value.admin_count != null) overview.value.admin_count = adminList.value.length
    newAdmin.value = ''
    adminCfgMsg.value = `已将「${name}」设为管理员`; adminCfgMsgType.value = 'ok'
  } catch (e) {
    adminCfgMsg.value = '添加失败：' + (e.response?.data?.detail || e.message)
    adminCfgMsgType.value = 'err'
  } finally { adminCfgBusy.value = false }
}

async function removeAdmin(a) {
  if (!await confirm(`确定撤销「${a.username}」的管理员权限吗？`)) return
  adminCfgBusy.value = true; adminCfgMsg.value = ''
  try {
    const { data } = await axios.delete(`/api/admin/admins/${encodeURIComponent(a.username)}`)
    adminList.value = data.admins || []
    if (overview.value.admin_count != null) overview.value.admin_count = adminList.value.length
    adminCfgMsg.value = `已撤销「${a.username}」的管理员权限`; adminCfgMsgType.value = 'ok'
  } catch (e) {
    adminCfgMsg.value = '撤销失败：' + (e.response?.data?.detail || e.message)
    adminCfgMsgType.value = 'err'
  } finally { adminCfgBusy.value = false }
}

async function toggleAdmin(u, makeAdmin) {
  const verb = makeAdmin ? '设为管理员' : '取消其管理员'
  if (!await confirm(`确定要将「${u.username}」${verb}吗？`)) return
  adminBusyId.value = u.id
  error.value = ''
  try {
    const { data } = await axios.post(`/api/admin/users/${u.id}/admin`, { is_admin: makeAdmin })
    Object.assign(u, data.user)
    await loadAdmins()
  } catch (e) {
    error.value = '操作失败：' + (e.response?.data?.detail || e.message)
  } finally { adminBusyId.value = '' }
}

async function openWatchlist(u) {
  try {
    const { data } = await axios.get(`/api/admin/users/${u.id}/watchlist`)
    wlModal.value = data
  } catch (e) {
    error.value = '加载自选股失败：' + (e.response?.data?.detail || e.message)
  }
}

async function openUserChats(u) {
  try {
    const { data } = await axios.get(`/api/admin/users/${u.id}/chats`)
    chatSessions.value = data.sessions || []
    chatFilterUser.value = u.username
    tab.value = 'chats'
  } catch (e) {
    error.value = '加载对话失败：' + (e.response?.data?.detail || e.message)
  }
}

async function openChat(s) {
  chatModal.value = { session: s, messages: [], loading: true }
  try {
    const { data } = await axios.get(`/api/admin/chats/${s.session_id}`)
    chatModal.value = { session: s, messages: data.messages || [], loading: false }
  } catch (e) {
    chatModal.value = { session: s, messages: [], loading: false,
      err: e.response?.data?.detail || e.message }
  }
}

async function clearChatFilter() {
  chatFilterUser.value = ''
  try {
    const { data } = await axios.get('/api/admin/chats')
    chatSessions.value = data.sessions || []
  } catch (e) { /* 静默 */ }
}

let _presenceTimer = null
onMounted(() => {
  loadAll()
  loadMapCache()
  initResearch()
  initAiPicks()
  loadFcStatus()
  loadFeishuStatus()
  loadPushStatus()
  loadPushChats()
  if (isSuper.value) loadAdmins()
  _presenceTimer = setInterval(loadOnlineUsers, 30_000)
})
onUnmounted(() => {
  if (_presenceTimer) clearInterval(_presenceTimer)
  stopQqQrPoll()
})
</script>

<style scoped>
/* ── 基础布局 ───────────────────────────────────────────────────────── */
.admin-view {
  padding: 20px 24px 40px;
  max-width: 1360px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* ── 页头（结构用全站 qf-page-head，这里只留刷新按钮样式）──────────── */
.hdr-refresh {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 14px;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-2);
  border-radius: 8px;
  font-size: 13px;
  cursor: pointer;
  transition: all .15s;
  white-space: nowrap;
}
.hdr-refresh:hover:not(:disabled) { background: var(--bg-hover); color: var(--text-1); }
.hdr-refresh:disabled { opacity: .55; cursor: default; }
.ri { flex-shrink: 0; }
@keyframes spin { to { transform: rotate(360deg); } }
.spin { animation: spin .8s linear infinite; }

/* ── 指标卡 ────────────────────────────────────────────────────────── */
.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: 10px;
}
.mc {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 14px;
  position: relative;
  overflow: hidden;
  transition: box-shadow .15s;
}
.mc:hover { box-shadow: 0 2px 12px rgba(0,0,0,0.08); }
.mc-accent { border-color: var(--accent); }
.mc-accent .mc-val { color: var(--accent); }
.mc-online { border-color: #16a34a33; }
.mc-icon {
  width: 32px;
  height: 32px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  margin-top: 2px;
}
.mc-blue   { background: rgba(59,130,246,0.12);  color: #3b82f6; }
.mc-green  { background: rgba(34,197,94,0.12);   color: #22c55e; }
.mc-emerald{ background: rgba(16,185,129,0.12);  color: #10b981; }
.mc-purple { background: rgba(139,92,246,0.12);  color: #8b5cf6; }
.mc-orange { background: rgba(249,115,22,0.12);  color: #f97316; }
.mc-cyan   { background: rgba(6,182,212,0.12);   color: #06b6d4; }
.mc-red    { background: rgba(239,68,68,0.12);   color: #ef4444; }
.mc-body { flex: 1; min-width: 0; }
.mc-label {
  font-size: 11px;
  color: var(--text-3);
  letter-spacing: 0.04em;
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 3px;
}
.mc-val { font-family: var(--font-num); font-size: 22px; font-weight: 700; color: var(--text-1); line-height: 1.1; margin-bottom: 3px; font-variant-numeric: tabular-nums; }
.mc-sub { font-size: 11px; color: var(--text-3); }
.mc-spark { width: 100%; height: 24px; display: block; margin-top: 6px; }
.spark-line { fill: none; stroke: var(--accent); stroke-width: 1.5; vector-effect: non-scaling-stroke; }
.spark-area { fill: var(--accent); opacity: .12; stroke: none; }
.delta { font-size: 10px; font-weight: 600; padding: 1px 5px; border-radius: 6px; }
.delta.up   { color: var(--success); background: rgba(22,163,74,.12); }
.delta.down { color: var(--danger); background: rgba(220,38,38,.12); }
.delta.flat { color: var(--text-3); background: var(--bg-hover); }
.mc-online-names { display: flex; flex-wrap: wrap; gap: 3px 8px; margin-top: 4px; }
.online-pip {
  font-size: 11px;
  color: var(--success);
  background: rgba(22,163,74,.1);
  border-radius: 4px;
  padding: 1px 5px;
}

/* ── 分组导航（一级：大类）────────────────────────────────────────── */
.grp-nav {
  position: sticky;
  top: 0;
  z-index: 11;
  background: var(--bg-base, var(--bg-surface));
  margin: 0 -24px;
  padding: 6px 24px;
}
.grp-nav-scroll {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
}
.grp-nav-scroll::-webkit-scrollbar { display: none; }
/* 分组按钮用全站 qf-seg 分段控制器（global.css），这里只留图标与在线点 */
.grp-ico { font-size: 13px; line-height: 1; }
.grp-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--success);
  box-shadow: 0 0 0 2px rgba(22,163,74,.25);
}

/* ── Tab 导航（二级：组内页签）────────────────────────────────────── */
.tab-nav {
  border-bottom: 1px solid var(--border);
  position: sticky;
  top: 46px;   /* 紧贴 qf-seg 分组条下沿 */
  z-index: 10;
  background: var(--bg-base, var(--bg-surface));
  margin: 0 -24px;
  padding: 0 24px;
}
.tab-nav-scroll {
  display: flex;
  gap: 0;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
}
.tab-nav-scroll::-webkit-scrollbar { display: none; }
.tab-btn {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 16px;
  border: none;
  background: none;
  color: var(--text-3);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  border-bottom: 2px solid transparent;
  margin-bottom: -1px;
  transition: all .15s;
}
.tab-btn:hover { color: var(--text-1); }
.tab-btn.active { color: var(--accent); border-bottom-color: var(--accent); }
.tab-badge {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 8px;
  background: rgba(22,163,74,.15);
  color: var(--success);
  font-weight: 600;
}

/* ── 内容区 ────────────────────────────────────────────────────────── */
.content-area {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* ── 卡片 ──────────────────────────────────────────────────────────── */
.card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
  overflow: hidden;
}
.card.no-pad { padding: 0; }
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
  gap: 8px;
  flex-wrap: wrap;
}
.card-title { font-size: 13px; font-weight: 600; color: var(--text-1); }
.card-meta  { font-size: 12px; color: var(--text-3); }

/* ── 两列布局 ──────────────────────────────────────────────────────── */
.two-col { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }

/* ── 图表 ──────────────────────────────────────────────────────────── */
.chart-card { }
.dau-svg { width: 100%; height: 100px; display: block; }
.dau-line { fill: none; stroke: var(--accent); stroke-width: 2; vector-effect: non-scaling-stroke; }
.dau-area { stroke: none; }
.chart-foot {
  display: flex;
  justify-content: space-between;
  font-size: 11px;
  color: var(--text-3);
  margin-top: 4px;
  font-family: var(--font-mono);
}
.chart-peak { color: var(--text-2); }
.chart-empty { height: 100px; display: flex; align-items: center; justify-content: center; color: var(--text-3); font-size: 13px; }

/* 查询量级 */
.vol-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.vol-item { background: var(--bg-hover); border-radius: 8px; padding: 10px 12px; }
.vol-label { font-size: 11px; color: var(--text-3); letter-spacing: .03em; }
.vol-val { font-family: var(--font-num); font-size: 18px; font-weight: 700; color: var(--text-1); margin: 2px 0; font-variant-numeric: tabular-nums; }
.vol-sub { font-size: 11px; color: var(--text-3); }
.vol-up .vol-val { color: var(--success); }
.vol-down .vol-val { color: var(--danger); }

/* 小时分布 */
.hour-chart {
  display: flex;
  align-items: flex-end;
  gap: 2px;
  height: 80px;
  border-bottom: 1px solid var(--border);
  padding-top: 6px;
}
.hc-col { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; height: 100%; }
.hc-bar { width: 72%; min-height: 2px; background: var(--accent); opacity: .55; border-radius: 2px 2px 0 0; transition: height .3s; }
.hc-bar.peak { opacity: 1; background: #f59e0b; }
.hc-col:hover .hc-bar { opacity: 1; }
.hc-x { font-size: 9px; color: var(--text-3); margin-top: 3px; font-family: var(--font-mono); }

/* 功能热度 */
.heat-row { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.heat-name { width: 60px; font-size: 12px; color: var(--text-2); flex-shrink: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.heat-track { flex: 1; background: var(--bg-hover); border-radius: 3px; height: 14px; overflow: hidden; }
.heat-fill { height: 100%; background: var(--accent); border-radius: 3px; transition: width .3s; opacity: .75; }
.heat-num { width: 80px; text-align: right; font-size: 12px; color: var(--text-1); font-variant-numeric: tabular-nums; flex-shrink: 0; }
.heat-u { color: var(--text-3); margin-left: 4px; }

/* 分段选择器 */
.seg-group { display: flex; gap: 3px; }
.seg {
  padding: 3px 10px;
  border: 1px solid var(--border);
  background: transparent;
  color: var(--text-3);
  border-radius: 12px;
  font-size: 11px;
  cursor: pointer;
  transition: all .12s;
}
.seg.active { background: var(--accent); color: #fff; border-color: var(--accent); }

/* ── 表格 ──────────────────────────────────────────────────────────── */
.tbl-wrap { overflow-x: auto; -webkit-overflow-scrolling: touch; }
.tbl { width: 100%; border-collapse: collapse; font-size: 13px; }
.tbl th {
  text-align: left;
  padding: 9px 12px;
  font-size: 11px;
  font-weight: 600;
  color: var(--text-3);
  letter-spacing: 0.04em;
  text-transform: uppercase;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
  background: var(--bg-hover);
  position: sticky;
  top: 0;
}
.tbl th.sortable { cursor: pointer; user-select: none; }
.tbl th.sortable:hover { color: var(--text-1); }
.tbl th.sorted { color: var(--accent); }
.tbl td { padding: 9px 12px; border-bottom: 1px solid var(--border); color: var(--text-2); vertical-align: middle; }
.tbl.compact th, .tbl.compact td { padding: 6px 12px; }
.tbl tbody tr:hover { background: var(--bg-hover); }
.tbl .r { text-align: right; font-variant-numeric: tabular-nums; }
.bold { color: var(--text-1); font-weight: 600; }
.muted { color: var(--text-3); }
.mono { font-family: var(--font-mono); }
.text-xs { font-size: 12px; }

/* ── 工具栏 ─────────────────────────────────────────────────────────── */
.toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  flex-wrap: wrap;
}
.search-box {
  flex: 0 0 220px;
  padding: 6px 10px;
  font-size: 13px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--bg-base, var(--bg-hover));
  color: var(--text-1);
}
.search-box:focus { outline: none; border-color: var(--accent); }
.filter-pills { display: flex; gap: 6px; }
.pill {
  padding: 4px 10px;
  font-size: 12px;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-3);
  border-radius: 14px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 5px;
  transition: all .12s;
}
.pill:hover { color: var(--text-1); }
.pill.active { background: var(--accent); color: #fff; border-color: var(--accent); }
.pill-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--success); }
.toolbar-count { font-size: 12px; color: var(--text-3); margin-left: auto; }

/* ── 用户行 ─────────────────────────────────────────────────────────── */
.user-cell { display: flex; align-items: center; gap: 7px; }
.user-email { font-size: 11px; color: var(--text-3); margin-top: 1px; }
.live-dot {
  width: 7px; height: 7px; border-radius: 50%;
  background: var(--success); flex-shrink: 0;
  box-shadow: 0 0 0 2px rgba(22,163,74,.25);
  animation: livepulse 2s ease-in-out infinite;
}
@keyframes livepulse { 0%,100% { box-shadow: 0 0 0 2px rgba(22,163,74,.25); } 50% { box-shadow: 0 0 0 4px rgba(22,163,74,.1); } }
.row-online td:first-child { position: relative; }
.status-online { color: var(--success); font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; }
.status-today  { color: var(--success); font-size: 12px; font-weight: 600; }
/* 「今日活跃 · HH:MM」的时间尾巴：弱化显示，突出状态本身 */
.today-time { color: var(--text-3); font-weight: 400; margin-left: 5px; font-family: var(--font-mono); font-size: 11px; font-variant-numeric: tabular-nums; }

/* ── 徽章 ───────────────────────────────────────────────────────────── */
.badge {
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 8px;
  background: var(--bg-hover);
  color: var(--text-3);
  border: 1px solid var(--border);
  white-space: nowrap;
}
.badge.admin { background: rgba(225,29,42,.1); color: #e11d2a; border-color: rgba(225,29,42,.25); }
.badge.super { background: rgba(139,92,246,.12); color: #8b5cf6; border-color: rgba(139,92,246,.3); }

/* ── 操作按钮 ───────────────────────────────────────────────────────── */
.row-actions { display: flex; gap: 8px; white-space: nowrap; }
.act-btn {
  padding: 3px 8px;
  font-size: 12px;
  border: 1px solid var(--border);
  background: var(--bg-hover);
  color: var(--accent);
  border-radius: 6px;
  cursor: pointer;
  transition: all .12s;
}
.act-btn:hover:not(:disabled) { background: var(--accent); color: #fff; border-color: var(--accent); }
.act-btn:disabled { opacity: .45; cursor: default; color: var(--text-3); }
.act-btn.muted { color: var(--text-3); }
.act-btn.on { background: rgba(59,130,246,.12); color: var(--accent); border-color: var(--accent); font-weight: 600; }
.act-btn.danger { color: var(--danger); }
.act-btn.danger:hover:not(:disabled) { background: var(--danger); border-color: var(--danger); color: #fff; }
.link-btn { background: none; border: none; color: var(--accent); cursor: pointer; font-size: 13px; padding: 0; }
.link-btn:hover { text-decoration: underline; }

/* ── 表单 ───────────────────────────────────────────────────────────── */
.form-row { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
.form-row.slim { max-width: 440px; }
.form-input {
  flex: 1;
  min-width: 160px;
  padding: 8px 12px;
  font-size: 13px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-hover);
  color: var(--text-1);
}
.form-input:focus { outline: none; border-color: var(--accent); }
.form-select {
  padding: 8px 10px;
  font-size: 13px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-hover);
  color: var(--text-1);
  cursor: pointer;
}
.btn-primary {
  padding: 8px 18px;
  font-size: 13px;
  font-weight: 600;
  border: none;
  border-radius: 8px;
  background: var(--accent);
  color: #fff;
  cursor: pointer;
  white-space: nowrap;
  transition: opacity .12s;
}
.btn-primary:disabled { opacity: .55; cursor: default; }
.btn-ghost {
  padding: 8px 18px; font-size: 13px; font-weight: 600; border-radius: 8px;
  background: transparent; border: 1.5px solid var(--border); color: var(--text-2);
  cursor: pointer; white-space: nowrap; transition: border-color .12s, color .12s;
}
.btn-ghost:hover { border-color: var(--accent); color: var(--accent); }
.btn-ghost:disabled { opacity: .55; cursor: default; }
.btn-row { display: flex; gap: 10px; flex-wrap: wrap; }
/* 飞书凭据配置 */
.feishu-alert {
  background: rgba(240,180,40,.1); border: 1px solid rgba(240,180,40,.35);
  color: var(--text-1); padding: 10px 14px; border-radius: 8px;
  font-size: 13px; line-height: 1.7; margin-bottom: 14px;
}
.feishu-alert code { background: var(--bg-2); padding: 0 5px; border-radius: 4px; font-size: 12px; }
.feishu-app-card {
  background: var(--bg-2); border: 1px solid var(--border); border-radius: 10px;
  padding: 14px 16px; margin-bottom: 12px;
}
.feishu-app-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.app-id-line { font-size: 12px; margin-top: 4px; }
.feishu-edit-form {
  margin-top: 12px; padding-top: 12px; border-top: 1px dashed var(--border);
  display: flex; flex-direction: column; gap: 10px;
}
.btn-ghost.danger { color: #e05a5a; border-color: rgba(224,90,90,.4); }
.btn-ghost.danger:hover { border-color: #e05a5a; color: #e05a5a; }
.feishu-creds {
  background: var(--bg-2); border: 1px solid var(--border); border-radius: 10px;
  padding: 14px 16px; margin-bottom: 4px; display: flex; flex-direction: column; gap: 10px;
}
.cred-row { display: flex; align-items: center; gap: 12px; }
.cred-label { width: 86px; flex-shrink: 0; font-size: 13px; font-weight: 600; color: var(--text-2); }
.cred-input {
  flex: 1; min-width: 0; background: var(--bg-1); border: 1px solid var(--border);
  border-radius: 8px; color: var(--text-1); padding: 7px 11px; font-size: 13px; outline: none;
}
.cred-input:focus { border-color: var(--accent); }
.cred-ok { font-size: 12.5px; color: var(--success); align-self: center; }

.seg-row { display: inline-flex; gap: 0; border: 1.5px solid var(--border); border-radius: 8px; overflow: hidden; flex-wrap: wrap; }
.seg-btn {
  padding: 7px 14px; font-size: 13px; font-weight: 600; border: none;
  background: transparent; color: var(--text-2); cursor: pointer; transition: background .12s, color .12s;
}
.seg-btn + .seg-btn { border-left: 1.5px solid var(--border); }
.seg-btn.active { background: var(--accent); color: #fff; }
.seg-btn:disabled { opacity: .55; cursor: default; }
.fc-info-box {
  min-width: 200px; background: var(--bg-2); border: 1px solid var(--border);
  border-radius: 10px; padding: 14px 16px; display: flex; flex-direction: column; gap: 10px;
}
.info-row { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.info-label { font-size: 12px; color: var(--text-3); }
.info-val { font-size: 13px; font-weight: 600; color: var(--text-1); }
.warn-text { color: var(--danger) !important; font-weight: 400 !important; font-size: 12px !important; }
.form-msg { margin-top: 10px; font-size: 13px; padding: 7px 12px; border-radius: 7px; }
.form-msg.ok  { background: rgba(22,163,74,.1); color: var(--success); }
.form-msg.err { background: rgba(239,68,68,.1); color: var(--danger); }
.hint-text { font-size: 12px; color: var(--text-3); line-height: 1.6; margin: 0 0 4px; }

/* ── 标签 ───────────────────────────────────────────────────────────── */
.tag { display: inline-block; font-size: 11px; padding: 1px 6px; margin-right: 3px; background: rgba(37,99,235,.1); color: var(--accent); border-radius: 6px; }
/* ── 每日定时·今日进度 ─────────────────────────────────────────────── */
.daily-prog { margin: 4px 0 12px; }
.daily-prog-bar {
  display: flex; height: 8px; border-radius: 6px; overflow: hidden;
  background: var(--bg-hover); border: 1px solid var(--border);
}
.dp-seg { height: 100%; transition: width .4s ease; }
.dp-seg.done    { background: var(--success); }
.dp-seg.running { background: #3b82f6; }
.dp-seg.queued  { background: #f59e0b; }
.dp-seg.failed  { background: var(--danger); }
.daily-prog-stats { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 7px; font-size: 12px; }
.dp-stat { display: inline-flex; align-items: center; gap: 4px; color: var(--text-2); }
.dp-stat::before { content: '●'; font-size: 9px; }
.dp-stat.done::before    { color: var(--success); }
.dp-stat.running::before { color: #3b82f6; }
.dp-stat.queued::before  { color: #f59e0b; }
.dp-stat.pending::before { color: var(--text-3); }
.dp-stat.failed::before  { color: var(--danger); }

.tag-list { display: flex; flex-wrap: wrap; gap: 7px; margin-bottom: 10px; }
.kw-tag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 8px 4px 9px;
  font-size: 13px;
  background: var(--bg-hover);
  border: 1px solid var(--border);
  border-radius: 14px;
}
.kw-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--text-3); flex: none; }
.kw-tag.st-done    .kw-dot { background: var(--success); }
.kw-tag.st-running .kw-dot { background: #3b82f6; animation: kwPulse 1.1s ease-in-out infinite; }
.kw-tag.st-queued  .kw-dot { background: #f59e0b; }
.kw-tag.st-failed  .kw-dot { background: var(--danger); }
.kw-tag.st-done    { border-color: rgba(22,163,74,.4);  background: rgba(22,163,74,.07); }
.kw-tag.st-running { border-color: rgba(59,130,246,.55); background: rgba(59,130,246,.1); font-weight: 600; }
.kw-tag.st-queued  { border-color: rgba(245,158,11,.5);  background: rgba(245,158,11,.08); }
.kw-tag.st-failed  { border-color: rgba(220,38,38,.4);  background: rgba(220,38,38,.06); }
@keyframes kwPulse { 0%,100% { opacity: 1; } 50% { opacity: .3; } }
.kw-tag.manual::after { content: '＋'; font-size: 11px; color: var(--accent); margin-left: 1px; }
.kw-x { border: none; background: none; cursor: pointer; color: var(--text-3); font-size: 15px; line-height: 1; padding: 0; }
.kw-x:hover { color: var(--danger); }

/* ── 每日定时·筛选工具条 ─────────────────────────────────────────────── */
.daily-toolbar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 10px; }
.daily-filters { display: flex; flex-wrap: wrap; gap: 6px; }
.df-chip {
  display: inline-flex; align-items: center; gap: 5px;
  border: 1px solid var(--border); background: var(--bg-hover); color: var(--text-2);
  border-radius: 14px; padding: 3px 10px; font-size: 12px; cursor: pointer;
  transition: border-color .15s, color .15s, background .15s;
}
.df-chip:hover { border-color: var(--accent); color: var(--accent); }
.df-cnt { font-size: 11px; opacity: .65; font-variant-numeric: tabular-nums; }
.df-chip.on { background: var(--accent); border-color: var(--accent); color: #fff; }
.df-chip.on .df-cnt { opacity: .9; }
.df-chip.failed:not(.on)  { border-color: rgba(220,38,38,.4);  color: var(--danger); }
.df-chip.running:not(.on) { border-color: rgba(59,130,246,.45); color: #3b82f6; }
.df-chip.queued:not(.on)  { border-color: rgba(245,158,11,.45); color: #f59e0b; }
.df-chip.done:not(.on)    { border-color: rgba(22,163,74,.4);   color: var(--success); }
.df-search { flex: 1; min-width: 140px; max-width: 240px; height: 28px; padding: 0 10px; font-size: 12px; }
.daily-more { text-align: center; margin: 6px 0 2px; }
.btn-ghost.sm { font-size: 12px; padding: 3px 12px; border-radius: 14px; }

/* ── AI 荐股 ────────────────────────────────────────────────────────── */
.status-badge { font-size: 11px; padding: 2px 8px; border-radius: 8px; font-weight: 600; }
.status-badge.running { color: #f59e0b; background: rgba(245,158,11,.12); }
.status-badge.done    { color: var(--success); background: rgba(22,163,74,.12); }
.status-badge.idle    { color: var(--text-3); background: var(--bg-hover); }
.ap-status-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
  gap: 8px;
  margin-bottom: 14px;
}
.ap-kv { background: var(--bg-hover); border-radius: 8px; padding: 10px 12px; }
.ap-k { font-size: 11px; color: var(--text-3); }
.ap-v { font-family: var(--font-num); font-size: 15px; font-weight: 600; color: var(--text-1); margin-top: 3px; font-variant-numeric: tabular-nums; }
.noteg { font-size: 10px; margin-left: 5px; padding: 1px 5px; border-radius: 6px; background: rgba(240,180,40,.14); color: #b8860b; }
.rs-summary { max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.fail-badge  { font-size: 10px; margin-left: 5px; padding: 1px 5px; border-radius: 4px; background: rgba(220,38,38,.12); color: var(--danger); font-weight: 600; }
.daily-badge { font-size: 10px; margin-left: 5px; padding: 1px 5px; border-radius: 4px; background: rgba(59,130,246,.12); color: var(--accent); font-weight: 600; }
.row-err { background: rgba(220,38,38,.03); }
.err-text { color: var(--danger); }

/* ── 研报任务卡片 ───────────────────────────────────────────────────── */
.job-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; }
.job-card { background: var(--bg-hover); border: 1px solid var(--border); border-radius: 10px; padding: 12px; }
.job-card.cancelling { opacity: .7; }
.job-top { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.job-kw { font-size: 14px; font-weight: 600; color: var(--text-1); flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.job-pct { font-size: 13px; font-weight: 600; color: var(--accent); font-variant-numeric: tabular-nums; }
.job-cancel { padding: 2px 8px; font-size: 11px; border: 1px solid var(--border); background: var(--bg-surface); color: var(--text-2); border-radius: 5px; cursor: pointer; }
.job-cancel:hover { color: var(--danger); border-color: var(--danger); }
.job-cancel.force { color: var(--danger); border-color: var(--danger); }
.job-bar { height: 5px; background: var(--border); border-radius: 3px; overflow: hidden; margin-bottom: 8px; }
.job-fill { height: 100%; background: var(--accent); border-radius: 3px; transition: width .4s; }
.job-fill.indet { background: #f59e0b; animation: pulse 1.1s ease-in-out infinite; }
@keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: .4; } }
.job-stage-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: 6px; }
.job-meta { display: flex; flex-wrap: wrap; gap: 5px; }
.job-stage { font-size: 12px; color: var(--text-2); font-weight: 600; flex: 1; min-width: 0; }
.chip { font-size: 11px; color: var(--text-3); background: var(--bg-surface); border-radius: 4px; padding: 1px 6px; font-variant-numeric: tabular-nums; }
.chip.accent { color: var(--accent); }
.chip.time { color: var(--text-2); }
.chip.cache { color: var(--success); }

/* ── 等待队列 ───────────────────────────────────────────────────────── */
.queue-list { display: flex; flex-direction: column; gap: 6px; }
.queue-row { display: flex; align-items: center; gap: 10px; padding: 8px 10px; background: var(--bg-hover); border: 1px solid var(--border); border-radius: 8px; }
.queue-pos { width: 22px; height: 22px; flex: none; display: flex; align-items: center; justify-content: center; font-size: 12px; font-weight: 700; color: var(--text-2); background: var(--bg-surface); border-radius: 50%; }
.queue-kw { font-size: 14px; font-weight: 600; color: var(--text-1); flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.queue-meta { font-size: 12px; white-space: nowrap; }
.queue-kws { color: var(--text-3); font-weight: 400; font-size: 12px; }
.queue-acts { display: flex; align-items: center; gap: 6px; flex: none; }
.ord-btn { width: 26px; height: 26px; flex: none; display: flex; align-items: center; justify-content: center; font-size: 13px; line-height: 1; color: var(--text-2); background: var(--bg-surface); border: 1px solid var(--border); border-radius: 6px; cursor: pointer; }
.ord-btn:hover:not(:disabled) { color: var(--text-1); border-color: var(--accent, #4a9eff); }
.ord-btn:disabled { opacity: .35; cursor: not-allowed; }
.rs-kws { font-size: 11px; color: var(--text-3); font-weight: 400; margin-top: 2px; }

/* ── 研报 MAP 模型分布 ──────────────────────────────────────────────── */
.mc-model-list { display: flex; flex-direction: column; gap: 8px; }
.mc-model-row { display: grid; grid-template-columns: 36px 1fr 1fr 52px; align-items: center; gap: 10px; }
.tier-badge { font-size: 11px; font-weight: 700; text-align: center; border-radius: 5px; padding: 2px 0; }
.tier-badge.hi  { color: #7c3aed; background: rgba(124,58,237,.13); }
.tier-badge.mid { color: var(--cyan); background: rgba(8,145,178,.13); }
.tier-badge.lo  { color: var(--text-3); background: var(--bg-hover); }
.model-name { font-size: 13px; font-weight: 600; color: var(--text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.model-track { height: 8px; background: var(--bg-hover); border-radius: 4px; overflow: hidden; }
.model-fill { height: 100%; background: linear-gradient(90deg, #6366f1, #3b82f6); border-radius: 4px; transition: width .3s; }
.model-cnt { font-size: 12px; color: var(--text-2); text-align: right; }
.icon-btn { background: none; border: none; cursor: pointer; color: var(--text-3); font-size: 13px; margin-left: 4px; }
.icon-btn:hover { color: var(--text-1); }

/* ── Token 趋势 ─────────────────────────────────────────────────────── */
.cost-bars {
  display: flex;
  align-items: flex-end;
  gap: 3px;
  height: 90px;
  padding-top: 6px;
  border-bottom: 1px solid var(--border);
  margin-bottom: 4px;
}
.cb-col { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; height: 100%; min-width: 0; }
.cb-bar { width: 68%; max-width: 20px; min-height: 2px; background: var(--accent); opacity: .72; border-radius: 3px 3px 0 0; transition: height .3s; }
.cb-col:hover .cb-bar { opacity: 1; }
.cb-x { font-size: 9px; color: var(--text-3); margin-top: 3px; font-family: var(--font-mono); white-space: nowrap; }

/* ── 公众号 ─────────────────────────────────────────────────────────── */
.fc-status-badge { display: flex; align-items: center; gap: 5px; font-size: 12px; padding: 3px 8px; border-radius: 8px; }
.fc-status-badge.ok   { color: var(--success); background: rgba(22,163,74,.1); }
.fc-status-badge.warn { color: #f59e0b; background: rgba(245,158,11,.1); }
.fc-dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.fc-layout { display: flex; gap: 24px; align-items: flex-start; flex-wrap: wrap; margin-top: 12px; }
.fc-qr-wrap { flex-shrink: 0; }
.fc-qr-box {
  position: relative;
  width: 200px;
  height: 200px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-surface);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}
.fc-qr-img { width: 100%; height: 100%; object-fit: contain; }
.fc-qr-img.dim { opacity: .18; }
.fc-mask {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  text-align: center;
  font-size: 13px;
  color: var(--text-1);
  background: rgba(255,255,255,.85);
}
.fc-mask.done { background: rgba(22,163,74,.12); color: var(--success); font-size: 16px; font-weight: 600; }
.fc-placeholder {
  width: 200px;
  height: 200px;
  border: 1px dashed var(--border);
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  color: var(--text-3);
  text-align: center;
  padding: 16px;
}
.fc-steps { display: flex; flex-direction: column; gap: 10px; padding-top: 4px; }
.step-list { display: flex; flex-direction: column; gap: 4px; }
.step { font-size: 12px; color: var(--text-2); margin: 0; }

/* ── 聊天过滤条 ─────────────────────────────────────────────────────── */
.filter-notice {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 14px;
  font-size: 13px;
  color: var(--text-2);
  border-bottom: 1px solid var(--border);
  background: var(--bg-hover);
}

/* ── 空状态 ─────────────────────────────────────────────────────────── */
.empty-state { text-align: center; color: var(--text-3); padding: 24px; font-size: 13px; }

/* ── 弹层 ───────────────────────────────────────────────────────────── */
.overlay {
  position: fixed;
  inset: 0;
  background: rgba(0,0,0,.5);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 2000;
}
.modal {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  width: min(720px, 94vw);
  max-height: 82vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  box-shadow: 0 24px 64px rgba(0,0,0,.3);
}
.modal.modal-wide { width: min(780px, 96vw); }
.modal-hdr {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 16px 20px;
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}
.modal-ttl { font-size: 15px; font-weight: 700; color: var(--text-1); }
.modal-sub { font-size: 12px; color: var(--text-3); margin-top: 2px; }
.modal-x { background: none; border: none; font-size: 22px; color: var(--text-3); cursor: pointer; line-height: 1; }
.modal-body { overflow-y: auto; }

/* ── 对话内容 ────────────────────────────────────────────────────────── */
.chat-body { padding: 16px 20px; display: flex; flex-direction: column; gap: 14px; }
.chat-msg { display: flex; flex-direction: column; gap: 4px; }
.chat-msg.user { align-items: flex-end; }
.chat-role {
  font-size: 11px;
  color: var(--text-3);
  display: flex;
  align-items: center;
  gap: 8px;
}
.chat-ts { font-family: var(--font-mono); }
.chat-bubble {
  max-width: 82%;
  padding: 9px 13px;
  border-radius: 12px;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}
.chat-msg.user .chat-bubble { background: var(--accent); color: #fff; border-bottom-right-radius: 3px; }
.chat-msg.assistant .chat-bubble { background: var(--bg-hover); color: var(--text-1); border-bottom-left-radius: 3px; }

/* ── LLM 嵌入 ────────────────────────────────────────────────────────── */
.llm-wrap :deep(.llm-wrap) { padding: 0; }
.llm-wrap :deep(.llm-header) { display: none; }

/* ── 错误条 ──────────────────────────────────────────────────────────── */
.err-banner {
  padding: 12px 16px;
  border-radius: 8px;
  background: rgba(239,68,68,.1);
  color: var(--danger);
  border: 1px solid rgba(239,68,68,.3);
  font-size: 13px;
}

/* ── 响应式 ──────────────────────────────────────────────────────────── */
@media (max-width: 900px) {
  .two-col { grid-template-columns: 1fr; }
  .metric-grid { grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); }
}
@media (max-width: 768px) {
  .admin-view { padding: 12px 14px 32px; gap: 12px; }
  .grp-nav { margin: 0 -14px; padding: 6px 14px; }
  .tab-nav { margin: 0 -14px; padding: 0 14px; }
  .grp-nav .qf-seg-item { padding: 5px 10px; font-size: 12px; }
  .metric-grid { grid-template-columns: 1fr 1fr; }
  .vol-grid { grid-template-columns: 1fr 1fr; }
  .toolbar { gap: 8px; }
  .search-box { flex: 1 1 160px; min-width: 0; }
  .filter-pills { overflow-x: auto; -webkit-overflow-scrolling: touch; flex-wrap: nowrap; }
  .fc-layout { flex-direction: column; }
  .fc-qr-box, .fc-placeholder { width: 180px; height: 180px; }
  .job-grid { grid-template-columns: 1fr; }
  .queue-meta { display: none; }
  /* 等待队列操作按钮：窄屏换行防溢出 */
  .queue-acts { flex-wrap: wrap; gap: 4px; }
  /* 飞书凭据行：纵向堆叠 */
  .cred-row { flex-direction: column; align-items: stretch; gap: 4px; }
  .cred-label { width: auto; }
  /* 研报 MAP 模型分布行：纵向堆叠，进度条跨整行 */
  .mc-model-row { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; }
  .mc-model-row .tier-badge { order: 1; }
  .mc-model-row .model-name { order: 2; flex: 1 1 auto; min-width: 0; }
  .mc-model-row .model-cnt { order: 3; }
  .mc-model-row .model-track { order: 4; flex: 1 1 100%; }
}

/* ── 聚合推送 tab ──────────────────────────────────────────────────── */
.push-switch {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: 13px; color: var(--text-2); cursor: pointer; user-select: none;
}
.push-list {
  display: flex; flex-direction: column; gap: 4px; max-height: 340px;
  overflow-y: auto; padding-right: 4px; margin-bottom: 12px;
}
.push-item {
  display: flex; align-items: center; gap: 10px; padding: 7px 10px;
  border: 1px solid var(--border); border-radius: var(--radius-md);
  cursor: pointer; font-size: 13px; transition: border-color .12s, background .12s;
}
.push-item:hover { border-color: var(--accent); }
.push-item.on { background: rgba(37,99,235,.06); border-color: rgba(37,99,235,.35); }
.push-item-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-1); }
/* ── QQ 登录二维码（NapCat 二维码是深色块，白底保证手机可扫） ─────────── */
.qq-qr-box { display: flex; justify-content: center; padding: 14px; border: 1px dashed var(--border); border-radius: 10px; background: var(--bg-surface); }
.qq-qr-box img { width: 240px; height: 240px; }
</style>
