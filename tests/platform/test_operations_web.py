"""T-607 使用隔离的 Node 进程和脱敏回放验证同源运维页面。"""
from test_workbench_web import WEB, check_js


def test_572_574_workspace_and_notice_route_only_to_operations():
    check_js("""
        import { canOperate, recordTarget, initialFilters } from './operations.js'
        assert.ok(canOperate({actions:['operations'],shop:{}}))
        for (const actions of [undefined,null,{},'not-operations',['read','calculate','save']]) {
            assert.equal(canOperate({role:'admin',actions}),false)
        }
        assert.equal(recordTarget(123),'/operations#record-123')
        assert.equal(recordTarget('../123?x=2'),null)
        assert.equal(initialFilters('#record-123').record,'123')
        assert.equal(initialFilters('#failures').failure,'failed')
        assert.equal(initialFilters('#operations').failure,'all')
    """)
    workspace = (WEB / "views/WorkspaceView.vue").read_text(encoding="utf-8")
    assert "canOperate(identity)" in workspace and "/operations#operations" in workspace
    assert "recordTarget(row.id)" in workspace
    app = (WEB / "App.vue").read_text(encoding="utf-8")
    assert "'/operations/'" in app and "canOperate(session.data)" in app


def test_572_574_578_only_same_origin_read_requests():
    check_js("""
        import { api } from './api.js'
        const paths = []
        globalThis.fetch = async (url,init) => {
            assert.equal(init.method,'GET')
            assert.equal(init.credentials,'same-origin')
            assert.equal(init.body,null)
            paths.push(url)
            return {ok:true,status:200,text:async()=>'{}'}
        }
        await api.operations()
        await api.operations('e'.repeat(32))
        assert.deepEqual(paths,['/api/operations','/api/operations?trace_id='+'e'.repeat(32)])
    """)


SETUP = """
    import { operationsState, fetchOperations, filterTraces, jaegerTarget, linkedLogs } from './operations.js'
    const a = 'a'.repeat(32), b = 'b'.repeat(32)
    const state = operationsState()
    const metrics = {cpu:'4%', memory:'2 GB', disk:'17 GB', database:'已连接'}
    const time = '2026-11-10T00:00:00Z'
    const failed = {trace_id:a,time,operation:'save',record_id:'61',exported:true,steps:
        ['authorize','validate','calculate','present','persist','audit'].map((name,i)=>({
            name,duration_ms:i+0.5,failed:name==='calculate',private_field:'secret'
        })),slowest:'audit',failed_at:'calculate',private_field:'secret'}
    const success = {trace_id:b,time,operation:'preview',record_id:'',exported:false,steps:[],
        slowest:'',failed_at:''}
    const payload = {
        metrics,alerts:[],degraded:false,traces:[failed,success],
        logs:[{trace_id:a,time,code:'missing_rate',private_field:'secret'},{trace_id:b,time,code:'ok'}],
        private_field:'secret'
    }
    const ok = (data=payload)=>({ok:true,status:200,data})
    const api = {operations:async()=>ok()}
"""


def test_573_574_577_real_step_order_slowest_failure_log_and_jaeger_link():
    check_js(SETUP + """
        await fetchOperations(state,api)
        assert.deepEqual(state.data.metrics,metrics)
        const rows = filterTraces(state.data,{record:'61',failure:'missing_rate'})
        assert.equal(rows.length,1)
        const row = rows[0]
        assert.equal(row.trace_id,a)
        assert.deepEqual(row.steps.map(s=>s.name),failed.steps.map(s=>s.name))
        assert.deepEqual(row.steps.map(s=>s.duration_ms),[.5,1.5,2.5,3.5,4.5,5.5])
        assert.equal(row.steps[2].failed,true)
        assert.equal(row.slowest,'audit')
        assert.equal(row.failed_at,'calculate')
        assert.deepEqual(linkedLogs(state.data,a),[{trace_id:a,time,code:'missing_rate'}])
        assert.equal(filterTraces(state.data,{record:'6',failure:'all'}).length,0)
        assert.equal(jaegerTarget(row),'/operations/jaeger/trace/'+a)
        assert.equal(jaegerTarget(success),null)
        assert.equal(jaegerTarget({...row,exported:'true'}),null)
        for (const trace_id of ['../foo',a+'?secret',a.toUpperCase(),[a]]) {
            assert.equal(jaegerTarget({...row,trace_id}),null)
        }
        assert.ok(!JSON.stringify(state).includes('secret'))
        api.operations=async()=>ok({...payload,traces:[{...failed,time:{field:'secret'},
            operation:['save']}],logs:[{trace_id:a,code:['ok'],time:{field:'secret'}}]})
        await fetchOperations(state,api)
        assert.ok(!JSON.stringify(state).includes('secret'))
        assert.ok(!state.data?.traces[0].operation && !state.data?.logs[0].code)
    """)


def test_575_576_degraded_local_logs_remain_available_and_no_false_positive():
    check_js(SETUP + """
        api.operations=async()=>ok({...payload,degraded:true,alerts:['追踪关闭','等待人工处理']})
        await fetchOperations(state,api)
        assert.equal(state.data.degraded,true)
        assert.equal(state.data.alerts.length,2)
        assert.equal(filterTraces(state.data,{failure:'failed'}).length,1)
        assert.equal(linkedLogs(state.data,b)[0].code,'ok')
        assert.deepEqual(state.data.traces[1].steps,[])
        api.operations=async()=>ok({...payload,logs:null})
        await fetchOperations(state,api)
        assert.ok(state.error && !state.data)
    """)


def test_572_577_denial_invalid_query_and_error_never_keep_old_data_or_diagnostics():
    check_js(SETUP + """
        let calls=0
        const deny = {operations:async()=>{calls++;return {status:403,ok:false,data:{detail:'secret'}}}}
        await fetchOperations(state,api)
        await fetchOperations(state,deny,a+'&shop=other')
        assert.equal(calls,0)
        assert.ok(!state.data && state.error)
        for (const operations of [deny.operations,async()=>{throw new Error('secret')},
                async()=>({status:503,ok:false,data:{detail:'secret'}})]) {
            await fetchOperations(state,api)
            await fetchOperations(state,{operations},a)
            assert.ok(!state.data && state.error && !state.pending)
            assert.ok(!JSON.stringify(state).includes('secret'))
        }
    """)


def test_579_overlapping_requests_are_isolated_in_and_between_windows():
    check_js(SETUP + """
        const other = operationsState(), requests=[]
        api.operations=id=>new Promise(resolve=>requests.push({id,resolve}))
        const old=fetchOperations(state,api,a)
        const second=fetchOperations(other,api,a)
        const current=fetchOperations(state,api,b)
        assert.ok(!state.data && state.pending)
        assert.deepEqual(requests.map(r=>r.id),[a,a,b])
        requests[2].resolve(ok())
        await current
        requests[0].resolve({ok:false,status:403})
        requests[1].resolve(ok())
        await Promise.all([old,second])
        assert.equal(state.error,'')
        assert.deepEqual(state.data.traces.map(t=>t.trace_id),[b])
        assert.deepEqual(other.data.traces.map(t=>t.trace_id),[a])
        assert.deepEqual(state.data.logs.map(t=>t.trace_id),[b])
        assert.deepEqual(other.data.logs.map(t=>t.trace_id),[a])
    """)
