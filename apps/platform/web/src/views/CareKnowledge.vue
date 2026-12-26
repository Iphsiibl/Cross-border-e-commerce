<script setup>
import { ref } from 'vue'
import MarketInput from './MarketInput.vue'
import { draftArticle, readArticle } from '../care'

defineProps({book:Object,busy:Boolean})
const emit = defineEmits(['act'])
const form = ref(draftArticle())
const reasons = ref({})
const names = {draft:'草稿',published:'已发布',withdrawn:'已撤回',superseded:'已替代'}
function copy(item) {
  const data=draftArticle()
  for (const key of Object.keys(data)) if (key!=='kind') data[key]=item[key]
  form.value=data
}
function change(item) {
  const action=item.status==='draft' ? 'publish' : 'withdraw'
  emit('act',action,{article_id:item.id,reason:reasons.value[item.id]})
}
</script>

<template>
  <section class="surface">
    <h2>知识版本与审核</h2>
    <p class="muted">仅已发布且生效的知识可召回。撤回或替代不改变历史引用。相同标题、章节、站点和品类的资料形成新版本。</p>
    <section v-for="a in [...(book.state.articles || [])].reverse()" :key="a.id" class="c-rule">
      <div class="panel-header">
        <strong>#{{ a.id }} · {{ a.title }} / {{ a.section }} · v{{ a.version }}</strong>
        <span>{{ names[a.status] || a.status }} · {{ a.kind==='candidate' ? '脱敏工单候选' : '文档' }}</span>
      </div>
      <p class="muted">{{ a.site }} · {{ a.category }} · {{ a.valid_from }} 至 {{ a.valid_to }} · {{ a.source }}</p>
      <p>{{ a.snippet }}</p>
      <details><summary>查看正文与版本记录</summary>
        <pre>{{ a.body }}</pre>
        <p v-for="(e,i) in a.events" :key="i">{{ e.time }} · {{ e.actor }} · {{ e.action }} · {{ e.reason }}</p>
        <button v-if="a.kind==='document'" :disabled="busy" @click="copy(a)">载入此版到新草稿</button>
      </details>
      <form v-if="['draft','published'].includes(a.status)" class="c-line" @submit.prevent="change(a)">
        <label>{{ a.status==='draft' ? '发布依据' : '撤回原因' }}<input v-model.trim="reasons[a.id]" required></label>
        <button :disabled="busy || !reasons[a.id]" :class="{primary:a.status==='draft'}">{{ a.status==='draft' ? '核对并发布' : '撤回版本' }}</button>
      </form>
    </section>
    <p v-if="!book.state.articles?.length" class="empty">暂无知识，请录入合成政策并核对发布。</p>
  </section>
  <section class="surface">
    <h2>新建知识草稿 · US</h2>
    <form @submit.prevent="emit('act','article',form)">
      <MarketInput :book="book" :busy="busy" :samples="{article:'载入退货政策样例'}" :parse="readArticle"
                   :template-data="draftArticle()" @load="form=$event">
        <div class="c-grid">
          <label>标题<input v-model.trim="form.title" required></label>
          <label>来源依据<input v-model.trim="form.source" required></label>
          <label>原文章节<input v-model.trim="form.section" required></label>
          <label>品类<input v-model.trim="form.category" required></label>
          <label>生效日<input v-model="form.valid_from" type="date" required></label>
          <label>到期日<input v-model="form.valid_to" type="date" :min="form.valid_from" required></label>
        </div>
        <label>文档正文<textarea rows="5" v-model="form.body" required placeholder="第一行填写 # 章节名称，换行后输入经核对的合成正文"></textarea></label>
        <p><button class="primary">保存知识草稿</button></p>
      </MarketInput>
    </form>
  </section>
</template>
