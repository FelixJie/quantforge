// 后台「聚合推送(公众号→飞书群)」逻辑:状态/配置/测试发送。
// 把「公众号」下的新增内容(Henry 纷传圈子 / 飞书来源群:震哥62/A姆爷/🍊不糊涂/
// 六野会…)自动转发到指定飞书目标群,消息标注来源,机器人身份发送。
import { ref } from 'vue'
import axios from 'axios'

export function usePush() {
  const status = ref({
    enabled: true, target_chat: '', target_name: '', send_app: null,
    target_chat_summary: '', target_name_summary: '',
    fenchuan_max_id: 0, count_henry: 0, count_feishu: 0,
    source_chats: [], pending_feishu: 0, log: [],
  })
  const saving = ref(false)
  const testing = ref(false)
  const msg = ref('')
  const msgType = ref('')         // 'ok' | 'err'

  function flash(text, type = 'ok') {
    msg.value = text
    msgType.value = type
    setTimeout(() => { if (msg.value === text) msg.value = '' }, 4000)
  }

  async function loadStatus() {
    try {
      const { data } = await axios.get('/api/push/status')
      status.value = data
    } catch { /* 静默 */ }
  }

  async function saveConfig(patch = {}) {
    saving.value = true
    try {
      const { data } = await axios.put('/api/push/config', { ...patch })
      status.value = { ...status.value, ...data }
      flash('已保存,即时生效')
      return true
    } catch (e) {
      flash('保存失败:' + (e.response?.data?.detail || e.message), 'err')
      return false
    } finally {
      saving.value = false
    }
  }

  // 给目标飞书群发一条测试消息,验证 机器人→群 链路
  // (230002=机器人不在群;230006=机器人能力未开,后端会带提示文案)
  // summary=true 时测「总结群」通道(push:target_chat_summary,未配置回落主目标群)
  async function sendTest(summary = false) {
    testing.value = true
    try {
      const { data } = await axios.post('/api/push/test' + (summary ? '?summary=true' : ''))
      flash(`测试消息已发送(${data.send_app || ''}),去群里看一眼`)
      return true
    } catch (e) {
      flash('发送失败:' + (e.response?.data?.detail || e.message), 'err')
      return false
    } finally {
      testing.value = false
    }
  }

  return { status, saving, testing, msg, msgType, loadStatus, saveConfig, sendTest, flash }
}
