// Keep live and demo requests scoped to their own view and session.
const scope = document.documentElement.dataset.scope
const token = document.querySelector('meta[name=session]').content
export const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('shelf-' + scope) : null
const updates = new Set(['apply', 'undo', 'temporary-keep', 'settings', 'scene', 'refresh', 'annotate'])

export async function api(action, data = {}) {
  let response
  try {
    response = await fetch(`/api/${scope}/${action}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-SkillShelf': token },
      body: JSON.stringify(data),
      credentials: 'omit',
      cache: 'no-store',
    })
  } catch {
    throw Error('本地服务连接中断。请重新打开启动脚本，再载入页面。')
  }
  const value = await response.json()
  if (!response.ok) throw Error(value.error || '操作未完成，请重新扫描。')
  if (updates.has(action)) channel?.postMessage('changed')
  return value
}
