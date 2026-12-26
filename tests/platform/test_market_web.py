"""FR-099 两个本地业务页。使用 Node 内存文件和模拟权限，不访问站点或广告账户。"""
from test_workbench_web import WEB, check_js


def test_604_605_explicit_demo_file_and_stale_read():
    check_js("""
        import { decode, sampleFor, can, readLocal } from './market.js'
        const book={roles:['operator'],demo:true,sample:{full:{keyword:'猫',market:'US'}}}
        const full=sampleFor(book,'full')
        full.keyword='犬'
        assert.equal(book.sample.full.keyword,'猫')
        assert.equal(sampleFor({...book,demo:false},'full'),null)
        assert.equal(sampleFor(book,'toString'),null)
        assert.ok(can(book,'operator'))
        assert.ok(!can({roles:'operator'},'operator'))
        const shape={site:'',interval:1,terms:false,fields:['']}
        assert.deepEqual(decode(shape,JSON.stringify(shape)),shape)
        for (const bad of [{...shape,action:'decide'},{...shape,interval:0.1},
                           {...shape,terms:'false'},{...shape,fields:[{}]},{}])
            assert.throws(()=>decode(shape,JSON.stringify(bad)))
        const r=readLocal()
        let finish
        const old=r.load({text:()=>new Promise(f=>finish=f)})
        const latest=r.load({text:async()=>'current'})
        finish('stale')
        assert.deepEqual(await Promise.all([old,latest]),[null,'current'])
        const switched=r.load({text:()=>new Promise(f=>finish=f)})
        r.clear()
        finish('old-shop')
        assert.equal(await switched,null)
    """)


def test_606_preserve_raw_strings_and_do_not_join_other_skus():
    check_js("""
        import { newReport, readReport, references } from './campaign.js'
        const source=newReport('US-01')
        const row=source.rows[0]
        assert.equal(row.shop,'US-01')
        row.spend='10.23000'
        row.window=7
        row.total_sales=null
        const read=()=>readReport('US-01', JSON.stringify(source))
        assert.equal(read().rows[0].spend,'10.23000')
        assert.equal(read().rows[0].total_sales,null)
        row.window=null
        assert.equal(read().rows[0].window,null)
        row.spend=1.2
        assert.throws(read)
        row.spend='10'
        row.shop='US-02'
        assert.throws(read)
        const links={profits:[{sku:'A',currency:'USD'},{sku:'B',currency:'USD'},{sku:'A',currency:'EUR'}],
                     inventory:[{sku:'A'},{sku:'C'}]}
        assert.deepEqual(references(links,{sku:'A',currency:'USD'}),
                        {profits:[links.profits[0]],inventory:[links.inventory[0]]})
        assert.deepEqual(references(links,{sku:''}),{profits:[],inventory:[]})
    """)


def test_607_approval_and_experiment_gate():
    check_js("""
        import { mayDecide, mayRecord } from './campaign.js'
        const proposal={id:1,actor:'A',username:'O',status:'pending'}
        const book={actor:'B',username:'P',roles:['ads_lead'],state:{}}
        assert.ok(mayDecide(book,proposal))
        for(const who of ['A','O']) for(const key of ['actor','username'])
            assert.ok(!mayDecide({...book,[key]:who},proposal))
        assert.ok(!mayDecide({...book,roles:['operator']},proposal))
        const operator={...book,roles:['operator']}
        assert.ok(!mayRecord(operator,proposal))
        proposal.status='approved'
        assert.ok(!mayDecide(book,proposal))
        assert.ok(!mayRecord(book,proposal))
        assert.ok(mayRecord(operator,proposal))
        assert.ok(!mayRecord({...operator,state:{experiments:[{proposal_id:1}]}},proposal))
    """)


def test_604_607_operable_forms_and_scope_reset():
    market = (WEB / "views/MarketView.vue").read_text(encoding="utf8")
    campaigns = (WEB / "views/CampaignView.vue").read_text(encoding="utf8")
    for view in (market, campaigns):
        assert 'book.revision' in view and 'book.username' in view and 'book.shop' in view
        assert 'busy' in view and 'v-html' not in view
    assert 'id="market-quality"' in market
    assert 'scrollIntoView' in market
    assert 'mayDecide' in campaigns and 'mayRecord' in campaigns


def test_604_selective_custom_inputs_and_no_demo_in_business():
    check_js("""
        import { readProject, projectPayload, blankProject, datasetRow } from './marketResearch.js'
        const form=blankProject()
        const demo={demo:true,roles:['operator']}
        form.dataset={keywords:['word'],expenses:{price:'40.000'}}
        const read = readProject(JSON.stringify(form))
        assert.deepEqual(projectPayload(demo,read),form)
        const raw = datasetRow('competitors')
        raw.review_count=0
        form.dataset.competitors=[raw]
        assert.equal(projectPayload(demo,form).dataset.competitors[0].review_count,0)
        assert.throws(()=>readProject(JSON.stringify({...form,actor:'someone'})))
        assert.throws(()=>readProject(JSON.stringify({...form,dataset:{ads:[]}})))
        assert.throws(()=>readProject(JSON.stringify({...form,market:'CA'})))
        form.scenario='full'
        assert.ok(!Object.hasOwn(projectPayload(demo,form),'dataset'))
        assert.throws(()=>projectPayload({...demo,demo:false},form))
        assert.throws(()=>projectPayload({...demo,roles:[]},form))
    """)


def test_605_missing_source_fields_are_not_autofilled():
    check_js("""
        import { readCollect, productRows, eligibleChoices } from './marketResearch.js'
        const data={market:'US',method:'file',site:'demo.example',keyword:'word',observed:'2026-10-12',
                    origin:'A',url:'https://demo.example/a',rating:'',reason:'',
                    responses:[{status:200,body:'[{"price":"24"}]'}]}
        assert.deepEqual(readCollect(JSON.stringify(data)),data)
        assert.deepEqual(productRows(data.responses[0].body),[{price:'24'}])
        assert.equal(productRows('<script>1</script>'),null)
        assert.throws(()=>readCollect(JSON.stringify({...data,actor:'extra'})))
        const records=[{id:1,pending:true},{id:2,pending:false},{id:3,pending:false}]
        assert.deepEqual(eligibleChoices(records,{refs:[1,2]}),[records[1]])
    """)
