"""管理员运维摘要中的本机模型配置状态。仅用合成响应，不连接外部服务。"""
from test_operations_summary_web import SETUP
from test_workbench_web import WEB, check_js


def test_status_whitelist_preserves_replay_contract_and_clears_stale_values():
    check_js(SETUP + """
        const replay = {enabled:false,limit:0,calls:0,used:0,denied:0,timeouts:0}
        await load()
        assert.deepEqual(state.summary.model,replay)
        for (const deepseek of ['configured','verified','unavailable']) {
            Object.assign(summary.model,{deepseek,endpoint:'secret',provider:'secret',key:'secret'})
            await load()
            assert.deepEqual(state.summary.model,{...replay,deepseek})
            assert.ok(!JSON.stringify(state).includes('secret'))
        }
        for (const invalid of [null,true,'constructor','__proto__','verified ','secret',
                              ['verified'],{status:'verified',key:'secret'}]) {
            summary.model.deepseek=invalid
            await load()
            assert.deepEqual(state.summary.model,replay)
            assert.ok(!JSON.stringify(state).includes('secret'))
        }
        delete summary.model.deepseek
        Object.setPrototypeOf(summary.model,{deepseek:'verified'})
        await load()
        assert.deepEqual(state.summary.model,replay)
    """)


def test_old_verification_cannot_override_newer_state_or_revocation():
    check_js(SETUP + """
        const pending=[]
        api.operationsSummary=()=>new Promise(resolve=>pending.push(resolve))
        const old=load()
        const latest=load()
        const response=deepseek=>ok({...summary,model:{...summary.model,deepseek}})
        pending[1](response('unavailable'))
        await latest
        pending[0](response('verified'))
        await old
        assert.equal(state.summary.model.deepseek,'unavailable')
        const request=load()
        await refreshOperations(state,api,{actions:[]})
        pending[2](response('verified'))
        await request
        assert.equal(state.summary,null)
    """)


def test_status_is_display_only_and_separate_from_replay_budget():
    check_js("""
        import { modelStatuses } from './operations.js'
        assert.deepEqual(modelStatuses,{
            configured:'已配置，待验证',
            verified:'本机曾通过合成验证',
            unavailable:'配置或验证不可用',
        })
    """)
    page = (WEB / 'views/OperationsSummary.vue').read_text(encoding='utf8')
    for text in ('模型 API', 'DeepSeek · deepseek-flash', 'modelStatuses[summary.model.deepseek]',
                 '未配置', '不会自动调用', '不会发送业务数据', '回放预算', '实际调用'):
        assert text in page
    assert not any(text in page for text in ('@click', 'button', 'fetch(', 'v-html'))
