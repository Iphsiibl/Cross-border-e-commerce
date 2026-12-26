<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'

const props = defineProps({ identity: Object, accounts: Array })
const emit = defineEmits(['refresh'])
const roles = { admin: '管理员', finance: '财务', viewer: '查看者' }
const actions = { create: '创建账号', change: '修改授权', revoke: '撤销授权', disable: '停用账号' }
const open = ref(false)
const busy = ref(false)
const error = ref('')
const options = ref({ shops: [], warehouses: [] })
const form = reactive({})
const events = ref([])
const auditUser = ref('')
const editing = computed(() => form.revision !== undefined)
const pairs = computed(() => (form.shop_codes || []).flatMap(shop =>
  options.value.warehouses.map(warehouse => ({ shop, warehouse }))))

async function edit(row) {
  busy.value = true
  try {
    const result = await api.grantOptions()
    if (!result.ok) return ElMessage.error(result.data.detail)
    options.value = result.data
    Object.assign(form, {
      username: row?.username || '', password: '', revision: row?.revision,
      roles: [...(row?.roles || [])], shop_codes: [...(row?.shop_codes || [])],
      warehouses: (row?.warehouses || []).map(pair => JSON.stringify(pair)),
    })
    error.value = ''
    open.value = true
  } catch {
    ElMessage.error('读取授权选项失败，请重试。')
  } finally {
    busy.value = false
  }
}

async function submit() {
  busy.value = true
  error.value = ''
  try {
    const data = {
      roles: form.roles, shop_codes: form.shop_codes,
      warehouses: pairs.value.filter(pair => form.warehouses.includes(JSON.stringify(pair))),
    }
    const result = editing.value
      ? await api.updateGrants(form.username, { ...data, revision: form.revision })
      : await api.createAccount({ ...data, workspace_code: props.identity.workspace.code,
          username: form.username, password: form.password })
    if (!result.ok) {
      error.value = result.data.detail || '未能保存授权。'
      if (result.status === 409) emit('refresh')
      return
    }
    open.value = false
    ElMessage.success('已保存账号授权。')
    if (form.username === props.identity.username) window.location.reload()
    else emit('refresh')
  } catch {
    error.value = '尚未确认保存结果，请刷新后核对。'
  } finally {
    form.password = ''
    busy.value = false
  }
}

async function disable(row) {
  try {
    await ElMessageBox.confirm('停用后，该账号的现有会话将立即失效。', '停用 ' + row.username,
      { confirmButtonText: '停用账号', cancelButtonText: '取消', type: 'warning' })
  } catch { return }
  busy.value = true
  try {
    const result = await api.disableAccount(row.username, row.revision)
    if (!result.ok) ElMessage.error(result.data.detail)
    emit('refresh')
  } catch {
    ElMessage.error('请刷新后核对账号状态。')
  } finally {
    busy.value = false
  }
}

async function showHistory(row) {
  events.value = []
  try {
    const result = await api.audit(row.username)
    if (!result.ok) return ElMessage.error(result.data.detail)
    events.value = result.data.items
    auditUser.value = row.username
  } catch {
    ElMessage.error('读取审计记录失败。')
  }
}
</script>

<template>
  <div class="panel-header">
    <h3>账号与授权</h3>
    <el-button type="primary" :disabled="busy" @click="edit()">创建账号</el-button>
  </div>
  <el-table :data="accounts" row-key="username">
    <el-table-column label="账号" min-width="120">
      <template #default="{ row }">
        {{ row.username }} <el-tag v-if="!row.enabled" type="info">已停用</el-tag>
        <div class="grant-note">{{ row.role_label }}</div>
      </template>
    </el-table-column>
    <el-table-column label="授权店铺" min-width="105">
      <template #default="{ row }">{{ row.shop_codes.join('、') || '未授权' }}</template>
    </el-table-column>
    <el-table-column label="操作" width="164">
      <template #default="{ row }">
        <el-button v-if="!row.builtin" link type="primary" :disabled="busy || !row.enabled" @click="edit(row)">授权</el-button>
        <span v-else>内置身份</span>
        <el-button link type="primary" @click="showHistory(row)">审计</el-button>
        <el-button link type="danger" :disabled="busy || !row.enabled || row.username === identity.username"
          @click="disable(row)">停用</el-button>
      </template>
    </el-table-column>
  </el-table>
  <el-dialog v-model="open" :title="editing ? '修改授权' : '创建账号'" width="min(94vw, 500px)"
    :close-on-click-modal="false" @closed="form.password = ''">
    <el-form label-position="top" @submit.prevent="submit">
      <el-form-item label="账号标识" required>
        <el-input v-model.trim="form.username" :disabled="editing" maxlength="150" autocomplete="off" />
      </el-form-item>
      <el-form-item v-if="!editing" label="初始口令" required>
        <el-input v-model="form.password" type="password" autocomplete="new-password" show-password />
      </el-form-item>
      <el-form-item label="平台角色" required>
        <el-checkbox-group v-model="form.roles">
          <el-checkbox v-for="(label, role) in roles" :key="role" :value="role"
            :disabled="editing && form.username === identity.username && role === 'admin'">{{ label }}</el-checkbox>
        </el-checkbox-group>
      </el-form-item>
      <el-form-item :label="'店铺 · ' + identity.workspace.display_name" :required="!editing">
        <el-checkbox-group v-model="form.shop_codes">
          <el-checkbox v-for="shop in options.shops" :key="shop" :value="shop">{{ shop }}</el-checkbox>
        </el-checkbox-group>
      </el-form-item>
      <el-form-item label="仓库明细">
        <el-checkbox-group v-if="pairs.length" v-model="form.warehouses">
          <el-checkbox v-for="pair in pairs" :key="JSON.stringify(pair)" :value="JSON.stringify(pair)">
            {{ pair.shop }} / {{ pair.warehouse }}
          </el-checkbox>
        </el-checkbox-group>
        <span v-else class="grant-note">{{ options.warehouses.length ? '请先选择店铺' : '本工作区暂无仓库' }}</span>
      </el-form-item>
      <p class="grant-note">仓库明细还需 ERP 授权同一店仓。取消勾选并保存即可撤销授权。</p>
      <el-alert v-if="error" type="error" :title="error" :closable="false" />
      <div class="actions">
        <el-button @click="open = false">取消</el-button>
        <el-button type="primary" native-type="submit" :loading="busy"
          :disabled="!form.username || !form.roles?.length || (!editing && (!form.password || !form.shop_codes?.length))">
          保存
        </el-button>
      </div>
    </el-form>
  </el-dialog>
  <el-dialog :model-value="!!auditUser" :title="'授权审计 · ' + auditUser"
    width="min(94vw, 620px)" @close="auditUser = ''">
    <el-table :data="events" max-height="400" empty-text="暂无授权变动">
      <el-table-column label="时间" width="168">
        <template #default="{ row }">{{ new Date(row.time).toLocaleString('zh-CN') }}</template>
      </el-table-column>
      <el-table-column label="操作者" prop="actor" />
      <el-table-column label="操作">
        <template #default="{ row }">{{ actions[row.action] }}</template>
      </el-table-column>
      <el-table-column label="结果" min-width="128">
        <template #default="{ row }">{{ row.success ? '已提交' : '拒绝 · ' + row.reason }}</template>
      </el-table-column>
    </el-table>
  </el-dialog>
</template>

<style scoped>
.grant-note { font-size: 13px; color: #596475; line-height: 1.6; }
.actions { display: flex; justify-content: flex-end; margin-top: 20px; }
</style>
