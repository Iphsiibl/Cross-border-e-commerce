<script setup>
import { defineAsyncComponent, onMounted, ref } from 'vue'
import { api } from './api'
import { canMaintain } from './maintenance'
import { canOperate } from './operations'
import ProductBrand from './views/ProductBrand.vue'
import FreightScene from './views/FreightScene.vue'
import UiIcon from './views/UiIcon.vue'
import SetupView from './views/SetupView.vue'
import LoginView from './views/LoginView.vue'
import WorkspaceView from './views/WorkspaceView.vue'

const MaintenanceView = defineAsyncComponent(() => import('./views/MaintenanceView.vue'))
const OperationsView = defineAsyncComponent(() => import('./views/OperationsView.vue'))
const restored = ref(false)
// 页面只按服务端返回的身份渲染，不从浏览器语言或地区推断任何配置。
const view = ref('loading')
const identity = ref(null)

async function bootstrap() {
  view.value = 'loading'
  try {
    await loadSession()
  } catch {
    view.value = 'failed'
  }
}

async function loadSession() {
  const status = await api.setupStatus()
  if (!status.ok) throw new Error()
  if (status.data.setup_required) {
    view.value = 'setup'
    return
  }
  const session = await api.session()
  if (session.ok) {
    identity.value = session.data
    const path = window.location.pathname
    if (['/maintenance', '/maintenance/'].includes(path) && canMaintain(session.data)) view.value = 'maintenance'
    else if (['/operations', '/operations/'].includes(path) && canOperate(session.data)) view.value = 'operations'
    else view.value = 'workspace'
    return
  }
  if (session.status !== 401 && session.status !== 403) throw new Error()
  view.value = 'login'
}

function onCreated() {
  // 创建成功：随后用同一账号标识与同一口令登录。
  identity.value = null
  view.value = 'login'
}

function onLoggedIn(payload) {
  restored.value = false
  identity.value = payload
  view.value = 'workspace'
}

function onLoggedOut() {
  identity.value = null
  view.value = 'login'
}

function onRestored() {
  window.history.replaceState(null, '', '/')
  restored.value = true
  onLoggedOut()
}

onMounted(bootstrap)
</script>

<template>
  <main v-if="view === 'workspace'">
    <WorkspaceView :identity="identity" @logged-out="onLoggedOut" />
  </main>
  <main v-else-if="view === 'operations' || view === 'maintenance'" class="page workspace-page">
    <div class="product"><ProductBrand /></div>
    <MaintenanceView v-if="view === 'maintenance'" :identity="identity" @restored="onRestored" />
    <OperationsView v-else :identity="identity" />
  </main>
  <main v-else class="access-page">
    <section class="access-banner">
      <h1><ProductBrand /></h1>
      <FreightScene />
      <div class="access-note">
        <UiIcon name="quality" />
        <div><strong>本机独立部署</strong>
          <p>本机服务仅监听回环地址。站点、时区与币种取本机显式配置，不随浏览器语言或地区变化。</p>
        </div>
      </div>
    </section>
    <div class="access-body">
      <div class="access-inner">
        <el-alert v-if="restored" type="success" :closable="false" title="本机实例已恢复。请重新登录并核验角色与店铺权限。" />
        <p v-if="view === 'loading'" role="status" class="muted">正在读取本机状态……</p>
        <div v-else-if="view === 'failed'" role="alert">
          <p>暂时无法连接本机平台，请确认服务已启动。</p>
          <el-button type="primary" @click="bootstrap">重新连接</el-button>
        </div>
        <SetupView v-else-if="view === 'setup'" @created="onCreated" />
        <LoginView v-else @logged-in="onLoggedIn" />
      </div>
    </div>
  </main>
</template>

<style scoped>
.access-page { min-height:100vh; display:grid; grid-template-columns:48% minmax(0,1fr); background:white; }
.access-banner {
  position:sticky; top:0; height:100vh; box-sizing:border-box; display:flex; flex-direction:column;
  align-items:center; justify-content:space-between; color:white;
  background:radial-gradient(ellipse at 65% 39%, #458ffa 0, transparent 67%),linear-gradient(148deg,#143abc,#195ee7 65%,#0c41b9);
}
.access-banner::before {
  content:""; position:absolute; inset:0; pointer-events:none;
  background:radial-gradient(#fff3 .8px,transparent 1px) 0 0 / 24px 24px;
  mask-image:linear-gradient(transparent,#000 35%,#000 65%,transparent);
}
h1 { align-self:start; margin:clamp(24px,5vh,60px) 8%; }
h1 .brand { font-size:clamp(19px,1.6vw,26px); }
.freight { width:100%; min-height:0; max-width:820px; position:relative; }
.access-note { display:flex; gap:12px; margin:5vh 8%; align-self:start; }
.access-note svg { flex:none; margin-top:1px; }
.access-note p { font-size:13px; line-height:1.75; color:#e0edff; margin:6px 0 0; max-width:435px; }
.access-body { padding:48px 8%; display:grid; place-items:center; grid-template-columns:minmax(0,1fr); }
.access-inner { width:min(100%,430px); }
.access-inner > .el-alert { margin-bottom:18px; }
@media(max-width:850px) {
  .access-page { display:block; }
  .access-banner { position:relative; height:auto; overflow:hidden; }
  .access-note { margin:0 24px 20px; gap:7px; }
  .access-note strong { display:none; }
  .access-note p { margin:0; font-size:12px; max-width:330px; }
  .access-note svg { width:16px; }
  .freight { position:absolute; right:2vw; height:100%; width:auto; }
  h1 { margin:21px 24px 12px; }
  .access-body { padding:32px 22px; }
}
@media(max-width:610px) { .freight { display:none; } }
</style>
