"""T-604 前端请求与视图状态。Node 只调用本机 JS 模块，网络由内存替身接管。"""
import shutil
import subprocess
from pathlib import Path

import pytest


WEB = Path(__file__).resolve().parents[2] / "apps/platform/web/src"


def check_js(script):
    if not shutil.which("node"):
        pytest.skip("需 Node 验证工作台前端")
    result = subprocess.run(
        ["node", "--input-type=module", "-"],
        input="import assert from 'node:assert/strict'\n" + script,
        cwd=WEB, text=True, encoding="utf-8", capture_output=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_544_empty_inputs_and_explicit_demo_sample():
    check_js("""
        import { orderDraft } from './workbench.js'
        const empty = orderDraft('demo')
        assert.ok(Object.values(empty).every(v => v === ''))
        assert.deepEqual(orderDraft('business', true), empty)
        const sample = orderDraft('demo', true)
        assert.deepEqual(sample, {
            order_id:'O1', sku:'A-01', as_of:'2026-11-10',
            sales:'1000', discount:'50', received:'950', refund:'100', cost:'1400',
            cost_currency:'CNY', platform_fee:'120', fulfillment_fee:'80', ad_fee:'150',
            rate:'7', rate_date:'2026-11-10', rate_source:'DEMO-FX', rate_version:'FX1',
        })
        sample.sales = '99'
        assert.equal(orderDraft('demo', true).sales,'1000')
        assert.deepEqual(orderDraft('demo'),empty)
    """)


def test_545_548_551_out_of_order_switch_and_denied_scope():
    check_js("""
        import { openSession, loadWorkbench } from './workbench.js'
        const state = openSession({ workspace:{kind:'demo'}, username:'a', can_switch:true })
        const responses = []
        const ok = data => ({ok:true,data})
        const calls = []
        const api = {
            identities:async () => { calls.push('identities'); return ok({items:[{username:'a'}]}) },
            workbench:async () => { calls.push('board'); return ok({shop:'US-01'}) },
            accounts:async () => { calls.push('accounts'); return ok({items:[{username:'a'}],total:1}) },
            selectShop:code => new Promise(resolve => responses.push(resolve)),
            selectIdentity:async username => ok({username, workspace:{kind:'demo'}, can_switch:true}),
        }
        await loadWorkbench(state,api)
        assert.equal(calls[0],'identities')
        assert.equal(state.board.shop,'US-01')
        state.manual = true
        state.detail = {order_id:'O1'}
        const old = loadWorkbench(state,api,{shop:'US-02'})
        assert.equal(state.manual,false)
        assert.equal(state.detail,null)
        assert.equal(state.board,null)
        assert.equal(state.accounts,null)
        while (responses.length < 1) await new Promise(resolve => setImmediate(resolve))
        const recent = loadWorkbench(state,api,{shop:'US-03'})
        while (responses.length < 2) await new Promise(resolve => setImmediate(resolve))
        assert.equal(responses.length,2)
        responses[1](ok({shop:'US-03'}))
        await recent
        responses[0](ok({shop:'US-02'}))
        await old
        assert.equal(state.board.shop,'US-03')
        const denied = loadWorkbench(state,api,{shop:'US-04'})
        while (responses.length < 3) await new Promise(resolve => setImmediate(resolve))
        assert.equal(responses.length,3)
        responses[2]({ok:false,status:403,data:{detail:'Traceback private'}})
        await denied
        assert.equal(state.board,null)
        assert.equal(state.accounts,null)
        assert.ok(state.error && !state.error.includes('Traceback'))
        await loadWorkbench(state,api,{username:'demo-operator'})
        assert.equal(state.identity.username,'demo-operator')
        await loadWorkbench(state,api,{username:'a'})
        assert.equal(state.identity.username,'a')
        calls.length = 0
        const business = openSession({workspace:{kind:'business'},can_switch:true})
        await loadWorkbench(business,api)
        assert.ok(!calls.includes('identities'))
        await loadWorkbench(business,api,{username:'demo-operator'})
        assert.equal(business.identity.workspace.kind,'business')
    """)


def test_547_notifications_and_switch_requests():
    check_js("""
        import { api } from './api.js'
        import { localTarget } from './workbench.js'
        const calls = []
        globalThis.document = {cookie:'platform_csrftoken=synthetic'}
        globalThis.fetch = async (path,init) => {
            calls.push([path,init])
            return {ok:true, status:200,text:async ()=>'{}'}
        }
        await api.workbench()
        await api.identities()
        await api.selectShop('US-01')
        await api.selectIdentity('reader')
        await api.readNotification('5')
        assert.deepEqual(calls.map(([url])=>url),[
            '/api/workbench','/api/demo/identities','/api/workbench/scope',
            '/api/demo/identity','/api/workbench/notifications/5/read',
        ])
        assert.deepEqual(JSON.parse(calls[2][1].body),{shop:'US-01'})
        assert.deepEqual(JSON.parse(calls[3][1].body),{username:'reader'})
        for (const [,init] of calls.slice(2)) {
            assert.equal(init.method,'POST')
            assert.equal(init.headers['X-CSRFToken'],'synthetic')
        }
        for (const target of ['#record/R-1','#backup','#operations']) assert.equal(localTarget(target), target)
        for (const target of ['https://example.invalid','#record/../a','javascript:alert(1)',null])
            assert.equal(localTarget(target),null)
    """)


def test_544_546_workbench_sections_and_action():
    page = (WEB / "views/WorkspaceView.vue").read_text(encoding="utf-8")
    for label in ("最近复算", "待补数据", "失败原因", "本地通知", "手工录入", "暂无失败记录"):
        assert label in page


def test_548_builtin_role_has_no_grant_editor():
    page = (WEB / "views/AccountManager.vue").read_text(encoding="utf-8")
    grant_button = next(line for line in page.splitlines() if '@click="edit(row)"' in line)
    assert 'v-if="!row.builtin"' in grant_button
