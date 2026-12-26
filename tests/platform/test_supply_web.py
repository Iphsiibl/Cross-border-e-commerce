"""T-911 供应链输入、角色和状态展示。"""
from test_workbench_web import WEB, check_js


def test_601_import_is_explicit_scoped_and_non_destructive():
    check_js("""
        import { inputFor, readInput, fileReader } from './supply.js'
        const book = {shop:'US-01', demo:true, roles:['planner'], warehouses:['CN','FBA']}
        const plan = inputFor('plan',book)
        assert.deepEqual(Object.keys(plan.stock), ['CN','FBA'])
        assert.equal(plan.rule.season,'')
        assert.equal(plan.erp,null)
        plan.rule.unit_cost='12.3000'
        plan.stock.CN.available=42
        const read = data => readInput('plan',book,JSON.stringify(data))
        assert.deepEqual(read(plan),plan)
        assert.throws(()=>read({...plan,shop:'other'}))
        assert.throws(()=>read({...plan,stock:{CN:plan.stock.CN}}))
        assert.throws(()=>read({...plan,stock:{...plan.stock,other:{}}}))
        assert.throws(()=>read({...plan,sales:[{window_days:30}]}))
        assert.throws(()=>read({...plan,rule:{...plan.rule,unit_cost:12.3}}))
        assert.throws(()=>readInput('plan',book,'{'))
        const quotes = inputFor('quotes',book)
        assert.equal(quotes.weights.price,null)
        assert.equal(quotes.quotes[0].price_score,null)
        assert.throws(()=>readInput('quotes',book,JSON.stringify({...quotes,plan_id:7}),3))
        const preview = fileReader()
        let first, second
        const pending = preview.load({text:()=>new Promise(r=>first=r)})
        const newer = preview.load({text:()=>new Promise(r=>second=r)})
        second('new')
        assert.equal(await newer,'new')
        first('stale')
        assert.equal(await pending,null)
        const switched = preview.load({text:()=>new Promise(r=>first=r)})
        preview.clear()
        first('prior shop')
        assert.equal(await switched,null)
    """)


def test_602_identity_checks_node_order_and_unknown_result():
    check_js("""
        import { actions } from './supply.js'
        const book={actor:'A',username:'B',roles:['buyer','manager','controller'],demo:true}
        const po={status:'pending',initiator:'C',initiator_username:'D',
                  next_node:'manager',events:[]}
        const allowed=(a,b=book,p=po)=>actions(b,p).includes(a)
        assert.ok(allowed('approve') && allowed('reject'))
        for (const who of ['C','D']) {
            assert.ok(!allowed('approve',{...book,username:who}))
            assert.ok(!allowed('approve',{...book,actor:who}))
        }
        assert.ok(!allowed('approve',{...book,roles:['controller']}))
        assert.ok(!allowed('approve',{...book,roles:'manager'}))
        assert.ok(!allowed('approve',book,{...po,events:[{action:'approve',username:'A',actor:'M'}]}))
        assert.ok(allowed('approve',book,{...po,revision:2,
            events:[{action:'approve',username:'A',actor:'M',revision:1}]}))
        assert.ok(!allowed('execute'))
        for (const status of ['draft','rejected','failed','checking','closed','confirmed']) {
            assert.ok(!allowed('execute',book,{...po,status}))
        }
        assert.ok(allowed('execute',book,{...po,status:'approved'}))
        assert.deepEqual(actions(book,{...po,status:'checking'}),['verify'])
        assert.deepEqual(actions({...book,roles:[]},po),[])
    """)


def test_603_only_completed_demo_can_be_closed():
    check_js("""
        import { actions, receiptData } from './supply.js'
        const book={roles:['planner'],actor:'A',username:'B',demo:true}
        const po={id:3,status:'confirmed',qty:100,shipped:100,received:60,
                  inspected:55,stocked:55,outstanding:40,pending:5}
        assert.ok(!actions(book,po).includes('close'))
        const done={...po,received:100,inspected:100,stocked:100,outstanding:0,pending:0}
        assert.ok(actions(book,done).includes('close'))
        assert.ok(!actions({...book,demo:false},done).includes('close'))
        assert.ok(!actions(book,{...done,status:'closed'}).length)
        const fields={shipment:'S',reason:'包装破损',evidence:'R1',qty:60,eta:'2026-09-20'}
        assert.deepEqual(receiptData('receive',po,fields),{id:3,shipment:'S',qty:60,evidence:'R1'})
        assert.deepEqual(receiptData('exception',po,fields),
            {id:3,shipment:'S',reason:'包装破损',evidence:'R1'})
        assert.throws(()=>receiptData('close',done,fields))
        assert.deepEqual(receiptData('close',done,{...fields,confirm:true}),
            {id:3,reason:'包装破损',confirm:true})
    """)


def test_supply_views_expose_manual_review_and_ledger():
    views = WEB / 'views'
    page = (views / 'SupplyView.vue').read_text(encoding='utf8')
    assert all(value in page for value in ('book.revision', 'book.username', 'book.shop', 'busy'))
    form = (views / 'SupplyInput.vue').read_text(encoding='utf8')
    assert all(value in form for value in ('book.demo', 'plan100', 'readInput', 'onBeforeUnmount'))
    plan = (views / 'SupplyPlan.vue').read_text(encoding='utf8')
    assert all(value in plan for value in (
        'effective_transit', 'daily_avg', 'net_gap', 'target_stock', 'stop_reason',
        'quantity_sug_purchase', 'quote.eligible', 'quote.reasons', 'review_plan',
    ))
    purchase = (views / 'SupplyPurchase.vue').read_text(encoding='utf8')
    assert all(value in purchase for value in (
        'policy_version', 'next_node', 'receipt', 'outstanding', 'pending', 'events',
        '按原键', 'evidence', 'confirm', 'receiptData',
    ))
