<script setup>
import { ref, onBeforeUnmount } from 'vue'
import { readLocal, sampleFor } from '../market'

const props = defineProps({ book:Object, busy:Boolean, samples:Object, parse:Function, templateData:Object })
const emit = defineEmits(['load'])
const status = ref('')
const error = ref('')
const loading = ref(false)
const reader = readLocal()
onBeforeUnmount(reader.clear)
function choose(name) {
  reader.clear()
  loading.value = false
  error.value = ''
  status.value = ''
  if (!name) return
  const data = sampleFor(props.book,name)
  if (data) {
    emit('load', data, name)
    status.value = '已载入合成样例，请核对后提交。'
  }
}
async function read(event) {
  const file = event.target.files[0]
  if (!file) return
  event.target.value = ''
  loading.value = true
  error.value = status.value = ''
  try {
    const text = await reader.load(file)
    if (text === null) return
    loading.value = false
    emit('load', props.parse(text), '')
    status.value = '已读取 ' + file.name + '，请核对后提交。'
  } catch (e) {
    loading.value = false
    error.value = e instanceof SyntaxError ? '文件格式有误，请选择有效 JSON。' : e.message
  }
}
</script>

<template>
  <fieldset :disabled="busy">
    <div class="m-line">
      <label v-if="parse">读取本地 JSON<input type="file" accept=".json,application/json" @change="read"></label>
      <template v-if="book.demo">
        <template v-for="(title,name) in samples" :key="name">
          <button type="button" v-if="book.sample?.[name]" @click="choose(name)">{{ title }}</button>
        </template>
      </template>
    </div>
    <details v-if="templateData"><summary>查看文件结构 · 小数按文本填写</summary>
      <pre>{{ JSON.stringify(templateData,null,2) }}</pre>
    </details>
    <p v-if="error" role="alert" class="m-note">{{ error }}
      <button type="button" @click="choose('')">保留原输入</button>
    </p>
    <p v-else-if="loading || status" role="status" class="muted">{{ loading ? '读取中…' : status }}</p>
    <fieldset :disabled="loading || !!error"><slot /></fieldset>
  </fieldset>
</template>
