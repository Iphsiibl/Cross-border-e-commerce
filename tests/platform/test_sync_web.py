"""T-704 只回放同源任务 API，不接触 ERP 或凭据。"""
from test_workbench_web import WEB, check_js


def test_590_admin_scope_and_local_notice():
    check_js("""
        import { canSync } from './sync.js'
        import { localTarget } from './workbench.js'
        assert.ok(canSync({roles:['admin']}))
        for (const roles of [undefined,'admin',['finance'],['viewer'],['demo']]) {
            assert.ok(!canSync({roles,actions:['manage']}))
        }
        assert.equal(localTarget('#sync'),'#sync')
        for (const target of ['#sync/3','#sync?shop=A','//other/#sync']) assert.equal(localTarget(target),null)
    """)
    view = (WEB / "views/WorkspaceView.vue").read_text(encoding="utf-8")
    assert "canSync(identity)" in view and "target === '#sync'" in view
    assert "SyncView" in view


def test_590_592_same_origin_job_routes_and_csrf():
    check_js("""
        import { api } from './api.js'
        const calls=[]
        globalThis.document={cookie:'platform_csrftoken=example'}
        globalThis.fetch=async(path,options)=>{
            assert.equal(options.credentials,'same-origin')
            calls.push({path,...options})
            return new Response('{}')
        }
        await api.syncJobs()
        await api.syncPreview({shop:'US-01'})
        await api.syncSubmit({shop:'US-01',token:'testing'})
        for (const action of ['pause','cancel','resume','retry']) await api.syncAction(4,action)
        assert.deepEqual(calls.map(c=>c.path),['/api/sync/jobs','/api/sync/preview','/api/sync/jobs',
            '/api/sync/jobs/4/pause','/api/sync/jobs/4/cancel','/api/sync/jobs/4/resume','/api/sync/jobs/4/retry'])
        assert.equal(calls[0].method,'GET')
        for (const c of calls.slice(1)) {
            assert.equal(c.method,'POST')
            assert.equal(c.headers['X-CSRFToken'],'example')
        }
        assert.deepEqual(JSON.parse(calls[2].body),{shop:'US-01',token:'testing'})
        assert.equal(calls[3].body,'{}')
    """)


SETUP = """
    import { syncState, syncActions, jobActions, activeJob, uncovered, canPoll } from './sync.js'
    const identity={roles:['admin'],workspace:{kind:'demo',code:'DEMO'}}
    const scope={source:'replay',shop:'US-01',warehouse:'REPLAY'}
    const inputs={...scope,start:'2026-11-10',end:'2026-11-10',scenario:'normal',scheduled_at:''}
    const coverage={normal:2,refund:1,cancelled:1,exception:0,other:0}
    const job={...inputs,id:42,processed:4,total:9,checkpoint:4,attempts:1,state:'running',
        trace_id:'a'.repeat(32),reason:'',coverage,actions:['pause','cancel']}
    const preview={source:'replay',detail:'本地替身',coverage,total:9,token:'only-preview'}
    const ok=(data,status=200)=>({ok:true,status,data})
    const calls=[]
    const api={
        syncJobs:async()=>ok({shops:[scope],jobs:[job]}),
        syncPreview:async data=>{calls.push(data);return ok(preview)},
        syncSubmit:async data=>{calls.push(data);return ok({...job,id:43,state:'queued'},201)},
        syncAction:async (id,op)=>{calls.push([id,op]);return ok({...job,state:'paused',actions:['resume','cancel']})},
    }
    const state=syncState()
    const actions=syncActions(state,api,identity)
    await actions.refresh()
"""


def test_590_scope_is_from_server_only_and_preview_bound_to_inputs():
    check_js(SETUP + """
        assert.deepEqual(state.shops,[scope])
        assert.equal(calls.length,0)
        await actions.preview({...inputs,warehouse:'OTHER'})
        assert.equal(calls.length,0)
        assert.ok(state.error && !state.preview)
        await actions.preview({...inputs,username:'forged',workspace:'forged'})
        assert.deepEqual(calls,[inputs])
        assert.equal(state.preview.total,9)
        assert.deepEqual(uncovered(state.preview.coverage),['异常','其他边界'])
        await actions.submit({...inputs,scenario:'drift'})
        assert.equal(calls.length,1)
        assert.ok(!state.preview && state.error)
        await actions.preview(inputs)
        api.syncJobs=async()=>ok({shops:[],jobs:[]})
        await actions.refresh()
        assert.ok(!state.preview && !activeJob(state))
        await actions.submit(inputs)
        assert.equal(calls.length,2)
    """)


def test_590_refusal_stops_queries_and_hides_scope_progress_and_counts():
    check_js(SETUP + """
        await actions.preview(inputs)
        let attempts=0
        api.syncJobs=async()=>{attempts++;return {ok:false,status:403,data:{detail:'secret',jobs:[job]}}}
        await actions.refresh()
        assert.ok(!canPoll(state) && !state.preview && !state.jobs.length && !state.shops.length)
        assert.ok(state.error && !JSON.stringify(state).includes('secret'))
        await actions.refresh()
        await actions.preview(inputs)
        await actions.submit(inputs)
        await actions.control(42,'pause')
        assert.equal(attempts,1)
        assert.equal(calls.length,1)
        const viewer=syncActions(syncState(),api,{roles:['viewer']})
        await viewer.refresh()
        assert.equal(attempts,1)
    """)


def test_591_manual_scheduled_requests_preserve_token_no_duplicate_submissions():
    check_js(SETUP + """
        for (const scenario of ['normal','repeat','refund','renamed','rate','drift']) {
            const data={...inputs,scenario,scheduled_at:scenario==='normal'?'':'2027-11-10T09:30:00.000Z'}
            api.syncSubmit=async body=>{
                calls.push(body)
                return ok({...job,...data,id:43,state:'queued'},201)
            }
            await actions.preview(data)
            await Promise.all([actions.submit(data), actions.submit(data)])
            assert.deepEqual(calls.at(-1),{...data,token:preview.token})
            assert.equal(activeJob(state).id,43)
            assert.ok(!state.preview && !state.error)
            assert.equal(state.jobs.filter(j=>j.id===43).length,1)
        }
        assert.equal(calls.length,12)
    """)


def test_592_control_options_refresh_and_current_progress_agree():
    check_js(SETUP + """
        assert.equal(activeJob(state),state.jobs[0])
        assert.ok(canPoll(state))
        assert.deepEqual(jobActions(job),['pause','cancel'])
        assert.deepEqual(jobActions({...job,actions:'pause'}),[])
        assert.deepEqual(jobActions({...job,actions:['../x','resume','retry']}),[])
        await actions.control(42,'retry')
        assert.equal(calls.length,0)
        await actions.control(42,'pause')
        assert.deepEqual(calls,[[42,'pause']])
        assert.equal(activeJob(state).state,'paused')
        assert.deepEqual(jobActions(activeJob(state)),['resume','cancel'])
        api.syncJobs=async()=>ok({shops:[scope],jobs:[{...job,state:'completed',checkpoint:9,
            processed:9,actions:[]}]})
        await actions.refresh()
        assert.equal(activeJob(state).processed,state.jobs[0].checkpoint)
        assert.equal(activeJob(state).state,'completed')
        assert.deepEqual(jobActions(activeJob(state)),[])
        assert.deepEqual(jobActions({...job,state:'failed',actions:['retry','cancel']}),['retry','cancel'])
        assert.deepEqual(jobActions({...job,state:'failed',actions:['cancel']}),['cancel'])
    """)


def test_590_591_bad_preview_and_failed_confirmation_never_report_success():
    check_js(SETUP + """
        for (const issue of [{token:{}},{source:'erp'},{coverage:{}},{total:-1}]) {
            api.syncPreview=async()=>ok({...preview,...issue})
            await actions.preview(inputs)
            assert.ok(!state.preview && state.error)
        }
        api.syncPreview=async()=>ok(preview)
        for (const result of [{ok:false,status:409,data:{detail:'版本不符'}},
            {ok:false,status:503,data:{detail:'后台服务暂不可用'}},ok({},201),ok({...job,id:43,shop:'OTHER'},201)]) {
            await actions.preview(inputs)
            api.syncSubmit=async()=>result
            await actions.submit(inputs)
            assert.ok(!state.preview && state.error)
            assert.ok(!state.jobs.some(j=>j.id===43))
        }
    """)


def test_592_stale_poll_and_preview_do_not_restore_after_scope_change():
    check_js(SETUP + """
        let resolvePoll, resolvePreview, reads=0
        api.syncJobs=()=>new Promise(resolve=>{reads++;resolvePoll=resolve})
        const old=actions.refresh()
        const overlap=actions.refresh()
        assert.equal(reads,1)
        actions.stop()
        resolvePoll(ok({shops:[scope],jobs:[job]}))
        await Promise.all([old,overlap])
        assert.ok(!state.jobs.length && !state.shops.length && !canPoll(state))
        api.syncJobs=async()=>ok({shops:[scope],jobs:[]})
        api.syncPreview=()=>new Promise(resolve=>{resolvePreview=resolve})
        const other=syncState(), second=syncActions(other,api,identity)
        await second.refresh()
        const pending=second.preview(inputs)
        second.invalidate()
        resolvePreview(ok(preview))
        await pending
        assert.ok(!other.preview && !other.pending)
    """)
