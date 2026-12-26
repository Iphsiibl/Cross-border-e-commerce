export const businessFields = {
  code: ['工作区编号', 32],
  display_name: ['工作区名称', 64],
  shop_code: ['店铺编号', 32],
  site: ['站点', 16],
  timezone: ['账期时区', 64, 'IANA 时区，如 Asia/Shanghai'],
  currency: ['币种', 3, '三位大写字母，如 CNY'],
  source_label: ['来源标注', 64, '填写实际数据来源'],
}

export function setupPayload({ username, password, workspaceKind, manual, values }) {
  const payload = { username, password, workspace_kind: workspaceKind }
  if (workspaceKind === 'business' && manual) {
    payload.workspace_values = {}
    for (const [key, [label]] of Object.entries(businessFields)) {
      const value = values[key]?.trim()
      if (!value) throw new Error('请填写' + label + '。')
      payload.workspace_values[key] = value
    }
  }
  return payload
}
