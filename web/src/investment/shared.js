import axios from 'axios'

export const fields = {trend:'均线趋势',volume:'量价配合',relative:'指数相对强度',location:'买区距离',strength:'短线动量'}
export const fmt = (v, decimals=2) => v == null ? '—' : Number(v).toFixed(decimals)
export const pct = v => v == null ? '—' : (v > 0 ? '+' : '') + fmt(v) + '%'
export const tone = v => v > 0 ? 'gain' : v < 0 ? 'loss' : ''
export const stamp = (t, full=true) => t ? new Date(t*1000).toLocaleString('sv-SE',{
  timeZone:'Asia/Shanghai',year:full?'numeric':undefined,month:full?'2-digit':undefined,
  day:full?'2-digit':undefined,hour:'2-digit',minute:'2-digit',second:!full?'2-digit':undefined,
}) : '—'
export async function request(path, data, method) {
  const res = await axios({url:'/api/investment/'+path, method:method || (data?'post':'get'), data, timeout:18000})
  if (typeof res.data !== 'object') throw new Error('请确认本机后端已更新')
  return res.data
}
export function message(error) {
  const d=error.response?.data?.detail
  if (Array.isArray(d)) return d.map(v=>v.loc.slice(1).join('.')+' '+v.msg).join(' · ')
  return d || error.message || '请求失败，请稍后重试'
}
