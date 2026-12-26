"""ACC-593 本地组件状态与 JSON 契约，使用合成费用明细。"""
from test_workbench_web import WEB, check_js


def test_same_source_manual_conflict_and_candidate_trace():
    check_js("""
        import { canReview } from './imports.js'
        const row={line:1,status:'conflict',resolution:'review',manual_conflict:true,errors:[],missing:[],
            matches:[{source:'费用',values:{amount:'1400',currency:'CNY'}}],values:{amount:'1450',currency:'CNY'}}
        const state={preview:{blocked:true,token:'proof',rows:[row]}}
        const form={source:'费用',kind:'fees'}
        assert.equal(canReview(state,form,1),true)
        row.manual_conflict=false
        assert.equal(canReview(state,form,1),false)
    """)
    for view in ("QualityView", "ImportView"):
        content = (WEB / f"views/{view}.vue").read_text("utf8")
        assert "candidate_record_id" in content and "decided_by" in content


def test_593_local_quality_api_and_scope_bound_components():
    check_js("""
        import { api } from './api.js'
        globalThis.document={cookie:'platform_csrftoken=test'}
        const calls=[]
        globalThis.fetch=async(path,init)=>{
            assert.equal(init.credentials,'same-origin')
            calls.push({path,...init})
            return new Response('{}')
        }
        const body={shop:'US + 01',period:'2026-11'}
        await api.quality(body)
        for (const action of ['reviewQuality','setQualityRule','scheduleQuality','resolveQuality']) {
            await api[action](body)
        }
        assert.deepEqual(calls.map(call=>call.path),[
            '/api/imports/quality?shop=US+%2B+01&period=2026-11',
            '/api/imports/quality/review','/api/imports/quality/rule',
            '/api/imports/quality/schedule','/api/imports/quality/resolve'])
        for (const call of calls.slice(1)) {
            assert.equal(call.method,'POST')
            assert.equal(call.headers['X-CSRFToken'],'test')
            assert.deepEqual(JSON.parse(call.body),body)
        }
    """)
    workspace = (WEB / "views/WorkspaceView.vue").read_text(encoding="utf-8")
    assert "QualityView" in workspace and "access(identity)" in workspace
    imports = (WEB / "views/ImportView.vue").read_text(encoding="utf-8")
    assert "state.preview.issues" in imports and "送交复核" in imports


SETUP = """
    import { qualityActions, qualityState, issueCounts } from './quality.js'
    const shop='US-01', period='2026-11'
    const issues=['missing','duplicate','abnormal','expired','unlinked'].map(type=>({
        type,kind:'fees',record_id:'O1-cost',field:'amount',detail:'检查依据'
    }))
    const item={id:17,record_id:'O1-cost',field:'fees.amount',original:'1400',candidate:'1500',
        original_source:'手工',candidate_source:'ERP 文件',currency:'CNY',rule_version:2,state:'pending',reason:'',version:5}
    const data={version:5,issues,rules:[{field:'fees.amount',source:'手工',version:2}],
        cases:[item],scans:[{id:4,state:'completed',scheduled_at:'2026-12-01T08:00:00Z',version:5,issues}]}
    const ok=data=>({ok:true,status:200,data})
    const state=qualityState(),calls=[]
    const write=async body=>{calls.push(body);return ok({ok:true})}
    const api={quality:async p=>{calls.push(p);return ok(data)},setQualityRule:write,
        resolveQuality:write,scheduleQuality:write}
    const identity={roles:['finance']}
    const actions=qualityActions(state,api,identity,shop)
    await actions.load(period)
"""


def test_593_counts_versioned_rules_schedule_and_explicit_record_decision():
    check_js(SETUP + """
        assert.deepEqual(issueCounts([...issues,issues[0]]),
            {missing:2,duplicate:1,abnormal:1,expired:1,unlinked:1})
        assert.deepEqual(issueCounts(state.data.scans[0].issues),issueCounts(issues))
        assert.deepEqual(calls,[{shop,period}])
        await actions.rule('fees.amount','  ERP 文件 ')
        assert.deepEqual(calls[1],{shop,period,field:'fees.amount',source:'ERP 文件',version:2})
        assert.deepEqual(calls[2],{shop,period})
        await actions.rule('orders.sales','手工')
        assert.equal(calls[3].version,0)
        const date='2027-11-10T11:20'
        await actions.schedule(date)
        assert.deepEqual(calls[5],{shop,period,scheduled_at:new Date(date).toISOString()})
        assert.equal(state.data.cases[0].original,'1400')
        for (const decision of ['keep','adopt']) {
            item.rule_version=0
            await actions.resolve(17,decision,' 发票凭据 A ')
            assert.deepEqual(calls.at(-2),{shop,period,id:17,decision,reason:'发票凭据 A'})
            assert.deepEqual(calls.at(-1),{shop,period})
        }
    """)


def test_593_reject_absent_evidence_unsupported_rule_and_read_only_writes():
    check_js(SETUP + """
        for (const role of ['finance','viewer']) {
            const panel=qualityState()
            const client=qualityActions(panel,api,{roles:[role]},shop)
            await client.load(period)
            const before=calls.length
            await client.resolve(17,'adopt','  ')
            await client.resolve(18,'adopt','发票')
            await client.resolve(17,'unknown','发票')
            await client.rule('orders.invalid','A')
            await client.rule('fees.amount',' ')
            await client.schedule('invalid')
            if (role==='viewer') {
                await client.resolve(17,'adopt','发票')
                await client.rule('fees.amount','ERP')
                await client.schedule('2027-11-10T23:20')
            }
            assert.equal(calls.length,before)
        }
        item.state='kept'
        const n=calls.length
        await actions.resolve(17,'adopt','凭据')
        assert.equal(n,calls.length)
    """)


def test_593_stale_month_and_scope_changes_or_revocation_remove_sensitive_results():
    check_js(SETUP + """
        const waiting=[]
        api.quality=p=>new Promise(resolve=>waiting.push(resolve))
        const late=actions.load(period)
        const now=actions.load('2026-12')
        assert.ok(!state.data)
        waiting[1](ok({...data,version:9}))
        await now
        waiting[0](ok(data))
        await late
        assert.equal(state.data.version,9)
        actions.clear()
        await actions.resolve(17,'adopt','依据')
        assert.equal(calls.length,1)
        const stopped=actions.load(period)
        actions.clear()
        waiting[2](ok(data))
        await stopped
        assert.ok(!state.data && !state.pending)
        api.quality=async()=>ok(data)
        await actions.load(period)
        api.resolveQuality=async()=>({status:403,ok:false,data:{detail:'private'}})
        await actions.resolve(17,'adopt','依据')
        assert.ok(!state.data && !state.message && state.error && !state.error.includes('private'))
    """)


def test_593_duplicate_click_failed_and_invalid_write_receipts_no_false_success():
    check_js(SETUP + """
        let finish,requests=0
        api.resolveQuality=async()=>{requests++;return new Promise(resolve=>{finish=resolve})}
        const first=actions.resolve(17,'adopt','依据')
        const second=actions.resolve(17,'keep','其他手工证据')
        assert.equal(requests,1)
        finish(ok({ok:true}))
        await Promise.all([first,second])
        assert.ok(state.message && !state.pending)
        for (const result of [{ok:false,status:409,data:{detail:'版本已变化'}},
                {ok:false,status:503,data:{detail:'暂不可用'}},ok({ok:'true'}),ok({})]) {
            await actions.load(period)
            api.setQualityRule=async()=>result
            await actions.rule('fees.amount','手录')
            assert.ok(!state.message && state.error)
        }
    """)


REVIEW = """
    import { importState, importActions, canConfirm, canReview } from './imports.js'
    const file={name:'fee.csv',arrayBuffer:async()=>new Uint8Array([0,1,255]).buffer}
    const form={file,kind:'fees',source:'ERP 文件',period:'2026-11',mapping:[],units:{},sheet:''}
    const row={line:2,raw:{amount:'1500'},values:{amount:'1500',currency:'CNY'},status:'conflict',
        reason:'需复核',errors:[],missing:[],resolution:'review',
        matches:[{source:'手工',values:{amount:'1400',currency:'CNY'}}]}
    const preview={token:'signed',version:3,rows:[row],blocked:true,issues,
        counts:{new:0,duplicate:0,incomplete:0,error:0,conflict:1}}
    api.previewImport=async p=>{calls.push(p);return ok(preview)}
    api.reviewQuality=write
    api.confirmImport=async()=>assert.fail('不得走普通确认')
    const draft=importState(), client=importActions(draft,api,identity,shop)
    await client.preview(form)
"""


def test_593_blocked_only_explicit_review_binds_file_token_and_line():
    check_js(SETUP + REVIEW + """
        assert.deepEqual(draft.preview.issues,issues)
        assert.ok(canReview(draft,form,2))
        draft.links=[2]
        draft.reason='不能绕过'
        assert.ok(!canConfirm(draft))
        await client.confirm(form)
        await client.review(form,3)
        assert.equal(calls.length,2)
        const result=await client.review(form,2)
        assert.equal(result,true)
        assert.deepEqual(calls[2],{...calls[1],token:'signed',line:2})
        assert.ok(!draft.preview && !draft.receipt)
    """)


def test_593_cross_currency_or_stale_file_never_submits_and_stale_receipt_never_navigates():
    check_js(SETUP + REVIEW + """
        row.values.currency='USD'
        assert.ok(!canReview(draft,form,2))
        await client.review(form,2)
        row.values.currency='CNY'
        await client.review({...form,file:{...file,name:'new.csv'}},2)
        assert.ok(!draft.preview && draft.error)
        assert.equal(calls.length,2)
        await client.preview(form)
        let reply
        api.reviewQuality=()=>new Promise(resolve=>{reply=resolve})
        const request=client.review(form,2)
        await new Promise(resolve=>setTimeout(resolve,0))
        client.cancel()
        reply(ok({ok:true}))
        assert.ok(!await request)
        await client.preview(form)
        api.reviewQuality=async()=>ok({ok:[]})
        assert.ok(!await client.review(form,2))
        assert.ok(draft.error && !draft.preview)
    """)
