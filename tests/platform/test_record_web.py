"""T-605 通过 Node 验证请求契约与前端状态转换，不接触网络或业务数据库。"""
from test_workbench_web import WEB, check_js


def test_552_553_preview_save_revise_and_history_use_selected_shop_and_csrf():
    check_js("""
        import { api } from './api.js'
        const calls = []
        globalThis.document = {cookie:'platform_csrftoken=synthetic'}
        globalThis.fetch = async (path, init) => {
            calls.push([path, init])
            return {ok:true, status:200, text:async () => '{}'}
        }
        const inputs = {source_id:'0001', sales:'9007199254740993.27'}
        await api.preview('US-01',inputs)
        await api.saveRecord('US-01',inputs)
        await api.saveRecord('US-01',inputs,5)
        await api.history('US-01',{order_id:'O1&x',as_of:'2026-11-10',status:'待补'})
        await api.record('US-01',5)
        assert.deepEqual(calls.slice(0,3).map(x => x[0]),[
            '/api/records/preview','/api/records','/api/records/5/revise'
        ])
        for (const [,init] of calls.slice(0,3)) {
            assert.equal(init.method,'POST')
            assert.equal(init.headers['X-CSRFToken'],'synthetic')
            assert.deepEqual(JSON.parse(init.body),{shop:'US-01',inputs})
        }
        const [url,query] = calls[3][0].split('?')
        assert.equal(url,'/api/records')
        assert.deepEqual(Object.fromEntries(new URLSearchParams(query)), {
            shop:'US-01',order_id:'O1&x',as_of:'2026-11-10',status:'待补'
        })
        assert.equal(calls[4][0],'/api/records/5?shop=US-01')
    """)


SETUP = """
    import { panel, startEntry, submitEntry, openRecord, searchHistory, cancelRequests } from './records.js'
    const s = panel('US-01',['calculate','save','read'])
    const pending = {record_status:'待补', missing:['汇率来源'], contribution_profit:null}
    const computed = {record_status:'已保存', missing:[], contribution_profit:'300.00'}
    const ok = (data,status=200) => ({ok:true,data,status})
    const r1 = {id:7, shop:'US-01', version:1, status:'待补', result:pending,
        inputs:{source_id:'O1-001',rate_source:''},event:{success:true,version:1,object_id:7}}
    const r2 = {...r1,id:8, version:2, previous_id:7, status:'已保存', result:computed,
        event:{success:true,version:2,object_id:8}}
    const api = {
        preview:async (_,inputs) => ok({result:inputs.rate_source ? computed : pending}),
        saveRecord:async (_,inputs,id) => ok(id ? r2 : r1,201),
        history:async () => ok({items:[r2,r1],total:2}),
        record:async (_,id) => ok(id===7 ? r1 : r2),
    }
"""


def test_544_initial_admin_can_open_empty_entry_and_sample_without_grants():
    page = (WEB / "views/WorkspaceView.vue").read_text(encoding="utf-8")
    button = page.split('>手工录入</el-button>')[0].rsplit('<el-button', 1)[1]
    assert ':disabled=' not in button and "showRecords('entry')" in button
    check_js(SETUP + """
        const admin = panel(null,['manage','read'])
        startEntry(admin,'demo')
        assert.ok(Object.values(admin.inputs).every(x=>x===''))
        startEntry(admin,'demo',true)
        assert.equal(admin.inputs.order_id,'O1')
        assert.equal(admin.canSave,false)
        assert.equal(admin.canCalculate,false)
        const noShop = panel(null,['calculate','save','read'])
        assert.equal(noShop.canSave,false)
        assert.equal(noShop.canCalculate,false)
        let calls = 0
        const fake = {preview:()=>calls++,saveRecord:()=>calls++,history:()=>calls++}
        await submitEntry(admin,fake,false)
        await submitEntry(admin,fake,true)
        await searchHistory(admin,fake)
        assert.equal(calls,0)
    """)


def test_555_unconfirmed_or_mismatched_audit_never_reports_success():
    check_js(SETUP + """
        for (const event of [null,{}, {version:1}, {version:1,success:false},
                             {version:2,success:true}, {version:1,success:true,object_id:27}]) {
            startEntry(s,'demo',true)
            await submitEntry(s,api,false)
            await submitEntry(s,{saveRecord:async()=>ok({...r1,event},201)},true)
            assert.equal(s.message,'')
            assert.equal(s.record,null)
            assert.ok(s.error)
        }
    """)


def test_552_556_preview_missing_save_and_revise_without_overwriting_previous_version():
    check_js(SETUP + """
        startEntry(s,'business',true)
        assert.ok(Object.values(s.inputs).every(x=>x===''))
        startEntry(s,'demo',true)
        assert.equal(s.inputs.source_id,'O1-001')
        s.inputs.rate_source=''
        await submitEntry(s,api,false)
        assert.equal(s.result.contribution_profit,null)
        assert.equal(s.record,null)
        await submitEntry(s,api,true)
        assert.equal(s.record.id,7)
        startEntry(s,'demo',false,s.record)
        s.inputs.rate_source='DEMO-FX'
        await submitEntry(s,api,false)
        await submitEntry(s,api,true)
        assert.equal(s.record.previous_id,7)
        assert.equal(s.record.result.contribution_profit,'300.00')
        await openRecord(s,api,7)
        assert.equal(s.record.inputs.rate_source,'')
        assert.equal(s.record.status,'待补')
    """)


def test_555_557_558_error_conflict_and_malformed_success_do_not_announce_success():
    check_js(SETUP + """
        for (const failure of [
            async()=>({ok:false,status:503,data:{detail:'secret'}}),
            async()=>{throw new Error('secret')},
            async()=>ok({},201),
            async()=>({ok:false,status:409,data:{reload_id:8}}),
        ]) {
            startEntry(s,'demo',false,r1)
            await submitEntry(s,api,false)
            await submitEntry(s,{...api,saveRecord:failure},true)
            assert.equal(s.record,null)
            assert.equal(s.message,'')
            assert.ok(s.error && !s.error.includes('secret'))
        }
        assert.equal(s.reloadId,8)
        await openRecord(s,api,s.reloadId)
        assert.equal(s.record.id,8)
        assert.equal(s.error,'')
    """)


def test_554_559_560_readonly_history_and_stale_callbacks():
    check_js(SETUP + """
        const reader = panel('US-01',['read'])
        await searchHistory(reader,api)
        assert.equal(reader.total,2)
        await openRecord(reader,api,7)
        assert.equal(reader.record.id,7)
        assert.equal(reader.canSave,false)
        let writes=0
        await submitEntry(reader,{saveRecord:()=>writes++,preview:()=>writes++},true)
        assert.equal(writes,0)
        let resolve
        const late = ()=>new Promise(done=>{resolve=done})
        const older = searchHistory(reader,{history:late})
        assert.equal(reader.record,null)
        assert.equal(reader.total,null)
        await openRecord(reader,api,8)
        resolve(ok({items:[r1],total:1}))
        await older
        assert.equal(reader.record.id,8)
        assert.equal(reader.total,null)
        const loading = openRecord(reader,{record:late},7)
        cancelRequests(reader)
        resolve(ok(r1))
        await loading
        assert.equal(reader.record,null)
        const denied = {record:async()=>({ok:false,status:403,data:{detail:'secret'}})}
        await openRecord(reader,denied,7)
        assert.ok(reader.error && !reader.error.includes('secret'))
        assert.equal(reader.record,null)
    """)


def test_553_558_require_source_and_unchanged_preview_and_ignore_late_save():
    check_js(SETUP + """
        let count=0, resolve
        const saving = {...api,saveRecord:()=>{count++; return new Promise(done=>{resolve=done})}}
        startEntry(s,'demo',true)
        s.inputs.source_id=''
        await submitEntry(s,saving,false)
        await submitEntry(s,saving,true)
        assert.equal(count,0)
        s.inputs.source_id='O1-001'
        await submitEntry(s,saving,false)
        s.inputs.sales='999'
        await submitEntry(s,saving,true)
        assert.equal(count,0)
        await submitEntry(s,saving,false)
        const first=submitEntry(s,saving,true)
        await submitEntry(s,saving,true)
        assert.equal(count,1)
        cancelRequests(s)
        resolve(ok(r1,201))
        await first
        assert.equal(s.message,'')
        assert.equal(s.record,null)
    """)


def test_552_deduction_tables_preserve_erp_and_only_show_agent_once():
    check_js("""
        import { deductionTables } from './records.js'
        const agent = {title:'贡献利润·Agent 口径', items:[{field:'广告费',status:'已扣'}]}
        const erp = {title:'贡献利润·ERP 口径', items:[{field:'广告费',status:'未扣'}]}
        const scopes = [{deduction_table:null},{deduction_table:structuredClone(agent)},{deduction_table:erp}]
        assert.deepEqual(deductionTables({deduction_table:agent, scopes}), [agent,erp])
        assert.deepEqual(deductionTables({deduction_table:null, scopes}), [agent,erp])
        assert.deepEqual(deductionTables({deduction_table:agent, scopes:[]}), [agent])
        assert.deepEqual(deductionTables({deduction_table:null, scopes:[]}), [])
    """)
