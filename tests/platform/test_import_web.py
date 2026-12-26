"""FR-095 前端契约。只在本机 Node 进程内回放合成文件和接口。"""
from test_workbench_web import WEB, check_js


def test_585_588_finance_viewer_demo_scope_and_backup_count():
    check_js("""
        import { access, isSampleShop } from './imports.js'
        assert.equal(access({roles:['viewer']}),'read')
        assert.equal(access({roles:['admin','finance']}),'write')
        for (const roles of ['finance',undefined,[],['demo'],['admin']]) {
            assert.equal(access({roles,actions:['manage']}),'')
        }
        assert.ok(isSampleShop({workspace:{kind:'demo',code:'DEMO'}},'US-01'))
        assert.ok(!isSampleShop({workspace:{kind:'business',code:'DEMO'}},'US-01'))
        assert.ok(!isSampleShop({workspace:{kind:'demo',code:'DEMO'}},'US-02'))
    """)
    workspace = (WEB / "views/WorkspaceView.vue").read_text(encoding="utf-8")
    assert "access(identity)" in workspace and "ImportView" in workspace
    maintenance = (WEB / "views/MaintenanceView.vue").read_text(encoding="utf-8")
    assert "'imports', '导入明细'" in maintenance and "report.counts[key] ?? 0" in maintenance


def test_585_588_same_origin_api_and_export_filter_binding():
    check_js("""
        import { api } from './api.js'
        globalThis.document={cookie:'platform_csrftoken=testing'}
        const calls=[]
        globalThis.fetch=async(url,init)=>{
            calls.push({url,init})
            assert.equal(init.credentials,'same-origin')
            return new Response('{}',{status:200})
        }
        const fields={shop:'US-01',sku:'A & B',source:'A',kind:'orders',version:0,status:'',
            date:'2026-11-10',order_no:'00',period:'2026-11'}
        await api.imports(fields)
        await api.importFile('export',fields)
        await api.importFile('template',{shop:'US-01',kind:'fees'})
        await api.importFile('sample',{shop:'US-01',kind:'orders',fmt:'xlsx'})
        await api.previewImport(fields)
        await api.confirmImport(fields)
        assert.deepEqual(calls.map(c=>c.url.split('?')[0]),[
            '/api/imports','/api/imports/export','/api/imports/template','/api/imports/sample',
            '/api/imports/preview','/api/imports/confirm'])
        for (const {url} of calls.slice(0,2)) {
            const params=new URLSearchParams(url.split('?')[1])
            assert.equal(params.get('sku'),'A & B')
            assert.equal(params.get('version'),'0')
            assert.ok(!params.has('status'))
        }
        for (const {init} of calls.slice(4)) {
            assert.equal(init.method,'POST')
            assert.equal(init.headers['X-CSRFToken'],'testing')
            assert.deepEqual(JSON.parse(init.body),fields)
        }
    """)


SETUP = """
    import { importState, importActions, canConfirm, errorCsv, payload, queryForExport } from './imports.js'
    const file = {name:'A.xlsx',arrayBuffer:async()=>new Uint8Array([0,1,255]).buffer}
    const form = {source:'合成样例 A',kind:'orders',period:'2026-11',sheet:'表一',file,
        mapping:[{from:'编号',to:'record_id'},{from:'其他',to:null}], units:{sales:'cents'}}
    const state=importState()
    const row={line:2,raw:{'编号':'001'},values:{record_id:'001',sales:'0.00'},status:'conflict',
        reason:'核对',errors:[],missing:[],matches:[{source:'手录',values:{order_no:'O1'}}],resolution:'link'}
    const preview={token:'signed',version:3,rows:[row],blocked:false,
        counts:{new:0,duplicate:0,incomplete:0,error:0,conflict:1}}
    const ok=(data,status=200)=>({ok:true,status,data})
    const receipt={batch_id:8,count:1,duplicates:0,version:4}
    const history={version:3,items:[],batches:[],fields:{orders:{record_id:'编号'}}}
    const calls=[]
    const api={previewImport:async p=>{calls.push(p);return ok(preview)},
        confirmImport:async p=>{calls.push(p);return ok(receipt,201)},
        imports:async params=>ok(history)}
    const identity={roles:['finance'],workspace:{kind:'demo',code:'DEMO'}}
    const actions=importActions(state,api,identity,'US-01')
"""


def test_585_file_bytes_sheet_mapping_switch_and_cancel():
    check_js(SETUP + """
        await actions.preview(form)
        assert.deepEqual(calls[0],{shop:'US-01',source:'合成样例 A',kind:'orders',period:'2026-11',
            filename:'A.xlsx',fmt:'xlsx',sheet:'表一',content:'AAH/',
            mapping:{'编号':'record_id','其他':null},units:{sales:'cents'}})
        assert.equal(state.preview.rows[0].values.sales,'0.00')
        state.links=[2]
        await actions.confirm({...form,file:{...file,arrayBuffer:async()=>new ArrayBuffer(2)}})
        assert.ok(!state.preview && !state.receipt && state.error)
        await actions.preview(form)
        actions.cancel()
        await actions.confirm(form)
        assert.equal(calls.length,2)
        assert.ok(!state.preview && !state.links.length)
        for (const name of ['a.csv','a.json']) {
            const p=await payload({...form,file:{...file,name}},'US-01')
            assert.equal(p.sheet,null)
            assert.equal(p.fmt,name.split('.')[1])
        }
        await assert.rejects(payload({...form,mapping:[...form.mapping,...form.mapping]},'US-01'))
        await assert.rejects(payload({...form,file:{...file,name:'macros.xlsm'}},'US-01'))
    """)


def test_586_requires_explicit_unique_link_and_exact_token():
    check_js(SETUP + """
        await actions.preview(form)
        assert.ok(!canConfirm(state))
        await actions.confirm(form)
        assert.equal(calls.length,1)
        state.links=[2]
        assert.ok(canConfirm(state))
        await Promise.all([actions.confirm(form),actions.confirm(form)])
        assert.deepEqual(calls[1],{...calls[0],token:'signed',links:[2],reason:''})
        assert.equal(calls.length,2)
        assert.deepEqual(state.receipt,receipt)
        assert.ok(!state.preview)
        for (const issue of [{blocked:true},{token:{}},{rows:[{...row,matches:[]}]},
                {rows:[{...row,matches:[...row.matches,...row.matches]}]},
                {rows:[{...row,resolution:''}]},{rows:[{...row,status:'error'}]}]) {
            api.previewImport=async()=>ok({...preview,...issue})
            await actions.preview(form)
            state.links=[2]
            assert.ok(!canConfirm(state))
        }
    """)


def test_585_blocked_download_neutralizes_formulas_and_preserves_lines():
    check_js(SETUP + r"""
        const text=errorCsv([{...row,status:'error',reason:'',errors:[' \t=SUM(1,2)','"未知列"']},
            {...row,line:10,reason:'@data'}])
        assert.ok(text.includes('"2"') && text.includes('"10"'))
        assert.ok(text.includes("' \t=SUM(1,2)") && text.includes("'@data"))
        assert.ok(text.includes('""未知列""'))
        assert.ok(!text.includes('001'))
    """)


def test_587_589_correction_reason_failure_retry_conflict_and_duplicate():
    check_js(SETUP + """
        row.resolution='correct'
        row.matches[0].source=form.source
        await actions.preview(form)
        state.reason='  '
        assert.ok(!canConfirm(state))
        state.reason='核对后更正 S3'
        assert.ok(canConfirm(state))
        api.confirmImport=async p=>{
            assert.equal(p.reason,state.reason)
            assert.deepEqual(p.links,[])
            return {ok:false,status:503,data:{detail:'事务中断'}}
        }
        await actions.confirm(form)
        assert.ok(!state.receipt && state.error)
        await actions.preview(form)
        state.reason='更正'
        api.confirmImport=async()=>({ok:false,status:409,data:{detail:'版本冲突'}})
        await actions.confirm(form)
        assert.ok(!state.receipt && !state.preview && state.error)
        await actions.preview(form)
        state.reason='更正'
        api.confirmImport=async()=>ok({batch_id:[]})
        await actions.confirm(form)
        assert.ok(!state.receipt && state.error)
        await actions.preview(form)
        state.reason='更正'
        api.confirmImport=async()=>ok({...receipt,count:0,duplicates:1})
        await actions.confirm(form)
        assert.equal(state.receipt.duplicates,1)
    """)


def test_588_589_history_export_pin_version_and_no_stale_results():
    check_js(SETUP + """
        const filter={sku:'A',batch_id:'',version:''}
        await actions.browse(filter)
        filter.sku='B'
        assert.deepEqual(queryForExport(state),{shop:'US-01',sku:'A',batch_id:'',version:3})
        await actions.browse({batch_id:'1'})
        assert.deepEqual(queryForExport(state),{shop:'US-01',batch_id:'1'})
        const pending=[]
        api.imports=p=>new Promise(resolve=>pending.push(resolve))
        const older=actions.browse({version:'2'})
        const newer=actions.browse({version:'1'})
        pending[1](ok({...history,version:1}))
        await newer
        pending[0](ok(history))
        await older
        assert.equal(state.history.version,1)
        api.imports=async()=>({ok:false,status:403,data:{detail:'private'}})
        await actions.browse({})
        assert.ok(!state.history && !state.preview && !state.error.includes('private'))
        const viewer=importActions(state,api,{roles:['viewer']},'US-01')
        await viewer.preview(form)
        assert.equal(calls.length,0)
    """)


def test_585_late_preview_cannot_resurrect_after_cancel_or_scope_change():
    check_js(SETUP + """
        let reply
        api.previewImport=p=>new Promise(resolve=>{reply=resolve})
        const first=actions.preview(form)
        await new Promise(resolve=>setTimeout(resolve,0))
        actions.cancel()
        reply(ok(preview))
        await first
        assert.ok(!state.preview && !state.pending)
    """)


def test_585_588_download_rights_and_revoke_existing_preview():
    check_js(SETUP + """
        const files=[]
        const save=(blob,name)=>files.push(name)
        api.importFile=async(kind,params)=>{
            calls.push([kind,params])
            return ok(new Blob(['contents']))
        }
        const viewer=importActions(state,api,{roles:['viewer']},'US-01')
        await viewer.browse({})
        await viewer.download('export','','',save)
        const other=importActions(state,api,identity,'US-02')
        await other.download('sample','orders','json',save)
        assert.equal(calls.length,0)
        await actions.browse({version:'3'})
        await actions.download('export','','',save)
        assert.deepEqual(calls,[['export',{shop:'US-01',version:3}]])
        assert.deepEqual(files,['records.csv'])
        await actions.preview(form)
        api.importFile=async()=>({ok:false,status:403,data:{detail:'secret'}})
        await actions.download('template','orders','',save)
        assert.ok(!state.history && !state.preview && !state.error.includes('secret'))
        assert.deepEqual(files,['records.csv'])
    """)


def test_586_589_inconsistent_resolution_and_receipt_do_not_enable_or_report_success():
    check_js(SETUP + """
        for (const invalid of [{...row,resolution:'correct'},{...row,values:null}]) {
            api.previewImport=async()=>ok({...preview,rows:[invalid]})
            await actions.preview(form)
            state.links=[2]
            state.reason='更正'
            assert.ok(!canConfirm(state))
        }
        api.previewImport=async()=>ok(preview)
        await actions.preview(form)
        state.links=[2]
        api.confirmImport=async()=>ok({...receipt,count:0,duplicates:0})
        await actions.confirm(form)
        assert.ok(!state.receipt && state.error)
    """)


def test_585_588_hidden_file_not_reused_after_history_new_or_revocation():
    check_js(SETUP + """
        const draft=state.form
        for (const exit of ['browse','start','deny']) {
            Object.assign(draft,form)
            await actions.preview(draft)
            state.links=[2]
            state.reason='旧原因'
            assert.ok(canConfirm(state))
            if (exit==='deny') {
                api.importFile=async()=>({ok:false,status:403})
                await actions.download('template','orders','',()=>assert.fail())
                assert.ok(state.error && !state.history)
            } else {
                await actions[exit]()
            }
            assert.equal(draft.file,null)
            assert.equal(draft.sheet,'')
            assert.deepEqual(draft.mapping,[])
            assert.deepEqual(draft.units,{})
            assert.ok(!state.preview && !state.links.length && !state.reason)
            const before=calls.length
            await actions.start()
            await actions.preview(draft)
            assert.equal(calls.length,before)
            assert.match(state.error,/文件/)
        }
    """)
    view = (WEB / "views/ImportView.vue").read_text(encoding="utf-8")
    assert "const form = state.form" in view and "actions.start()" in view
    assert "actions.browse(query)" in view
