"""T-802 锁期、双口径退款、费用与报表的本地前端回放。"""
from test_workbench_web import WEB, check_js


def test_596_598_same_origin_endpoints_csrf_and_tabs():
    check_js("""
        import { api } from './api.js'
        globalThis.document={cookie:'platform_csrftoken=token'}
        const requests=[]
        globalThis.fetch=async(path,opts)=>{
            requests.push({path,...opts})
            assert.equal(opts.credentials,'same-origin')
            return new Response('content')
        }
        const shop='US + 01'
        await api.periodReview(5,shop)
        await api.updateReview(5,{shop,revision:3,action:'claim',ref:2})
        await api.exportPeriod(5,shop,'csv','summary')
        await api.exportPeriod(5,shop,'xlsx','profit')
        assert.deepEqual(requests.map(r=>r.path),[
            '/api/periods/5/review?shop=US+%2B+01','/api/periods/5/review',
            '/api/periods/5/export?shop=US+%2B+01&fmt=csv&sheet=summary',
            '/api/periods/5/export?shop=US+%2B+01&fmt=xlsx'])
        assert.equal(requests[1].headers['X-CSRFToken'],'token')
        assert.equal(requests[1].method,'POST')
        assert.deepEqual(JSON.parse(requests[1].body),{shop,revision:3,action:'claim',ref:2})
    """)
    page = (WEB / "views/PeriodView.vue").read_text(encoding="utf-8")
    assert "复核与锁定" in page and "退款与分摊" in page and "历史与导出" in page
    timeline = (WEB / "views/PeriodReview.vue").read_text(encoding="utf-8")
    assert "event.amount" in timeline and "event.rule" in timeline and "event.reason" in timeline


SETUP = """
    import { reviewState, reviewActions, refundsFor, sheets } from './periodReview.js'
    const shop='US-01', ref=52
    const snapshot={id:5,shop,period:'2026-11',settlement:{differences:[
        {refs:[34,ref],order_record_id:'P3',settlement_record_id:'S3',difference:'10.00'}
    ]}}
    const item={ref,state:'open',owner:'',reason:'',evidence:'',correction_id:null}
    const refund={ref,order_no:'O1',amount:'-90.00',currency:'USD',original_period:'2026-11',settlement_period:'2026-12'}
    const fee={ref:4,fee_type:'ad_fee',currency:'USD',original:'30.00',allocated:'0.00',
        unallocated:'30.00',rule:'',reason:'',adjustable:true}
    const analysis={fees:[fee],totals:[{currency:'USD',original:'30.00',allocated:'0.00',unallocated:'30.00'}],
        refunds:{orders:[{...refund,month:'2026-11'}],settlements:[{...refund,month:'2026-12'}]}}
    const data={revision:0,locked:false,previous_id:null,items:[item],analysis,events:[]}
    const ok=data=>({ok:true,status:200,data:structuredClone(data)})
    const calls=[],downloads=[]
    const api={periodReview:async(id,s)=>{assert.deepEqual([id,s],[5,shop]);return ok(data)},
        updateReview:async(id,body)=>{
            calls.push([id,body])
            data.revision++
            if(body.action==='lock') Object.assign(data,{locked:true,previous_id:body.previous_id})
            if(body.action==='claim') Object.assign(item,{state:'claimed',owner:'finance'})
            if(body.action==='evidence') Object.assign(item,{state:'documented',evidence:body.reason})
            if(body.action==='review') Object.assign(item,{state:'reviewed',correction_id:body.correction_id})
            if(body.action==='close') Object.assign(item,{state:'closed'})
            return ok(data)
        },
        exportPeriod:async(...args)=>{
            downloads.push(args)
            return ok(new Blob(['synthetic']))
        }}
    const state=reviewState(),identity={roles:['finance']}
    const actions=reviewActions(state,api,identity,snapshot)
    await actions.load()
"""


def test_596_claim_evidence_lock_link_review_close_payload_and_revision():
    check_js(SETUP + """
        data.previous_id=3
        await actions.load()
        await actions.post('claim',{ref,owner:'forged'})
        await actions.post('evidence',{ref,reason:' 票据 A '})
        await actions.post('lock',{confirm:true,previous_id:3})
        await actions.post('review',{ref,reason:'T2 核平',correction_id:6})
        await actions.post('close',{ref,reason:'核对完成',correction_id:6})
        assert.deepEqual(calls,[
            [5,{shop,revision:0,action:'claim',ref}],
            [5,{shop,revision:1,action:'evidence',ref,reason:'票据 A'}],
            [5,{shop,revision:2,action:'lock',confirm:true,previous_id:3}],
            [5,{shop,revision:3,action:'review',ref,reason:'T2 核平',correction_id:6}],
            [5,{shop,revision:4,action:'close',ref,reason:'核对完成',correction_id:6}],
        ])
        assert.equal(state.data.items[0].state,'closed')
        assert.equal(state.data.previous_id,3)
        assert.equal(snapshot.settlement.differences[0].difference,'10.00')
    """)


def test_596_refuse_bypass_missing_evidence_wrong_snapshot_or_absent_confirmation():
    check_js(SETUP + """
        await actions.post('lock',{confirm:'true'})
        await actions.post('lock',{confirm:true,previous_id:5})
        await actions.post('lock',{confirm:true,previous_id:3})
        await actions.post('claim',{ref:88})
        await actions.post('close',{ref,reason:'绕过',correction_id:6})
        assert.equal(calls.length,0)
        await actions.post('claim',{ref})
        await actions.post('evidence',{ref,reason:'  '})
        assert.equal(calls.length,1)
        await actions.post('evidence',{ref,reason:'凭证'})
        await actions.post('review',{ref,reason:'同版本',correction_id:5})
        await actions.post('review',{ref,reason:'无关联',correction_id:null})
        await actions.post('review',{ref,reason:'',correction_id:6})
        assert.equal(calls.length,2)
    """)


def test_597_refunds_independent_exact_decimal_fee_evidence_and_locked():
    check_js(SETUP + """
        assert.deepEqual(refundsFor(state.data,'orders'),[{...refund,month:'2026-11'}])
        assert.deepEqual(refundsFor(state.data,'settlements'),[{...refund,month:'2026-12'}])
        assert.deepEqual(refundsFor(state.data,'both'),[])
        const values={ref:4,rule:'签收单',reason:'单据核对',amount:'10.01'}
        for (const invalid of [{ref:3},{reason:' '},{rule:''},{amount:10.01},{amount:'1e1'}]) {
            await actions.post('allocate',{...values,...invalid})
        }
        assert.equal(calls.length,0)
        await actions.post('allocate',values)
        assert.deepEqual(calls[0][1],{shop,revision:0,action:'allocate',...values})
        await actions.post('lock',{confirm:true,previous_id:null})
        await actions.post('allocate',values)
        await actions.post('lock',{confirm:true,previous_id:null})
        assert.equal(calls.length,2)
    """)


def test_598_download_sheet_whitelist_viewer_read_only_and_denial():
    check_js(SETUP + """
        await actions.post('lock',{confirm:true,previous_id:null})
        const files=[],save=(blob,name)=>files.push(name)
        for (const key of ['summary','profit','differences','unmatched','missing']) {
            assert.ok(sheets[key])
            await actions.download('csv',key,save)
        }
        await actions.download('xlsx','profit',save)
        await actions.download('csv','raw',save)
        await actions.download('json','profit',save)
        assert.equal(files.length,6)
        assert.equal(downloads.length,6)
        assert.deepEqual(downloads[0],[5,shop,'csv','summary'])
        assert.ok(files[5].endsWith('.xlsx'))
        const viewer=reviewActions(reviewState(),api,{roles:['viewer']},snapshot)
        await viewer.load()
        await viewer.download('csv','summary',save)
        await viewer.post('claim',{ref})
        assert.equal(downloads.length,6)
        assert.equal(calls.length,1)
        api.exportPeriod=async()=>({ok:false,status:403,data:{detail:'private'}})
        await actions.download('xlsx',null,save)
        assert.equal(files.length,6)
        assert.ok(!state.data && state.denied && !state.error.includes('private'))
    """)


def test_596_concurrent_op_late_results_and_conflict_clear_stale_decisions():
    check_js(SETUP + """
        let finish,n=0
        api.updateReview=()=>new Promise(resolve=>{n++;finish=resolve})
        const first=actions.post('claim',{ref})
        const second=actions.post('claim',{ref})
        assert.equal(n,1)
        actions.clear()
        finish(ok({...data,revision:1}))
        await Promise.all([first,second])
        assert.ok(!state.data && !state.pending)
        for (const reply of [{ok:false,status:409,data:{detail:'其他人已更新'}},ok(data),ok({revision:9})]) {
            await actions.load()
            api.updateReview=async()=>reply
            await actions.post('claim',{ref})
            assert.ok(state.error && !state.message && !state.data)
        }
    """)
