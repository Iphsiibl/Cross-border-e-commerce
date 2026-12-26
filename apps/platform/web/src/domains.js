export async function transact(view, api, domain, action, data, key = crypto.randomUUID()) {
  if (!view.book || view.busy) return
  if (domain === 'care') delete view.book.private
  const { shop, revision } = view.book
  view.busy = true
  view.error = ''
  try {
    const result = await api.act(domain, { shop, revision, key, action, data })
    if (result.ok) {
      view.book = result.data
      return true
    }
    if (result.status !== 400) view.book = null
    view.error = result.data.detail || '未能确认操作，请刷新核对。'
  } catch {
    view.book = null
    view.error = '连接中断，请刷新并核对操作记录。'
  } finally {
    view.busy = false
  }
}
