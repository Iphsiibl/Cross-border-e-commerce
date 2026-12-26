<script setup>
import { ref } from 'vue'
import MarketInput from './MarketInput.vue'
import {
  blankProject, datasets, datasetRow, sections, numeric, scenarios, readProject, projectPayload,
} from '../marketResearch'

const props = defineProps({ book:Object, busy:Boolean, sites:Array })
const emit = defineEmits(['act'])
const form = ref(blankProject())
function load(data) { form.value = { ...blankProject(), ...data } }
function add(group) {
  if (group === 'expenses') form.value.dataset.expenses = datasetRow(group)
  else (form.value.dataset[group] ||= []).push(datasetRow(group))
}
function remove(group,i) {
  if (group==='expenses') delete form.value.dataset.expenses
  else {
    form.value.dataset[group].splice(i,1)
    if (!form.value.dataset[group].length) delete form.value.dataset[group]
  }
}
function submit() {
  if (!props.busy) emit('act','run',projectPayload(props.book,form.value))
}
</script>

<template>
  <section class="surface">
    <h2>新建选品调研 · US</h2>
    <p class="muted">仅使用获准的静态资料。竞品为同站同词的 Amazon 商品，售价和利润按假设测算，不会发起采购。</p>
    <form @submit.prevent="submit">
      <MarketInput :book="book" :busy="busy" :parse="readProject" :template-data="form"
                   :samples="{run:'五件商品样例',full:'完整评分样例',down:'趋势下滑样例',custom:'可编辑数据样例'}" @load="load">
        <div class="panel-header">
          <h3>{{ scenarios[form.scenario] }} · {{ form.scenario==='custom' ? '手工或文件录入' : '合成演练' }}</h3>
          <button type="button" @click="load(blankProject())">清空并手录</button>
        </div>
        <div class="m-grid">
          <label>调研关键词<input v-model.trim="form.keyword" required :readonly="form.scenario!=='custom'"></label>
          <label>观察日<input v-model="form.as_of" type="date" required></label>
          <label>关注重点<input v-model.trim="form.focus" placeholder="例如利润与供货风险"></label>
          <label>商品编号<input v-model.trim="form.product" required></label>
          <label>变体<input v-model.trim="form.variant" required></label>
          <label>规格<input v-model.trim="form.spec" required></label>
        </div>
        <template v-if="form.scenario==='custom'">
          <div class="m-grid">
            <label>授权文件站点<select v-model="form.site" required><option value="" disabled>先登记许可</option>
              <option v-for="p in sites.filter(p=>p.methods.includes('file'))" :key="p.id">{{ p.site }}</option>
            </select></label>
            <label>可信度评级<input v-model.trim="form.rating" placeholder="高、中、低"></label>
            <label>评级依据<input v-model.trim="form.reason" placeholder="缺少依据需复核"></label>
          </div>
          <p class="muted">只填写获得许可的资料。需求至少 5 个有效月销估计，竞争至少 20 件具名商品，趋势取最近 24 个完整自然月。资料不足保留缺项。</p>
          <details v-for="(name,k) in datasets" :key="k" class="m-rule">
            <summary>{{ name }} · {{ k==='expenses' ? (form.dataset[k] ? '已添加' : '待填写') : (form.dataset[k]?.length || 0)+' 条' }}</summary>
            <div v-if="k==='keywords'">
              <div v-for="(_,i) in form.dataset[k]" :key="i" class="m-line">
                <label>关键词 {{ i+1 }}<input v-model.trim="form.dataset[k][i]"></label>
                <button type="button" @click="remove(k,i)">移除</button>
              </div>
            </div>
            <template v-else-if="form.dataset[k]">
              <div v-for="(row,i) in (k==='expenses' ? [form.dataset[k]] : form.dataset[k])" :key="i" class="m-grid">
                <label v-for="(title,field) in sections[k]" :key="field">{{ title }}
                  <input v-if="numeric(k,field)" :value="row[field]" type="number" min="0"
                         @input="row[field]=$event.target.value==='' ? null : $event.target.valueAsNumber">
                  <select v-else-if="field==='sentiment'" v-model="row[field]">
                    <option value="positive">正面</option><option value="neutral">中性</option><option value="negative">负面</option>
                  </select>
                  <input v-else v-model.trim="row[field]" :placeholder="field==='period' ? 'month' : ''"
                         :type="field==='month' ? 'month' : field.startsWith('effective_') ? 'date' : 'text'">
                </label>
                <button type="button" @click="remove(k,i)">移除{{ name }}</button>
              </div>
            </template>
            <button type="button" v-if="k!=='expenses' || !form.dataset[k]" @click="add(k)">添加{{ name }}</button>
          </details>
        </template>
        <p><button class="primary" :disabled="form.scenario==='custom' && (!form.site || !Object.keys(form.dataset).length)">生成九阶段报告</button></p>
      </MarketInput>
    </form>
  </section>
</template>
