import { ref } from 'vue'

// 全局弹窗状态（模块级单例：所有视图共享同一个 DialogHost，替代浏览器原生 confirm/alert）。
// dialog 形如 { kind:'confirm'|'alert', title, message, confirmText, cancelText, danger, resolve }
const dialog = ref(null)

/**
 * 自定义确认弹窗（居中遮罩），替代浏览器原生 confirm()。
 * @param {string|object} opts 传字符串=消息；或 { title, message, confirmText, cancelText, danger }
 * @returns {Promise<boolean>} true=确认，false=取消（点遮罩/×/取消按钮/ESC）
 */
function confirm(opts) {
  const o = typeof opts === 'string' ? { message: opts } : (opts || {})
  return new Promise(resolve => {
    dialog.value = {
      kind: 'confirm', title: '请确认', message: '', confirmText: '确定',
      cancelText: '取消', danger: false, ...o, resolve,
    }
  })
}

/**
 * 自定义提示弹窗（单按钮），替代浏览器原生 alert()。
 * @param {string|object} opts 传字符串=消息；或 { title, message, confirmText, danger }
 * @returns {Promise<true>} 用户点「知道了」后 resolve(true)
 */
function alert(opts) {
  const o = typeof opts === 'string' ? { message: opts } : (opts || {})
  return new Promise(resolve => {
    dialog.value = {
      kind: 'alert', title: '提示', message: '', confirmText: '知道了',
      danger: false, ...o, resolve,
    }
  })
}

function _accept() { const d = dialog.value; dialog.value = null; d && d.resolve(true) }
function _dismiss() { const d = dialog.value; dialog.value = null; d && d.resolve(d && d.kind === 'alert' ? true : false) }

export function useDialog() {
  return { dialog, confirm, alert, _accept, _dismiss }
}
