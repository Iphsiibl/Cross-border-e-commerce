<script setup>
import { computed, defineAsyncComponent, nextTick, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { access } from '../imports'
import { canSync } from '../sync'
import { canMaintain } from '../maintenance'
import { canOperate, recordTarget } from '../operations'
import ProductBrand from './ProductBrand.vue'
import UiIcon from './UiIcon.vue'
import { activeSection, canSwitch, loadWorkbench, localTarget, openSession } from '../workbench'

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
const canEnter = computed(() => state.board && !state.manual &&
  (manager.value || identity.value.actions.includes('calculate')))
const choices = computed(() => {
  const actor = identity.value.actor
  if (!actor || state.identities.some(item => item.username === actor)) return state.identities
  return [...state.identities, { username: actor, role_label: '原登录身份' }]
})
const selectedShop = computed(() =>
  state.board?.shops.find(shop => shop.code === state.board.shop) || identity.value.shop)
const busy = ref(false)
const menuOpen = ref(false)
const menuButton = ref(null)
const active = computed(() => activeSection(state.manual))
const current = name => active.value === name ? 'page' : undefined

function closeMenu() {
  menuOpen.value = false
  menuButton.value?.focus()
}

function toTop() {
  menuOpen.value = false
  nextTick(() => window.scrollTo(0, 0))
}

function home() {
  toTop()
  if (state.manual || state.error) refresh()
}
const sections = [
  ['recent', '最近复算', '暂无已保存的复算记录'],
  ['incomplete', '待补数据', '暂无需要补充的数据'],
]

function load(change) {
  return loadWorkbench(state, api, change)
}

async function refresh() {
  menuOpen.value = false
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
  if (state.manual?.mode === mode && state.manual.id === id && state.manual.quality === quality) {
    toTop()
    return
  }
  state.sequence++
  state.detail = null
  state.manual = { mode, id, quality }
  toTop()
}

function changeScope(change) {
  if (window.location.hash) history.replaceState(null, '', window.location.pathname)
  load(change)
}

onMounted(() => load())
</script>

<template>
  <div class="shell" @keydown.esc="menuOpen && closeMenu()">
    <aside class="rail" :aria-busy="state.pending || busy">
      <div class="rail-head">
        <ProductBrand />
        <button ref="menuButton" class="menu-trigger" aria-controls="workspace-menu"
          :aria-expanded="menuOpen" @click="menuOpen = !menuOpen">
          <UiIcon name="menu" />菜单
        </button>
      </div>
      <nav id="workspace-menu" aria-label="工作台导航" :class="{ expanded: menuOpen }">
        <button :aria-current="current('home')" :disabled="state.pending || busy"
          @click="home">
          <UiIcon name="home" />工作台
        </button>
        <template v-if="state.board">
          <span class="nav-label">订单与财务</span>
          <button v-if="access(identity)" :disabled="!state.board.shop" :aria-current="current('period')"
            @click="showRecords('period')"><UiIcon name="period" />账期工作台</button>
          <button v-if="access(identity)" :disabled="!state.board.shop" :aria-current="current('imports')"
            @click="showRecords('imports')"><UiIcon name="imports" />{{ access(identity) === 'write' ? '数据导入' : '导入历史' }}</button>
          <button v-if="access(identity)" :disabled="!state.board.shop" :aria-current="current('quality')"
            @click="showRecords('quality')"><UiIcon name="quality" />质量中心</button>
          <button :disabled="!state.board.shop" :aria-current="current('history')"
            @click="showRecords('history')"><UiIcon name="history" />历史与审计</button>
          <button v-if="canSync(identity)" :aria-current="current('sync')" @click="showRecords('sync')">
            <UiIcon name="sync" />同步任务
          </button>
          <DomainLinks v-if="state.board.shop" :key="state.board.shop" :shop="state.board.shop" :active="active"
            @open="showRecords('domain', $event)" />
          <span v-if="manager || canOperate(identity) || canMaintain(identity)" class="nav-label">平台管理</span>
          <button v-if="manager" :aria-current="current('duties')" @click="showRecords('duties')">
            <UiIcon name="duties" />业务授权
          </button>
        </template>
        <a v-if="canOperate(identity)" href="/operations"><UiIcon name="operations" />运维首页</a>
        <a v-if="canMaintain(identity)" href="/maintenance"><UiIcon name="maintenance" />本地维护</a>
        <div class="rail-end">
          <button :disabled="busy" @click="onLogout"><UiIcon name="exit" />退出</button>
          <span>V1.6</span>
        </div>
      </nav>
    </aside>
    <section class="workspace dashboard" :aria-busy="state.pending || busy">
      <div class="panel-header dashboard-head">
        <h1>工作台</h1>
        <div>
          <el-button :disabled="state.pending || busy" @click="refresh"><UiIcon name="sync" />刷新</el-button>
          <el-button v-if="canEnter" type="primary"
            @click="showRecords('entry')"><UiIcon name="plus" />手工录入</el-button>
        </div>
      </div>
      <header class="session-band surface">
        <div>
          <span class="meta"><UiIcon name="supply" />当前工作区 · {{ identity.workspace.kind_label }}</span>
          <strong>{{ identity.workspace.display_name }}</strong>
          <small>{{ identity.workspace.code }} · 来源 {{ identity.source }}</small>
        </div>
        <div>
          <span class="meta"><UiIcon name="account" />当前身份 · {{ identity.role_label }}</span>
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
          <span class="meta"><UiIcon name="shop" />店铺 · {{ state.board.shop ? '当前范围' : '未选择范围' }}</span>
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
        <div class="board-grid">
          <section v-for="[key, title, empty] in sections" :key="key" class="surface">
            <div class="panel-header">
              <h2><UiIcon :name="key" />{{ title }}<small>{{ state.board[key].length }}</small></h2>
            </div>
            <p v-if="!state.board[key].length" class="empty"><UiIcon :name="key" />{{ empty }}</p>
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
              <h2><UiIcon name="failures" />失败原因<small>{{ state.board.failures.length }}</small></h2>
              <a v-if="canOperate(identity)" href="/operations#failures">查看失败链路</a>
            </div>
            <p v-if="!state.board.failures.length" class="empty"><UiIcon name="failures" />暂无失败记录</p>
            <div v-for="item in state.board.failures" :key="item.id" class="board-row">
              <span>{{ item.reason }}</span><time class="muted">{{ item.time }}</time>
            </div>
          </section>
          <section class="surface">
            <h2><UiIcon name="notifications" />本地通知<small>{{ state.board.notifications.length }}</small></h2>
            <p v-if="!state.board.notifications.length" class="empty"><UiIcon name="notifications" />暂无本地通知</p>
            <button v-for="item in state.board.notifications" :key="item.id" class="board-row"
              :disabled="!localTarget(item.target)" @click="openNotice(item)">
              <span><strong v-if="!item.read" class="unread">未读</strong>{{ item.title }}</span>
              <time class="muted">{{ item.time }}</time>
            </button>
          </section>
        </div>
        <section v-if="state.accounts" id="accounts" class="surface">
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
  </div>
</template>

<style scoped>
.shell { display:grid; grid-template-columns:226px minmax(0,1fr); min-height:100vh; }
.rail {
  background:linear-gradient(165deg,#152c53,#0f1d38 82%); color:#fff; padding:0 15px;
  position:sticky; top:0; height:100vh; height:100dvh; display:flex; flex-direction:column; overflow:auto;
}
.rail-head { padding:27px 3px 25px; display:flex; align-items:center; justify-content:space-between; }
.brand { font-size:16px; gap:9px; }
.rail nav { display:flex; flex-direction:column; gap:4px; flex:1; }
.rail :deep(button:not(.el-button)),.rail a {
  display:flex; align-items:center; gap:13px; font-size:14px; font-weight:500; flex:none;
  color:#d5e0f2; border:0; border-radius:9px; text-decoration:none; line-height:1.45;
  background:transparent; padding:11px 16px; cursor:pointer; text-align:left;
}
.rail :deep(button:disabled) { opacity:.6; cursor:not-allowed; }
.rail :deep(button:not(:disabled):hover),.rail a:hover { color:white; background:#ffffff14; }
.rail :deep(button[aria-current="page"]:not(.el-button)) { background:#2b63e8; color:white; font-weight:600; }
.rail :deep(.nav-label) { color:#9bafcd; font-size:12px; padding:21px 16px 6px; letter-spacing:.06em; }
.rail :deep(.muted) { color:#fcddb4; }
.rail .menu-trigger:not(.el-button) { display:none; }
.rail-end { border-top:1px solid #ffffff20; margin-top:auto; display:flex; padding-block:14px; align-items:center; justify-content:space-between; }
.rail-end span { font-size:12px; color:#a4b4cd; margin-right:14px; }
.dashboard { width:min(100%,1380px); margin-inline:auto; padding:30px clamp(20px,2.6vw,44px) 60px; box-sizing:border-box; align-content:start; }
.dashboard-head .ui-icon { width:17px; margin-right:7px; }
.session-band { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); }
.session-band > div { display:flex; flex-direction:column; min-width:0; gap:6px; }
.session-band > div + div { padding-left:clamp(14px,2vw,32px); border-left:1px solid var(--rule); }
.session-band > div:not(:last-child) { padding-right:clamp(14px,2vw,32px); }
.session-band .meta,.session-band small { color:var(--muted); font-size:13px; }
.session-band .meta { display:flex; align-items:center; gap:7px; }
.session-band .ui-icon { color:var(--el-color-primary); width:17px; }
.session-band strong,.session-band select { font-size:16px; line-height:34px; font-weight:600; color:var(--ink); }
.session-band select { font-size:15px; min-height:34px; background:#f7f9fe; border:1px solid var(--rule); border-radius:7px; padding:0 6px; cursor:pointer; max-width:100%; }
.board-grid h2 { display:flex; align-items:center; gap:10px; font-size:16px; }
.board-grid h2 .ui-icon { color:var(--tone); }
.board-grid h2 small { color:var(--muted); font-weight:500; font-size:12px; background:#f1f4f9; min-width:22px; border-radius:6px; text-align:center; }
.board-grid section { --tone:#265ee8; }
.board-grid section:nth-child(2) { --tone:#b76a09; }
.board-grid section:nth-child(3) { --tone:#d64e59; }
.board-grid section:nth-child(4) { --tone:#087f8e; }
.empty { display:flex; flex-direction:column; align-items:center; gap:10px; margin:20px 0 9px; font-size:13px; color:var(--muted); }
.empty .ui-icon { width:28px; height:28px; padding:10px; border-radius:16px; background:color-mix(in srgb,var(--tone) 6%,white); color:color-mix(in srgb,var(--tone) 63%,white); stroke-width:1.4; }
@media(max-width:960px) {
  .shell { display:block; }
  .rail { height:auto; position:relative; padding:0 16px; }
  .rail-head { padding:10px 0; }
  .rail .menu-trigger:not(.el-button) { display:flex; padding:9px; gap:6px; color:white; }
  .rail :deep(nav:not(.expanded) > :not(.urgent-queue)) { display:none; }
  .rail :deep(.urgent-queue) { grid-column:1/-1; margin-bottom:10px; }
  .rail nav.expanded { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); padding-bottom:10px; }
  .rail :deep(.nav-label),.rail-end { grid-column:1/-1; padding-block:10px 2px; }
  .rail-end { margin-top:8px; }
  .rail :deep(button:not(.el-button)),.rail a { padding-inline:11px; gap:8px; }
}
@media(max-width:760px) {
  .dashboard { padding:20px 14px 40px; }
  .dashboard-head .el-button { padding-inline:10px; }
  .session-band { grid-template-columns:minmax(0,1fr); gap:12px; }
  .session-band > div { display:grid; grid-template-columns:minmax(106px,38%) minmax(0,1fr); gap:4px; align-items:center; }
  .session-band > div + div { padding:10px 0 0; border:0; border-top:1px solid var(--rule); }
  .session-band > div:not(:last-child) { padding-right:0; }
  .session-band small { grid-column:1/-1; font-size:12px; }
  .session-band .meta { font-size:12px; }
  .session-band .meta svg { display:none; }
  .session-band select { min-height:38px; font-size:14px; }
  .empty { flex-direction:row; margin:15px 0 0; }
  .empty .ui-icon { display:none; }
}
.record-line { display: flex; align-items: center; gap: 12px; border-top: 1px solid var(--rule); }
.record-line .board-row { border: 0; min-width: 0; }
.board-grid a { flex: none; color: var(--el-color-primary); font-size: 14px; text-underline-offset: 4px; }
</style>
