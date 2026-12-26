"""ACC-599 补充统计与原运维接口独立，撤权和迟到结果一起清理。"""
from test_workbench_web import WEB, check_js


SETUP = """
    import { operationsState, refreshOperations, clearOperations } from './operations.js'
    const state=operationsState(),identity={actions:['operations']}
    const board={metrics:{cpu:'2%',memory:'1 GB',disk:'90 GB',database:'正常'},alerts:['已降级'],
        degraded:true,traces:[],logs:[]}
    const summary={
        interfaces:{total:2,failed:1,timeouts:1,success_rate:'50.00%',average_ms:43210.5,extra:'secret'},
        tasks:{total:0,failed:0,timeouts:0,average_ms:null},
        model:{enabled:false,limit:0,calls:0,used:0,denied:0,timeouts:0,secret:'secret'},alerts:['复算超时'],
    }
    const calls=[]
    const ok=data=>({ok:true,status:200,data})
    const api={operations:async id=>{calls.push(id);return ok(board)},
        operationsSummary:async()=>{calls.push('summary');return ok(summary)}}
    const load=()=>refreshOperations(state,api,identity)
"""


def test_599_admin_only_no_params_and_summary_projection():
    check_js(SETUP + """
        import { api as real } from './api.js'
        globalThis.fetch=async(path,init)=>{
            assert.equal(path,'/api/operations/summary')
            assert.equal(init.method,'GET')
            assert.equal(init.credentials,'same-origin')
            return new Response(JSON.stringify(summary))
        }
        await real.operationsSummary()
        await load()
        assert.ok(state.data.degraded)
        assert.equal(state.summary.model.enabled,false)
        assert.equal(state.summary.interfaces.success_rate,'50.00%')
        assert.equal(state.summary.tasks.average_ms,null)
        assert.deepEqual(state.summary.alerts,['复算超时'])
        assert.ok(!JSON.stringify(state).includes('secret'))
        for (const actions of [['read'],['calculate'],'not-operations',null]) {
            await refreshOperations(state,api,{actions})
            assert.ok(!state.data && !state.summary)
        }
        assert.equal(calls.length,2)
    """)
    page = (WEB / 'views/OperationsView.vue').read_text(encoding='utf-8')
    assert 'refreshOperations' in page and 'OperationsSummary' in page and 'clearOperations' in page


def test_599_secondary_failure_does_not_hide_existing_degraded_and_no_fake_counts():
    check_js(SETUP + """
        for (const response of [{ok:false,status:503,data:{detail:'secret'}},
            ok({...summary,tasks:{}}),ok({...summary,model:{...summary.model,enabled:'false'}}),
            ok({...summary,interfaces:{...summary.interfaces,timeouts:-1}})]) {
            api.operationsSummary=async()=>response
            await load()
            assert.ok(!state.summary && state.summaryError && state.data.degraded && !state.error)
            assert.ok(!JSON.stringify(state).includes('secret'))
        }
        api.operationsSummary=async()=>ok({...summary,interfaces:{...summary.tasks,success_rate:null}})
        await load()
        assert.equal(state.summary.interfaces.success_rate,null)
        assert.equal(state.summaryError,'')
    """)


def test_599_revocation_and_racing_queries_clear_both_panels():
    check_js(SETUP + """
        const denied={ok:false,status:403,data:{detail:'secret'}}
        for (const primary of [true,false]) {
            api.operations=async()=>primary?denied:ok(board)
            api.operationsSummary=async()=>primary?ok(summary):denied
            await load()
            assert.ok(state.error && !state.summary && !state.data && !state.pending)
            assert.ok(!JSON.stringify(state).includes('secret'))
        }
        const pending=[]
        api.operations=async()=>ok(board)
        api.operationsSummary=()=>new Promise(resolve=>pending.push(resolve))
        const old=load()
        const latest=load()
        pending[1](ok(summary))
        await latest
        pending[0](denied)
        await old
        assert.ok(state.data && state.summary && !state.error)
        const leaving=load()
        clearOperations(state)
        pending[2](ok(summary))
        await leaving
        assert.ok(!state.data && !state.summary && !state.pending)
    """)
