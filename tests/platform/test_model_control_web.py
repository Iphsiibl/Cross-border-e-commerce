"""真实模型测试控制的客户端白名单、逐次确认及并发。仅使用内存响应。"""
from test_workbench_web import WEB, check_js


SETUP = """
    import { modelControl, perform, canAct, clearControl, costText } from './modelControl.js'
    const state=modelControl(), calls=[]
    const last={passed:true,elapsed_ms:75,input_tokens:8,output_tokens:null,max_cost_micro_cny:220}
    const off={available:true,enabled:false,revision:1,busy:false,last:null}
    const on={...off,enabled:true,revision:2}
    const ok=data=>({ok:true,status:200,data})
    const api={modelStatus:async()=>{calls.push('read');return ok(off)},
        changeModel:async body=>{calls.push(body);return ok({...on,last,revision:3})}}
    const act=action=>perform(state,api,action)
"""


def test_same_origin_csrf_and_each_test_requires_a_new_confirmation():
    check_js(SETUP + """
        import { api as real } from './api.js'
        globalThis.document={cookie:'platform_csrftoken=synthetic'}
        const received=[]
        globalThis.fetch=async (path,init)=>{
            assert.equal(path,'/api/operations/model')
            assert.equal(init.credentials,'same-origin')
            if (init.method==='POST') assert.equal(init.headers['X-CSRFToken'],'synthetic')
            received.push([init.method,JSON.parse(init.body)])
            return new Response(JSON.stringify(init.method==='GET'?off:on))
        }
        const send=a=>perform(state,real,a)
        assert.ok(!canAct(state,'test'))
        await send('read')
        await send('test')
        await send('enable')
        await send('test')
        state.confirm=true
        await send('test')
        await send('test')
        await send('disable')
        assert.deepEqual(received,[
          ['GET',null],['POST',{action:'enable',revision:1}],
          ['POST',{action:'test',revision:2,confirm:true}],['POST',{action:'disable',revision:2}]])
    """)


def test_only_validated_fields_are_visible_and_failed_reads_do_not_expose_raw_errors():
    check_js(SETUP + """
        api.modelStatus=async()=>ok({...on,token:'secret',last:{...last,answer:'secret'}})
        await act('read')
        assert.deepEqual(state.data,{...on,last})
        assert.ok(!JSON.stringify(state).includes('secret'))
        assert.equal(costText(220),'0.000220 元')
        assert.equal(costText(null),'暂无数据')
        for (const item of [{revision:-1},{busy:1},{enabled:'true'},{available:null},{last:{}},
            {last:{...last,passed:1}},{last:{...last,elapsed_ms:-1}},
            {last:{...last,output_tokens:'secret'}},{last:{...last,max_cost_micro_cny:1.2}}]) {
            api.modelStatus=async()=>ok({...on,...item})
            await act('read')
            assert.ok(!state.data && state.error)
        }
        api.modelStatus=async()=>{throw Error('secret')}
        await act('read')
        assert.ok(!JSON.stringify(state).includes('secret'))
    """)


def test_no_automatic_repeat_after_conflict_or_revocation():
    check_js(SETUP + """
        state.data=on
        state.confirm=true
        api.changeModel=async body=>{calls.push(body);return {status:409,data:{detail:'secret'}}}
        await act('test')
        assert.deepEqual(calls,[{action:'test',revision:2,confirm:true},'read'])
        assert.deepEqual(state.data,off)
        assert.ok(!state.confirm && state.error)
        for(const status of [401,403]) {
            const current=modelControl()
            current.data=on
            current.confirm=true
            await perform(current,{changeModel:async()=>({status,data:{detail:'secret'}})},'test')
            assert.ok(current.denied && !current.data && !current.confirm)
            assert.ok(!JSON.stringify(current).includes('secret'))
        }
    """)


def test_switch_off_when_unavailable_or_busy_and_concurrent_submission():
    check_js(SETUP + """
        state.data={...off,available:false}
        assert.ok(!canAct(state,'enable'))
        state.data={...on,available:false,busy:true}
        assert.ok(!canAct(state,'test') && canAct(state,'disable'))
        let finish
        state.data=on
        state.confirm=true
        api.changeModel=body=>{
            calls.push(body.action)
            if (body.action==='disable') return ok({...off,revision:4})
            return new Promise(resolve=>finish=resolve)
        }
        const first=act('test')
        await act('test')
        assert.ok(canAct(state,'disable'))
        await act('disable')
        finish(ok({...on,last,revision:3}))
        await first
        assert.deepEqual(calls,['test','disable'])
        assert.equal(state.data.enabled,false)
        let read
        api.modelStatus=()=>new Promise(resolve=>read=resolve)
        const pending=act('read')
        clearControl(state)
        read(ok(on))
        await pending
        assert.ok(!state.data)
    """)


def test_confirmation_and_history_are_separate():
    summary = (WEB / 'views/OperationsSummary.vue').read_text(encoding='utf8')
    assert 'ModelControl' in summary and 'modelStatuses' in summary
    page = (WEB / 'views/ModelControl.vue').read_text(encoding='utf8')
    for item in ('真实模型开关', '测试一次', '确认调用一次', '取消', '0.01 元', '固定合成样例',
                 '上次测试', 'input_tokens', 'output_tokens', 'max_cost_micro_cny', 'onBeforeUnmount'):
        assert item in page
    assert not any(term in page for term in ('v-html', 'fetch(', 'prompt', 'api_key'))
