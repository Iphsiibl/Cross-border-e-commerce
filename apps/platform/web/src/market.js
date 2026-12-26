export function can(book, role) {
  return Array.isArray(book.roles) && book.roles.includes(role)
}

export function sampleFor(book, name) {
  if (book.demo !== true || !Object.hasOwn(book.sample || {}, name)) return null
  return JSON.parse(JSON.stringify(book.sample[name]))
}

// 本地文件只能提供表单数据，不能指定动作、操作者或授权范围。
export function decode(shape, text) {
  function validate(template, value, path) {
    const invalid = () => { throw new Error('请检查字段与类型 · ' + path) }
    if (typeof template === 'function') {
      if (!template(value)) invalid()
    } else if (Array.isArray(template)) {
      if (!Array.isArray(value)) invalid()
      value.forEach((item,i) => validate(template[0],item,path+'['+i+']'))
    } else if (template && typeof template === 'object') {
      if (!value || typeof value !== 'object' || Array.isArray(value) ||
          Object.keys(value).length !== Object.keys(template).length) invalid()
      for (const [key, sub] of Object.entries(template)) {
        if (!Object.hasOwn(value,key)) invalid()
        validate(sub,value[key],path+'.'+key)
      }
    } else if (typeof template === 'number') {
      if (!Number.isSafeInteger(value)) invalid()
    } else if (typeof template !== typeof value) invalid()
  }
  const data = JSON.parse(text)
  validate(shape,data,'JSON')
  return data
}

export function readLocal() {
  let revision = 0
  return {
    clear() { revision++ },
    async load(file) {
      const version = ++revision
      try {
        const text = await file.text()
        return version === revision ? text : null
      } catch {
        if (version === revision) throw new Error('无法读取文件，请重新选择')
        return null
      }
    },
  }
}
