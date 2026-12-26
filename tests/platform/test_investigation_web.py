"""ACC-599 财务只读调查的本地回放。"""
from test_workbench_web import WEB, check_js


SETUP = """
    import { investigationState, investigate, clearInvestigation } from './investigation.js'
    const snapshot={id:8,shop:'US-01',rows:[
        {id:1,kind:'orders'},{id:2,kind:'rates'},{id:3,kind:'expected'},{id:4,kind:'actual'}],
        settlement:{differences:[{refs:[3,4]}]}}
    const result={snapshot_id:8,ref:4,mode:'rules',classification:'退款差额',hypotheses:['需核实退款凭证'],
        missing:['费率依据'],checklist:['取回原始结算单'],attribution:'secret',
        evidence:[{tool:'orders',refs:[1],facts:['O1'],extra:'secret'},{tool:'rates',refs:[2],facts:['FX1']},
            {tool:'settlements',refs:[3,4],facts:['P3/S3']}]}
    const identity={roles:['finance']},state=investigationState()
    const calls=[]
    const ok=(data=result)=>({ok:true,status:200,data})
    const api={investigation:async (...args)=>{calls.push(args);return ok()}}
    const load=()=>investigate(state,api,identity,snapshot,4)
"""


def test_599_read_only_investigation_for_finance_only():
    check_js(SETUP + """
        import { api as real } from './api.js'
        globalThis.fetch=async(url,init)=>{
            assert.equal(url,'/api/periods/8/investigation?shop=US-01&ref=4')
            assert.equal(init.method,'GET')
            assert.equal(init.credentials,'same-origin')
            assert.equal(init.body,null)
            return new Response(JSON.stringify(result))
        }
        await investigate(state,real,identity,snapshot,4)
        assert.equal(state.data.classification,'退款差额')
        assert.deepEqual(state.data.evidence.map(item=>item.refs),[[1],[2],[3,4]])
        assert.deepEqual(state.data.missing,['费率依据'])
        assert.ok(!JSON.stringify(state).includes('secret'))
        for (const roles of [['viewer'],['admin'],'finance',null]) {
            await investigate(state,api,{roles},snapshot,4)
            assert.ok(!state.data)
        }
        for (const id of [3,5,'4',null]) await investigate(state,api,identity,snapshot,id)
        assert.equal(calls.length,0)
        await load()
        assert.deepEqual(calls,[[8,'US-01',4]])
    """)
    review = (WEB / 'views/PeriodReview.vue').read_text(encoding='utf-8')
    assert 'PeriodInvestigation v-if="writer"' in review and '@denied=' in review


def test_599_only_current_snapshot_rows_and_rule_mode():
    check_js(SETUP + """
        const tools=result.evidence
        for (const invalid of [{mode:'model'},{ref:3},{snapshot_id:9},{hypotheses:[{x:'secret'}]},
                {evidence:[...tools.slice(0,2),{...tools[2],refs:[3,99]}]},
                {evidence:[...tools.slice(0,2),{...tools[2],tool:'remote'}]}, {evidence:[tools[0],tools[0],tools[2]]}]) {
            api.investigation=async()=>ok({...result,...invalid})
            await load()
            assert.ok(!state.data && state.error && !state.pending)
            assert.ok(!JSON.stringify(state).includes('secret'))
        }
        api.investigation=async()=>ok({...result,evidence:[tools[0],{tool:'rates',refs:[],facts:[]},tools[2]]})
        await load()
        assert.equal(state.data.evidence[1].refs.length,0)
    """)


def test_599_denial_race_and_scope_exit_do_not_reveal_old_evidence():
    check_js(SETUP + """
        await load()
        const requests=[]
        api.investigation=()=>new Promise(resolve=>requests.push(resolve))
        const old=load()
        assert.ok(!state.data)
        const latest=load()
        requests[1]({status:403,ok:false,data:{detail:'secret'}})
        await latest
        requests[0](ok())
        await old
        assert.ok(state.denied && !state.data && state.error && !JSON.stringify(state).includes('secret'))
        clearInvestigation(state)
        const leaving=load()
        clearInvestigation(state)
        requests[2](ok())
        await leaving
        assert.ok(!state.data && !state.pending)
    """)
