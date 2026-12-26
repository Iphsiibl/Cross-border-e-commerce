"""FR-092 维护页的操作顺序、异常清理和同源请求。"""
from test_workbench_web import check_js


def test_562_565_566_only_expected_fields_and_csrf_on_write():
    check_js("""
        import { api } from './api.js'
        const calls = []
        globalThis.document = {cookie:'platform_csrftoken=local'}
        globalThis.fetch = async (path,init) => {
            calls.push([path,init])
            return {ok:true, status:200, text:async ()=>'{}'}
        }
        await api.maintenance()
        await api.backup()
        await api.verify('B1')
        await api.previewRestore('B1')
        await api.restore('B1','once')
        assert.deepEqual(calls.map(x=>x[0]),['/api/maintenance','/api/maintenance/backup',
            '/api/maintenance/verify','/api/maintenance/preview','/api/maintenance/restore'])
        assert.equal(calls[0][1].method,'GET')
        for (const [,init] of calls.slice(1)) {
            assert.equal(init.credentials,'same-origin')
            assert.equal(init.method,'POST')
            assert.equal(init.headers['X-CSRFToken'],'local')
        }
        assert.deepEqual(calls.slice(1).map(x=>JSON.parse(x[1].body)),[
            {},{id:'B1'},{id:'B1'},{id:'B1',token:'once',confirm:true}
        ])
    """)


SETUP = """
    import { maintenance, maintenanceState, canMaintain } from './maintenance.js'
    const ok = (data,status=200) => ({ok:true,status,data})
    const bad = (status,detail) => ({ok:false,status,data:{code:'rejected',detail}})
    const versions = {app:'A',database:'DB',spec:'V1'}
    const first = {id:'B1', time:'2026-11-10',count:2,duration_ms:50,trigger:'manual'}
    const overview = {database:'PostgreSQL', directory:'/backups',versions,
        items:[first],last_success:first,events:[]}
    const report = {id:'B1',valid:true,versions, counts:{records:2,grants:1,events:4},
        checks:[{name:'完整性',ok:true}]}
    let writes = 0, restored = 0
    const api = {
        maintenance:async()=>ok(overview),
        backup:async()=>ok(first,201),
        verify:async()=>ok(report),
        previewRestore:async()=>ok({...report,token:'one-use'}),
        restore:async(id,token)=>{
            writes++
            assert.equal(id,'B1')
            assert.equal(token,'one-use')
            return ok({previous_id:'B0',detail:'恢复完成'})
        },
    }
    const state = maintenanceState()
    const actions = maintenance(state,api,()=>restored++)
    await actions.refresh()
"""


def test_562_actions_must_be_a_list_of_permissions():
    check_js(SETUP + """
        for(const actions of ['not-maintain','maintain',{},true,null,['not-maintain']]) {
            assert.equal(canMaintain({actions}),false)
        }
    """)


def test_565_malformed_preview_credentials_cannot_authorize_a_restore():
    check_js(SETUP + """
        for (const token of [{},[],true,1,'   ']) {
            api.previewRestore=async()=>ok({...report,token})
            await actions.preview('B1')
            state.confirmed=true
            await actions.restore()
            assert.equal(writes,0)
            assert.ok(state.error && !state.preview)
        }
    """)


def test_566_invalid_previous_backup_id_never_signals_success():
    check_js(SETUP + """
        for (const previous_id of [[],{},true,1,'   ']) {
            await actions.preview('B1')
            api.restore=async()=>ok({previous_id})
            state.confirmed=true
            await actions.restore()
            assert.equal(restored,0)
            assert.ok(state.error && !state.message)
        }
    """)


def test_562_no_shop_needed_and_403_clears_all_instance_data():
    check_js(SETUP + """
        assert.ok(canMaintain({actions:['maintain','backup','restore'],shop:{}}))
        assert.ok(!canMaintain({role:'admin',actions:['read','calculate','save']}))
        assert.ok(!canMaintain(null))
        assert.equal(state.summary.database,'PostgreSQL')
        await actions.preview('B1')
        api.backup = async()=>bad(403,'sensitive')
        await actions.backup()
        assert.equal(state.summary,null)
        assert.equal(state.report,null)
        assert.ok(state.error && !state.error.includes('sensitive'))
        assert.equal(state.message,'')
    """)


def test_563_571_success_refresh_and_unconfigured_or_failed_backup():
    check_js(SETUP + """
        const next = {...first,id:'B2'}
        api.maintenance=async()=>ok({...overview,last_success:next,items:[next,first]})
        api.backup=async()=>ok(next,201)
        await actions.backup()
        assert.equal(state.summary.last_success.id,'B2')
        assert.ok(state.message)
        for (const fail of [async()=>bad(503,'备份目录不可写'), async()=>ok({},201), async()=>ok({id:[]},201),
            async()=>{throw new Error('private')}]) {
            api.backup=fail
            await actions.backup()
            assert.ok(state.error && !state.error.includes('private'))
            assert.equal(state.message,'')
        }
        assert.equal(state.summary.last_success.id,'B2')
        api.maintenance=async()=>ok({...overview,directory:''})
        await actions.refresh()
        assert.equal(state.summary.directory,'')
    """)


def test_564_565_566_verified_is_not_previewed_and_preview_requires_confirmation():
    check_js(SETUP + """
        await actions.verify('B1')
        assert.deepEqual(state.report.checks, report.checks)
        state.confirmed=true
        await actions.restore()
        assert.equal(writes,0)
        await actions.preview('B1')
        assert.equal(state.confirmed,false)
        assert.ok(!JSON.stringify(state).includes('one-use'))
        assert.deepEqual(state.report.counts, report.counts)
        await actions.restore()
        assert.equal(writes,0)
        actions.cancel()
        state.confirmed=true
        await actions.restore()
        assert.equal(writes,0)
        await actions.preview('B1')
        state.confirmed=true
        await actions.restore()
        assert.equal(writes,1)
        assert.equal(restored,1)
        assert.equal(state.summary,null)
        assert.equal(state.report,null)
    """)


def test_564_567_invalid_preview_or_failed_restore_never_reports_success():
    check_js(SETUP + """
        for (const data of [{id:'B2'},{valid:false},{token:''},{checks:[]},
            {counts:{}},{versions:{}},{versions:{...versions,app:[]}},
            {checks:[{name:{},ok:true}]},{checks:[{name:'摘要',ok:false}]}]) {
            api.previewRestore=async()=>ok({...report,token:'one-use',...data})
            await actions.preview('B1')
            assert.ok(state.error)
            assert.equal(state.report,null)
            state.confirmed=true
            await actions.restore()
            assert.equal(writes,0)
        }
        api.verify=async()=>bad(400,'备份已损坏')
        await actions.verify('B1')
        assert.match(state.error,/损坏/)
        assert.equal(state.summary.items.length,1)
        api.previewRestore=async()=>ok({...report,token:'one-use'})
        for (const fail of [async()=>bad(503,'恢复正在执行'), async()=>ok({}),
                           async()=>{throw new Error('private')}]) {
            await actions.preview('B1')
            state.confirmed=true
            api.restore=fail
            await actions.restore()
            assert.equal(state.report,null)
            assert.ok(!state.confirmed && state.error && !state.message)
            assert.equal(restored,0)
        }
    """)


def test_568_double_submit_and_late_preview_do_not_reactivate_confirmation():
    check_js(SETUP + """
        let done
        await actions.preview('B1')
        state.confirmed=true
        api.restore=()=>new Promise(resolve=>{writes++;done=resolve})
        const current=actions.restore()
        await actions.restore()
        await actions.preview('B1')
        assert.equal(writes,1)
        done(bad(503,'稍后重试'))
        await current
        assert.equal(restored,0)
        assert.equal(state.report,null)
        api.previewRestore=()=>new Promise(resolve=>{done=resolve})
        const late=actions.preview('B1')
        actions.dispose()
        done(ok({...report,token:'one-use'}))
        await late
        assert.equal(state.report,null)
        assert.equal(state.summary,null)
    """)
