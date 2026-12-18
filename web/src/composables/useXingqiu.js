// 后台「机构荐股(知识星球)扫码授权」逻辑：后端 headless 浏览器打开 wx.zsxq.com 并注入
// 微信官方 wxLogin SDK 生成二维码，前端轮询拿二维码图与扫码状态，授权后 zsxq cookie
// 自动写入后端（与公众号纷传同构）。
//
// 与 useFenchuan 的差异：知识星球走微信 OAuth，二维码非 /qr/start 即时返回，而是在
// /qr/poll?want_qr=1 里异步拿到（后端开页+注入+拉图需数秒）；客户端拿到图后改带
// want_qr=0，避免每 2s 重复传输 ~62KB 的 data URL。
import { ref, onUnmounted } from 'vue'
import axios from 'axios'

const POLL_MAX = 150  // 150×2s=300s，与后端 _QR_WAIT=300 对齐

export function useXingqiu() {
  const status = ref({ cookie_set: false, count: 0, last_fetch: null, enabled: true, group_name: '' })
  const qr = ref('')               // 二维码 data URL（poll 异步拿到）
  const state = ref('')            // '' | 'pending' | 'done' | 'expired'
  const phase = ref('')            // '' | 'scanned'（已扫待手机确认）
  const loadingQr = ref(false)
  const msg = ref('')
  const msgType = ref('')          // 'ok' | 'err'
  let pollTimer = null
  let attempts = 0

  async function loadStatus() {
    try {
      const { data } = await axios.get('/api/xingqiu/status')
      status.value = data
    } catch (e) { /* 静默 */ }
  }

  function stopPoll() {
    if (pollTimer) { clearTimeout(pollTimer); pollTimer = null }
  }

  async function cancelQr() {
    stopPoll()
    state.value = 'expired'
    try { await axios.post('/api/xingqiu/qr/cancel') } catch (e) { /* 静默 */ }
    msg.value = '已取消'
    msgType.value = 'err'
  }

  async function startQr() {
    if (loadingQr.value) return
    stopPoll()
    // 上一轮 worker 还在跑时 /qr/start 会返回 started=False 拿不到新二维码——
    // 「重新获取」必须先 cancel 旧会话再 start。
    if (state.value === 'pending') {
      try { await axios.post('/api/xingqiu/qr/cancel') } catch (e) { /* 静默 */ }
    }
    loadingQr.value = true
    state.value = ''
    phase.value = ''
    msg.value = ''
    qr.value = ''
    attempts = 0
    try {
      const { data } = await axios.post('/api/xingqiu/qr/start')
      if (!data.ok) {
        msg.value = data.error || '启动失败'
        msgType.value = 'err'
        return
      }
      state.value = 'pending'
      msg.value = '正在生成二维码，请稍候…'
      msgType.value = 'ok'
      poll()
    } catch (e) {
      msg.value = e.response?.status === 403
        ? '无权操作：仅管理员可授权。'
        : '启动失败：' + (e.response?.data?.detail || e.message)
      msgType.value = 'err'
    } finally {
      loadingQr.value = false
    }
  }

  function poll() {
    stopPoll()
    if (attempts >= POLL_MAX) {
      state.value = 'expired'
      msg.value = '二维码已超时，请点「重新获取」'
      msgType.value = 'err'
      return
    }
    pollTimer = setTimeout(async () => {
      attempts++
      try {
        // 拿到图后不再要 qr 字段（62KB 载荷只在第一次带）
        const { data } = await axios.get('/api/xingqiu/qr/poll',
                                         { params: { want_qr: qr.value ? 0 : 1 } })
        if (data.qr && !qr.value) qr.value = data.qr   // 拿到二维码就展示
        if (data.phase === 'scanned') phase.value = 'scanned'
        if (data.state === 'done') {
          state.value = 'done'
          phase.value = ''
          msg.value = '✅ 授权成功，已自动触发一轮抓取，稍后刷新列表'
          msgType.value = 'ok'
          await loadStatus()
          return
        }
        if (data.state === 'expired') {
          state.value = 'expired'
          phase.value = ''
          msg.value = data.error || '二维码已失效，请点「重新获取」'
          msgType.value = 'err'
          return
        }
        // pending：按进度切换提示
        msg.value = phase.value === 'scanned'
          ? '扫描成功，请在手机上点「确认登录」'
          : (qr.value ? '请用微信扫码，并在手机上确认登录' : '二维码生成中…')
        msgType.value = 'ok'
        poll()
      } catch (e) {
        poll()  // 网络抖动，继续轮询
      }
    }, 2000)
  }

  onUnmounted(stopPoll)  // 离开页面只停本地轮询，不 cancel 后端会话（用户可能马上回来）

  return { status, qr, state, phase, loadingQr, msg, msgType, loadStatus, startQr, cancelQr }
}
