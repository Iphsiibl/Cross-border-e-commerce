<script setup>
import { computed, defineAsyncComponent, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { access } from '../imports'
import { canSync } from '../sync'
import { canMaintain } from '../maintenance'
import { canOperate, recordTarget } from '../operations'
import { canSwitch, loadWorkbench, localTarget, openSession } from '../workbench'

const props = defineProps({ identity: { type: Object, required: true } })
const emit = defineEmits(['logged-out'])
const AccountManager = defineAsyncComponent(() => import('./AccountManager.vue'))
const OrderEntry = defineAsyncComponent(() => import('./OrderEntry.vue'))
const ImportView = defineAsyncComponent(() => import('./ImportView.vue'))
const QualityView = defineAsyncComponent(() => import('./QualityView.vue'))
const PeriodView = defineAsyncComponent(() => import('./PeriodView.vue'))
const SyncView = defineAsyncComponent(() => import('./SyncView.vue'))
const DutyView = defineAsyncComponent(() => import('./DutyView.vue'))
const DomainLinks = defineAsyncComponent(() => import('./DomainLinks.vue'))
const DomainNotices = defineAsyncComponent(() => import('./DomainNotices.vue'))
const DomainView = defineAsyncComponent(() => import('./DomainView.vue'))
const state = reactive(openSession(props.identity))
const identity = computed(() => state.identity)
const manager = computed(() => identity.value.actions.includes('manage'))
const canEnter = computed(() => manager.value || identity.value.actions.includes('calculate'))
const choices = computed(() => {
  const actor = identity.value.actor
  if (!actor || state.identities.some(item => item.username === actor)) return state.identities
  return [...state.identities, { username: actor, role_label: '原登录身份' }]
})
const selectedShop = computed(() =>
  state.board?.shops.find(shop => shop.code === state.board.shop) || identity.value.shop)
const busy = ref(false)
const sections = [
  ['recent', '最近复算', '暂无已保存的复算记录'],
  ['incomplete', '待补数据', '暂无需要补充的数据'],
]

function load(change) {
  return loadWorkbench(state, api, change)
}

async function refresh() {
  // 重新读取服务端会话，其他标签页的身份变更或撤权也能生效。
  busy.value = true
  state.sequence++
  state.board = state.accounts = state.detail = null
  state.manual = false
  state.identities = []
  state.error = ''
  try {
    const result = await api.session()
    if (!result.ok) return emit('logged-out')
    if (result.data.username !== identity.value.username) state.includeDisabled = false
    state.identity = result.data
    await load()
  } catch {
    state.error = '会话读取失败，请刷新后重试。'
  } finally {
    busy.value = false
  }
}

async function onLogout() {
  busy.value = true
  try {
    const result = await api.logout()
    if (!result.ok) throw new Error()
    ElMessage.success('已退出，旧会话已失效。')
    emit('logged-out')
  } catch {
    ElMessage.error('退出失败，请重试。')
  } finally {
    busy.value = false
  }
}

async function openNotice(item) {
  const token = state.sequence
  const target = localTarget(item.target)
  if (!target) return
  try {
    const result = await api.readNotification(item.id)
    if (token !== state.sequence) return
    if (!result.ok) return refresh()
    item.read = result.data.read
    // 只处理已登记的本地锚点，不允许通知内容触发外部导航。
    const id = target.split('/')[1]
    if (id) return showRecords('detail', id)
    if (target === '#sync' && canSync(identity.value)) return showRecords('sync', 'center')
    if (target === '#backup') {
      if (canMaintain(identity.value)) window.location.assign('/maintenance#backup')
      return
    }
    if (target === '#operations' && canOperate(identity.value)) window.location.assign('/operations#operations')
  } catch {
    if (token === state.sequence) ElMessage.error('通知读取失败，请重新加载。')
  }
}

function showRecords(mode, id = null, quality = false) {
  state.sequence++
  state.detail = null
  state.manual = { mode, id, quality }
}

function changeScope(change) {
  if (window.location.hash) history.replaceState(null, '', window.location.pathname)
  load(change)
}

onMounted(() => load())
</script>

<template>
  <section class="workspace" :aria-busy="state.pending || busy">
    <div class="panel-header workspace-top">
      <h1>工作台</h1>
      <div>
        <el-button v-if="canSync(identity)" :disabled="state.pending || busy"
          @click="showRecords('sync')">同步任务</el-button>
        <el-button v-if="manager" :disabled="state.pending || busy" @click="showRecords('duties')">业务授权</el-button>
        <el-button v-if="canOperate(identity)" tag="a" href="/operations"
          :disabled="state.pending || busy">运维首页</el-button>
        <el-button v-if="canMaintain(identity)" tag="a" href="/maintenance"
          :disabled="state.pending || busy">本地维护</el-button>
        <el-button :disabled="state.pending || busy" @click="refresh">刷新</el-button>
        <el-button :disabled="busy" @click="onLogout">退出</el-button>
      </div>
    </div>
    <header class="session-band">
      <div>
        <span class="meta">当前工作区 · {{ identity.workspace.kind_label }}</span>
        <strong>{{ identity.workspace.display_name }}</strong>
        <small>{{ identity.workspace.code }} · 来源 {{ identity.source }}</small>
      </div>
      <div>
        <span class="meta">当前身份 · {{ identity.role_label }}</span>
        <select v-if="canSwitch(identity) && choices.length" :value="identity.username"
          aria-label="演示身份" :disabled="busy || state.pending"
          @change="changeScope({ username: $event.target.value })">
          <option v-for="choice in choices" :key="choice.username" :value="choice.username">
            {{ choice.username }} · {{ choice.role_label }}
          </option>
        </select>
        <strong v-else>{{ identity.username }}</strong>
        <small>实际操作者 {{ identity.actor || identity.username }}</small>
      </div>
      <div v-if="state.board">
        <span class="meta">店铺 · {{ state.board.shop ? '当前范围' : '未选择范围' }}</span>
        <select v-if="state.board.shops.length" :value="state.board.shop || ''" aria-label="店铺"
          :disabled="busy || state.pending" @change="changeScope({ shop: $event.target.value })">
          <option disabled value="">请选择店铺</option>
          <option v-for="shop in state.board.shops" :key="shop.code" :value="shop.code">
            {{ shop.code }}{{ shop.display_name !== shop.code ? ' · ' + shop.display_name : '' }}
          </option>
        </select>
        <strong v-else>{{ identity.shop.code || '未授权' }}</strong>
        <small v-if="state.board.shop">
          {{ [selectedShop.site, selectedShop.timezone, selectedShop.currency].filter(Boolean).join(' · ') }}
        </small>
        <small v-else>默认店铺标注不代表业务授权</small>
      </div>
    </header>

    <el-alert v-if="state.error" type="error" :title="state.error" :closable="false" show-icon />
    <div v-else-if="!state.board" role="status" class="surface muted">正在读取工作台…</div>
    <DutyView v-else-if="state.manual?.mode === 'duties' && manager" :key="state.sequence" @close="refresh" />
    <DomainView v-else-if="state.manual?.mode === 'domain' && state.board.shop"
      :key="state.sequence" :domain="state.manual.id" :quality="state.manual.quality" :shop="state.board.shop" @close="refresh" />
    <SyncView v-else-if="state.manual?.mode === 'sync' && canSync(identity)"
      :key="state.sequence" :identity="identity" :center="state.manual.id === 'center'" @close="refresh" />
    <PeriodView v-else-if="state.manual?.mode === 'period' && access(identity) && state.board.shop"
      :key="state.sequence" :shop="state.board.shop" :identity="identity" @close="refresh" />
    <QualityView v-else-if="state.manual?.mode === 'quality' && access(identity) && state.board.shop"
      @market-quality="showRecords('domain', 'market', true)"
      :key="state.sequence" :shop="state.board.shop" :identity="identity" :initial-period="state.manual.id" @close="refresh" />
    <ImportView v-else-if="state.manual?.mode === 'imports' && access(identity) && state.board.shop"
      @reviewed="showRecords('quality', $event)"
      :key="state.sequence" :shop="state.board.shop" :identity="identity" @close="refresh" />
    <OrderEntry v-else-if="state.manual" :key="state.sequence" :shop="state.board.shop"
      :kind="identity.workspace.kind" :actions="identity.actions" :initial="state.manual" @close="refresh" />
    <template v-else>
      <DomainNotices v-if="manager" :key="state.sequence" />
      <div class="panel-header">
        <h2>订单利润</h2>
        <div class="work-links">
          <DomainLinks v-if="state.board.shop" :key="state.sequence" :shop="state.board.shop"
            @open="showRecords('domain', $event)" />
          <el-button v-if="access(identity)" :disabled="!state.board.shop" @click="showRecords('period')">账期工作台</el-button>
          <el-button v-if="access(identity)" :disabled="!state.board.shop" type="primary"
            @click="showRecords('imports')">{{ access(identity) === 'write' ? '数据导入' : '导入历史' }}</el-button>
          <el-button v-if="access(identity)" :disabled="!state.board.shop" @click="showRecords('quality')">质量中心</el-button>
          <el-button :disabled="!state.board.shop" @click="showRecords('history')">历史与审计</el-button>
        </div>
      </div>
      <div class="board-grid">
        <section v-for="[key, title, empty] in sections" :key="key" class="surface">
          <div class="panel-header">
            <h2>{{ title }}</h2>
            <el-button v-if="canEnter" :type="key === 'recent' ? 'primary' : 'default'"
              @click="showRecords('entry')">手工录入</el-button>
          </div>
          <p v-if="!state.board[key].length" class="empty">{{ empty }}</p>
          <div v-for="row in state.board[key]" :key="row.id" class="record-line">
            <button class="board-row" @click="showRecords('detail', row.id)">
              <span><strong>{{ row.order_id }}</strong> · {{ row.sku }} · #{{ row.id }}
                <br><small class="muted">{{ row.shop }} · {{ row.time }}</small>
              </span>
              <span>{{ row.status }} · {{ row.contribution_profit == null ? '利润不可用' : row.contribution_profit + ' USD' }}</span>
            </button>
            <a v-if="canOperate(identity) && recordTarget(row.id)" :href="recordTarget(row.id)">查看链路</a>
          </div>
        </section>
        <section class="surface">
          <div class="panel-header">
            <h2>失败原因</h2>
            <a v-if="canOperate(identity)" href="/operations#failures">查看失败链路</a>
          </div>
          <p v-if="!state.board.failures.length" class="empty">暂无失败记录</p>
          <div v-for="item in state.board.failures" :key="item.id" class="board-row">
            <span>{{ item.reason }}</span><time class="muted">{{ item.time }}</time>
          </div>
        </section>
        <section class="surface">
          <h2>本地通知</h2>
          <p v-if="!state.board.notifications.length" class="empty">暂无本地通知</p>
          <button v-for="item in state.board.notifications" :key="item.id" class="board-row"
            :disabled="!localTarget(item.target)" @click="openNotice(item)">
            <span><strong v-if="!item.read" class="unread">未读</strong>{{ item.title }}</span>
            <time class="muted">{{ item.time }}</time>
          </button>
        </section>
      </div>
      <section v-if="state.accounts" class="surface">
        <div class="panel-header">
          <h2>本工作区的店铺与账号</h2>
          <el-checkbox v-model="state.includeDisabled" @change="refresh">显示已停用账号</el-checkbox>
        </div>
        <p class="muted">已授权店铺 {{ state.board.shops.length }} · 启用账号 {{ state.accounts.total }}</p>
        <el-table v-if="state.board.shops.length" :data="state.board.shops" size="small">
          <el-table-column prop="code" label="店铺编号" />
          <el-table-column prop="display_name" label="显示名" />
        </el-table>
        <AccountManager v-if="manager" :identity="identity" :accounts="state.accounts.items" @refresh="refresh" />
        <el-table v-else :data="state.accounts.items" size="small">
          <el-table-column prop="username" label="账号标识" />
          <el-table-column prop="role_label" label="角色" />
          <el-table-column prop="shop" label="绑定店铺" />
        </el-table>
      </section>
    </template>
  </section>
</template>

<style scoped>
.work-links { display: flex; flex-wrap: wrap; gap: 8px; }
.work-links .el-button { margin: 0; }
.record-line { display: flex; align-items: center; gap: 12px; border-top: 1px solid var(--rule); }
.record-line .board-row { border: 0; min-width: 0; }
.board-grid a { flex: none; color: var(--el-color-primary); font-size: 14px; text-underline-offset: 4px; }
</style>
