import { shallowRef } from 'vue'
import { useAuthStore } from '../stores/auth'
import { request } from './shared'

// Share unread state across modules. Never reuse a request across user sessions.
export const latestBoard = shallowRef(null)
let pending
export function fetchBoard() {
  const token = useAuthStore().token
  if (pending?.token === token) return pending.promise
  const promise = request('board').then(data => {
    if (useAuthStore().token === token) latestBoard.value = data
    return data
  }).finally(() => {
    if (pending?.promise === promise) pending = null
  })
  pending = { token, promise }
  return promise
}
