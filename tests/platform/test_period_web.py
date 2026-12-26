"""T-801 合成账期前端合同，无外网、数据库或 ERP。"""
from test_workbench_web import WEB, check_js


def test_594_authenticated_period_routes_and_scoped_workbench():
    check_js("""
        import { api } from './api.js'
        globalThis.document={cookie:'platform_csrftoken=value'}
        const calls=[]
        globalThis.fetch=async (url,init)=>{
            assert.equal(init.credentials,'same-origin')
            calls.push({url,...init})
            return new Response('{}')
        }
        const shop='US & 1',period='2026-11'
        await api.periods(shop,period)
        await api.runPeriod({shop,period})
        await api.periodSnapshot(shop,4)
        assert.deepEqual(calls.map(c=>c.url),[
            '/api/periods?shop=US+%26+1&period=2026-11','/api/periods','/api/periods/4?shop=US+%26+1'])
        assert.deepEqual(calls.map(c=>c.method),['GET','POST','GET'])
        assert.equal(calls[1].headers['X-CSRFToken'],'value')
        assert.deepEqual(JSON.parse(calls[1].body),{shop,period})
    """)
    view = (WEB / "views/WorkspaceView.vue").read_text(encoding="utf-8")
    assert "PeriodView" in view and "账期工作台" in view and "access(identity)" in view
    maintenance = (WEB / "views/MaintenanceView.vue").read_text(encoding="utf-8")
    assert "'snapshots', '账期快照'" in maintenance


SETUP = """
    import {
        periodState, periodActions, canRun, ordersFor, signed, sourceRows, pageRows,
    } from './period.js'
    const shop='US-01',period='2026-11',site='US',timezone='America/Los_Angeles',currency='USD'
    const cutoff='2026-12-26T08:30:15.123456+08:00'
    const created='2026-12-26T00:30:15.123454Z'
    const params={shop,period,currency,timezone,cutoff,version:2}
    const header={id:15,actor:'财务',time:cutoff,rule_version:'R1',version:2,cutoff}
    const overview={...params,site,versions:[{version:1,time:'2026-12-24T00:00:00Z'},
        {version:2,time:created}],snapshots:[header]}
    const order={sku:'A-01',order_no:'O1',line_no:'001',computed:true,currency,net_sales:'850.00',
        contribution_profit:'300.00',contribution_rate:'35.29%',refs:[1,2],rate:{rate:'7',rate_version:'FX1',
        rate_source:'DEMO-FX',rate_date:'2026-11-10'},missing:[],scopes:[],erp_comparison:null}
    const group={currency,net_sales:'1050.00',contribution_profit:'380.00',contribution_rate:'36.19%',
        computed:2,excluded:0,partial:false}
    const profit={groups:[group],skus:[{...group,sku:'A-01'}],
        orders:[order,{...order,order_no:'O2',sku:'B-01',contribution_profit:'80.00'}],unallocated:[]}
    const pair={order_no:'O1',detail_id:'L3',order_record_id:'P3',settlement_record_id:'S3',
        expected:'-100.00',actual:'-90.00',difference:'10.00',currency,period,pending_review:true,
        rate_version:null,refs:[3,4],hypothesis:'待确认',next_step:'核对退款明细'}
    const settlement={status:'待核对',totals:[{currency,expected:'820.00',actual:'830.00',difference:'10.00'}],
        matched:[pair],differences:[pair],unmatched:[],expanded:['O1']}
    const rows=[1,2,3,4].map(id=>({id,record_id:['O1-001','FX1','P3','S3'][id-1],line:id+1,
        values:{shop},raw:{shop},version:2,batch_id:1,source:'合成样例 A'}))
    const snapshot={...params,site,...header,rows,profit,settlement,issues:[]}
    const ok=(data,status=200)=>({ok:true,status,data})
    const calls=[]
    const api={
        periods:async (s,p)=>{calls.push([s,p]);return ok(overview)},
        runPeriod:async body=>{calls.push(body);return ok(snapshot,201)},
        periodSnapshot:async(s,id)=>{calls.push([s,id]);return ok(snapshot)},
    }
    const state=periodState()
    const finance={roles:['finance']}
    const actions=periodActions(state,api,finance,shop)
    await actions.load(period)
"""


def test_594_microsecond_cutoff_range_old_versions_and_idempotent_run():
    check_js(SETUP + """
        assert.ok(canRun(state,finance))
        assert.equal(state.cutoff,cutoff)
        await Promise.all([actions.run(),actions.run()])
        assert.deepEqual(calls,[[shop,period],params])
        assert.deepEqual(state.snapshot,snapshot)
        assert.equal(state.overview.snapshots.length,1)
        api.runPeriod=async body=>{calls.push(body);return ok(snapshot)}
        await actions.run()
        assert.equal(calls[2].cutoff,cutoff)
        assert.equal(state.overview.snapshots.length,1)
        for (const invalid of ['2026-12-26T00:30:15.123453Z','2026-12-26T00:30:15.123457Z',
                '2026-12-26T00:30:15.123455','',null]) {
            actions.select(2,invalid)
            assert.ok(!canRun(state,finance) && !state.snapshot)
            await actions.run()
        }
        assert.equal(calls.length,3)
        actions.select(2,'2026-12-26T00:30:15.123454Z')
        assert.ok(canRun(state,finance))
        actions.select(1,'2026-12-25T00:00:00Z')
        api.runPeriod=async body=>{calls.push(body);return ok({...snapshot,...body,id:16,
            rows:rows.map(row=>({...row,version:1}))},201)}
        await actions.run()
        assert.equal(calls.at(-1).version,1)
        assert.equal(state.overview.snapshots[0].id,16)
        assert.equal(state.snapshot.version,1)
    """)


def test_594_partial_subtotals_sku_currency_isolation_and_precision():
    check_js(SETUP + """
        const excluded={...order,computed:false,missing:['缺汇率来源'],contribution_profit:null,rate:null}
        const partial={...profit,groups:[{...group,computed:1,excluded:1,partial:true,contribution_profit:'80.00'}],
            orders:[excluded,profit.orders[1],{...order,currency:'EUR'}]}
        api.periodSnapshot=async()=>ok({...snapshot,profit:partial})
        await actions.open(15)
        const data=state.snapshot.profit
        assert.equal(data.groups[0].contribution_profit,'80.00')
        assert.equal(data.groups[0].partial,true)
        assert.deepEqual(ordersFor(data,{sku:'A-01',currency}),[excluded])
        assert.deepEqual(sourceRows(state.snapshot,[2,1]).map(row=>row.record_id),['FX1','O1-001'])
        assert.deepEqual(sourceRows(state.snapshot,[88]),[])
    """)


def test_595_signed_differences_ordered_paging_and_unmatched_source_rows():
    check_js(SETUP + """
        await actions.open(15)
        const difference=state.snapshot.settlement.differences[0]
        assert.equal(signed(difference.difference),'+10.00')
        assert.equal(signed('10000000000000000.01'),'+10000000000000000.01')
        for (const v of ['-7.00','0.00','+10.00']) assert.equal(signed(v),v)
        assert.equal(signed(null),'不可用')
        assert.equal(difference.rate_version,null)
        assert.equal(difference.pending_review,true)
        assert.deepEqual(sourceRows(state.snapshot,difference.refs).map(row=>row.record_id),['P3','S3'])
        const entries=Array.from({length:23},(_,i)=>({...pair,detail_id:'L'+i}))
        assert.deepEqual(pageRows(entries,1),entries.slice(0,10))
        assert.deepEqual(pageRows(entries,3),entries.slice(20))
        assert.deepEqual(pageRows([],1),[])
    """)


def test_594_viewer_existing_only_and_denied_requests_clear_all_numbers():
    check_js(SETUP + """
        const viewer={roles:['viewer']}
        const client=periodActions(state,api,viewer,shop)
        assert.ok(!canRun(state,viewer))
        await client.run()
        await client.open(999)
        assert.equal(calls.length,1)
        await client.open(15)
        assert.equal(state.snapshot.id,15)
        assert.deepEqual(calls[1],[shop,15])
        api.periodSnapshot=async()=>({ok:false,status:403,data:{detail:'secret',profit}})
        await client.open(15)
        assert.ok(!state.overview && !state.snapshot && state.error && !JSON.stringify(state).includes('secret'))
        const other=periodActions(periodState(),api,{roles:['admin']},shop)
        await other.load(period)
        assert.equal(calls.length,2)
    """)


def test_594_interleaved_refresh_scope_exit_and_unexpected_snapshot_never_mix():
    check_js(SETUP + """
        let release
        api.periodSnapshot=()=>new Promise(resolve=>{release=resolve})
        const old=actions.open(15)
        await actions.load(period)
        release(ok(snapshot))
        await old
        assert.ok(!state.snapshot)
        for (const issue of [{id:77},{period:'2026-10'},{shop:'OTHER'},{version:1},
                {cutoff:'2026-12-26T00:30:15.123455Z'},{currency:'EUR'},{profit:{}},
                {rows:[{...rows[1],version:3}]},{rows:[{...rows[1],values:{shop:'OTHER'}}]}]) {
            api.periodSnapshot=async()=>ok({...snapshot,...issue})
            await actions.open(15)
            assert.ok(!state.snapshot && state.error)
        }
        api.runPeriod=async()=>({ok:false,status:409,data:{detail:'数据版本已变更'}})
        await actions.run()
        assert.ok(!state.snapshot && state.error)
        await actions.load(period)
        api.runPeriod=()=>new Promise(resolve=>{release=resolve})
        const pending=actions.run()
        actions.clear()
        release(ok(snapshot,201))
        await pending
        assert.ok(!state.snapshot && !state.overview && !state.pending)
    """)
