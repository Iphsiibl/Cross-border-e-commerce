<script setup>
import { ref } from 'vue'
import MarketInput from './MarketInput.vue'
import { fields, datasets, methods, newPermit, newCollect, readPermit, readCollect, productRows } from '../marketResearch'

defineProps({ book:Object, busy:Boolean, sites:Array })
defineEmits(['act'])
const permit = ref(newPermit())
const form = ref(newCollect())
const status = { accepted:'已接收', isolated:'已隔离', denied:'已停止', limited:'限流停止' }
const replay = { collect:'接口回放',page:'静态页回放',file:'转载文件',manual:'人工冲突价',denied:'拒绝访问',rate:'限流回放',empty:'空页回放' }
function editPermission(item) {
  permit.value=Object.fromEntries(Object.keys(newPermit()).map(key=>[key,item[key]]))
}
function updateRows(response, i, field, value) {
  const rows=productRows(response.body)
  if (field) rows[i][field]=value
  else if (i===-1) rows.push({ product:'',variant:'',spec:'',price:'',currency:'' })
  else rows.splice(i,1)
  response.body=JSON.stringify(rows)
}
</script>

<template>
  <section class="surface">
    <h2>来源许可 · US</h2>
    <p class="muted">用途限定选品调研，仅留存标准字段。站点采用最新登记的许可，须已启用、未过期且完成条款及 robots.txt 核对。静态页须单独获准。</p>
    <form @submit.prevent="$emit('act','permit',permit)">
      <MarketInput :book="book" :busy="busy" :parse="readPermit" :template-data="permit" :samples="{permit:'载入许可样例'}" @load="permit=$event">
        <div class="m-grid">
          <label>站点域名<input v-model.trim="permit.site" placeholder="example.com" required></label>
          <label>许可依据<input v-model.trim="permit.evidence" required></label>
          <label>有效至<input v-model="permit.expires" type="date" required></label>
          <label>请求间隔（秒）<input v-model.number="permit.interval" type="number" min="1" max="86400" required></label>
          <label>超时（秒）<input v-model.number="permit.timeout" type="number" min="1" max="300" required></label>
          <label>重试上限<input v-model.number="permit.retries" type="number" min="0" max="5" required></label>
        </div>
        <div class="m-line"><b>许可方式</b><label v-for="(name,k) in methods" :key="k">
          <input type="checkbox" v-model="permit.methods" :value="k">{{ name }}</label>
        </div>
        <div class="m-line"><b>许可字段</b><label v-for="(name,k) in {...fields,...datasets}" :key="k">
          <input type="checkbox" v-model="permit.fields" :value="k">{{ name }}</label>
        </div>
        <div class="m-line">
          <label><input type="checkbox" v-model="permit.terms">已核对站点条款</label>
          <label><input type="checkbox" v-model="permit.robots">已核对 robots.txt</label>
          <label><input type="checkbox" v-model="permit.enabled">启用许可</label>
          <button class="primary" :disabled="!permit.fields.length || !permit.methods.length">登记许可版本</button>
        </div>
      </MarketInput>
    </form>
    <details v-if="book.state.permits?.length" open>
      <summary>许可历史 · 重新登记可停用来源</summary>
      <div class="m-scroll"><table>
        <thead><tr><th>版本 / 站点</th><th>核对结果</th><th>到期日</th><th>方式与字段</th><th>依据</th><th>调整</th></tr></thead>
        <tbody><tr v-for="p in [...book.state.permits].reverse()" :key="p.id">
          <td>#{{ p.id }} {{ p.site }}</td><td>{{ p.enabled ? '开关已开' : '停用' }} · {{ p.terms && p.robots ? '条款已核' : '未核完' }}</td>
          <td>{{ p.expires }}</td><td>{{ p.methods.map(k=>methods[k]).join('、') }}<br>{{ p.fields.map(k=>fields[k]||datasets[k]).join('、') }}</td>
          <td>{{ p.evidence }} · {{ p.actor }} · {{ p.time }}</td>
          <td><button :disabled="busy" @click="editPermission(p)">载入此版</button></td>
        </tr></tbody>
      </table></div>
    </details>
  </section>
  <section class="surface">
    <h2>价格证据与离线回放</h2>
    <p class="muted">先登记完整的商品、变体、规格、价格和币种许可。来源链接须为同域 HTTPS 地址，不含查询参数。页面不发起站外请求。</p>
    <form @submit.prevent="$emit('act','collect',form)">
      <MarketInput :book="book" :busy="busy" :parse="readCollect" :template-data="form" :samples="replay" @load="form=$event">
        <div class="m-grid">
          <label>许可站点<select v-model="form.site" required><option value="" disabled>请选择</option>
            <option v-for="p in sites" :key="p.id">{{ p.site }}</option></select></label>
          <label>方式<select v-model="form.method"><option v-for="(name,k) in methods" :key="k" :value="k">{{ name }}</option></select></label>
          <label>调研关键词<input v-model.trim="form.keyword" required></label>
          <label>观察日<input type="date" v-model="form.observed" required></label>
          <label>原始出处<input v-model.trim="form.origin" placeholder="转载时沿用原出处" required></label>
          <label>来源链接<input type="url" v-model.trim="form.url" required></label>
          <label>可信度评级<input v-model.trim="form.rating" placeholder="高、中、低"></label>
          <label>评级依据<input v-model.trim="form.reason" placeholder="缺少依据标记待核"></label>
        </div>
        <section v-for="(response,i) in form.responses" :key="i" class="m-rule">
          <div class="panel-header"><b>第 {{ i+1 }} 次响应 · {{ response.status }}</b>
            <button type="button" @click="form.responses.splice(i,1)">移除响应</button>
          </div>
          <template v-if="response.status===200 && form.method!=='page' && productRows(response.body)">
            <div v-for="(row,index) in productRows(response.body)" :key="index" class="m-grid">
              <label v-for="(title,k) in fields" :key="k">{{ title }}
                <input :value="row[k]" @input="updateRows(response,index,k,$event.target.value)">
              </label>
              <button type="button" @click="updateRows(response,index)">移除商品</button>
            </div>
            <button type="button" @click="updateRows(response,-1)">添加商品</button>
          </template>
          <label v-else-if="response.status===200">响应原文（静态 HTML 或 JSON）<textarea rows="4" v-model="response.body"></textarea></label>
          <p v-else>状态 {{ response.status }} · {{ response.location || (response.retry_after ? '等待 '+response.retry_after+' 秒' : '按许可规则停止') }}</p>
        </section>
        <div class="m-line">
          <button type="button" @click="form.responses.push(newCollect().responses[0])">添加响应</button>
          <button class="primary" :disabled="!form.responses.length || !form.site">离线核验并留存</button>
        </div>
      </MarketInput>
    </form>
  </section>
  <section class="surface" v-if="book.state.batches?.length">
    <h2>采集批次与隔离记录</h2>
    <div class="m-scroll"><table>
      <thead><tr><th>批次 / 许可</th><th>站点 / 方式</th><th>观察日</th><th>状态</th><th>尝试 / 等待秒数</th><th>入库行或原因</th><th>上次有效日</th></tr></thead>
      <tbody><tr v-for="b in [...book.state.batches].reverse()" :key="b.id">
        <td>#{{ b.id }} / #{{ b.permit_id }}</td><td>{{ b.site }} · {{ methods[b.method] }}</td>
        <td>{{ b.observed }}</td><td>{{ status[b.status] }}</td><td>{{ b.attempts }} / {{ b.waits?.join('、') || '—' }}</td>
        <td>{{ b.reason || b.refs.join('、') }}</td><td>{{ b.last_observed || '—' }}</td>
      </tr></tbody>
    </table></div>
    <details v-if="book.state.alerts?.length"><summary>告警记录 · {{ book.state.alerts.length }}</summary>
      <p v-for="(a,i) in book.state.alerts" :key="i">{{ a.site }} · {{ a.message }} · {{ a.time }}</p>
    </details>
  </section>
</template>
