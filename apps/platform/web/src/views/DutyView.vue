<script setup>
import { computed, ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'

defineEmits(['close'])
const options = ref(null)
const selected = ref('')
const roles = ref([])
const warehouses = ref(false)
const reason = ref('')
const busy = ref(false)
const error = ref('')
const member = computed(() => options.value?.members[selected.value])
const needsStock = computed(() => roles.value.some(r => options.value.supply.includes(r)))
const available = computed(() => Object.fromEntries(Object.entries(options.value.options)
  .filter(([role]) => !options.value.care.includes(role) || member.value.care.includes(role))))
function select() {
  roles.value = [...(member.value?.roles || [])]
  warehouses.value = false
  reason.value = ''
}
async function load(save = false) {
  busy.value = true
  error.value = ''
  try {
    const target = member.value
    const result = save ? await api.assign({
      shop: target.shop, username: target.username, revision: target.revision, roles: roles.value,
      warehouses: needsStock.value ? options.value.warehouses : [], reason: reason.value.trim(),
    }) : await api.duties()
    if (!result.ok) {
      options.value = null
      error.value = result.data.detail || '无法读取或更改授权。'
    } else {
      options.value = result.data
      if (save) ElMessage.success('已更新业务授权')
    }
  } catch { options.value = null; error.value = '连接中断，请返回并重新读取。' }
  finally { busy.value = false; selected.value = ''; select() }
}
onMounted(() => load())
</script>

<template>
  <section class="surface">
    <div class="panel-header">
      <h2>业务授权</h2>
      <el-button @click="$emit('close')">返回工作台</el-button>
    </div>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <template v-if="options">
      <p>先在工作台创建账号并绑定店铺。修改账号授权后，须重新确认业务岗位。清空岗位即可撤销。</p>
      <select v-model="selected" aria-label="目标账号与店铺" :disabled="busy" @change="select">
        <option value="">请选择其他账号及店铺</option>
        <option v-for="(row,i) in options.members" :key="i" :value="String(i)">
          {{ row.username }} · {{ row.shop }} · {{ row.stale ? '已过期' : '版本 ' + row.revision }}
        </option>
      </select>
      <fieldset v-if="member" :disabled="busy">
        <legend>岗位范围</legend>
        <label v-for="(title, role) in available" :key="role">
          <input v-model="roles" type="checkbox" :value="role">{{ title }}
        </label>
        <p v-if="member.care.length" class="muted">仅演示店铺可使用合成客服。抽查与规则管理须另授客服管理员岗位，仅对平台管理员可选。</p>
        <p v-if="needsStock">
          <label><input v-model="warehouses" type="checkbox">确认授权仓组 {{ options.warehouses.join(' / ') }}</label>
          <small>演练只支持 DEMO 的 US-01。业务区同时校验 ERP 与本机仓库授权。</small>
        </p>
        <p><el-input v-model="reason" placeholder="变更依据" maxlength="300" /></p>
        <el-button type="primary" :disabled="!reason.trim() || (needsStock && !warehouses)" @click="load(true)">保存岗位</el-button>
      </fieldset>
    </template>
  </section>
</template>

<style scoped>
select { max-width: 100%; padding: 8px; }
fieldset { margin: 20px 0; padding: 18px; border: 1px solid var(--rule); }
label { display: inline-flex; gap: 6px; align-items: center; margin: 6px 18px 6px 0; }
</style>
