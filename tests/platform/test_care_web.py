"""T-931 合成工单界面、权限隔离和状态动作。Node 不使用真实服务与顾客资料。"""
from test_workbench_web import WEB, check_js


def test_608_knowledge_and_customer_inputs_are_separate_and_order_scoped():
    check_js("""
        import { tabsFor, incoming, readIncoming, readArticle, draftArticle } from './care.js'
        const book={demo:true,roles:['service'],orders:[{order:'O2',sku:'B-01'}]}
        assert.deepEqual(tabsFor(book),['customer','tickets','returns'])
        assert.deepEqual(tabsFor({...book,roles:['knowledge']}),['knowledge'])
        assert.deepEqual(tabsFor({...book,roles:['safety']}),['safety'])
        assert.deepEqual(tabsFor({...book,roles:'service'}),[])
        assert.deepEqual(tabsFor({...book,demo:false}),[])
        const item=incoming()
        assert.equal(item.text,'')
        Object.assign(item,{order:'O2',sku:'B-01',text:'How do I return order O2?'})
        const read=data=>readIncoming(book,JSON.stringify(data))
        assert.deepEqual(read(item),item)
        for (const data of [{...item,order:'O1'},{...item,sku:'B-02'}, {...item,channel:'live'},
                            {...item,outcome:'real'},{...item,primary:'true'},{...item,actor:'override'}])
            assert.throws(()=>read(data))
        const article=draftArticle()
        assert.deepEqual(readArticle(JSON.stringify(article)),article)
        assert.throws(()=>readArticle(JSON.stringify({...article,status:'published'})))
        assert.throws(()=>readArticle(JSON.stringify({...article,kind:'candidate'})))
    """)


def test_609_610_unknown_is_never_dispatched_urgent_cannot_close_before_review():
    check_js("""
        import { ticketActions, permitted } from './care.js'
        const now=Date.parse('2026-12-01T12:00:00Z')
        const book={demo:true,roles:['service'],state:{switches:{emergency:false}}}
        const ticket={id:7,status:'open',urgent:false,reviewed:false}
        const opts=(m,t={},b=book)=>ticketActions(b,{...ticket,...t},m,now)
        assert.ok(opts({status:'queued'}).includes('dispatch'))
        const retry={status:'retry',next_at:'2026-12-01T12:00:01Z'}
        assert.ok(!opts(retry).includes('dispatch'))
        assert.ok(!opts({...retry,next_at:''}).includes('dispatch'))
        assert.ok(opts({...retry,next_at:'2026-12-01T12:00:00Z'}).includes('dispatch'))
        assert.ok(opts({status:'unknown'}).includes('verify'))
        for(const status of ['unknown','manual','delivered','purged'])
            assert.ok(!opts({status}).includes('dispatch'))
        assert.ok(!opts({status:'unknown'}).includes('submit_review'))
        const urgent={urgent:true,status:'review',safety_status:'pending'}
        assert.ok(!opts({status:'manual'},urgent).includes('close'))
        const safety={...book,roles:['safety']}
        assert.deepEqual(opts({status:'manual'},urgent,safety),['acknowledge'])
        assert.deepEqual(opts({status:'manual'},{...urgent,safety_status:'acknowledged'},safety),['safety_review'])
        assert.ok(opts({status:'manual'},{...urgent,safety_status:'reviewed',reviewed:true}).includes('close'))
        assert.ok(!permitted(book,'publish'))
        assert.ok(!permitted(book,'switch'))
        assert.ok(!permitted(book,'safety_review'))
        assert.ok(!permitted({...book,demo:false},'receive'))
        assert.ok(!permitted(book,'__proto__'))
    """)


def test_611_return_evidence_does_not_carry_refund_fields_across_steps():
    check_js("""
        import { returnSteps, returnData } from './care.js'
        const ticket={id:3,status:'open',returns:[]}
        assert.deepEqual(returnSteps(ticket),['request'])
        ticket.returns.push({stage:'request',qty:2})
        ticket.returns.push({stage:'receive',qty:1})
        assert.ok(returnSteps(ticket).includes('receive'))
        const fields={qty:1,amount:'19.99',evidence:'合成凭据',reason:'unknown',batch:'',supplier:''}
        const record=returnData(ticket,'receive',fields)
        assert.deepEqual(record,{...fields,id:3,stage:'receive',currency:'',amount:''})
        const refund=returnData(ticket,'refund',fields)
        assert.equal(refund.qty,null)
        assert.equal(refund.amount,'19.99')
        assert.equal(refund.currency,'USD')
        ticket.returns.push(record,refund)
        assert.ok(!returnSteps(ticket).includes('receive'))
        assert.ok(!returnSteps(ticket).includes('refund'))
        assert.deepEqual(returnSteps({...ticket,status:'closed'}),[])
    """)


def test_privacy_by_view_and_revision():
    view = (WEB / 'views/CareView.vue').read_text(encoding='utf8')
    assert all(key in view for key in ('book.shop', 'book.username', 'book.revision', 'permitted', 'busy'))
    ticket = (WEB / 'views/CareTicket.vue').read_text(encoding='utf8')
    assert all(key in ticket for key in ('citations', 'receipts', 'safety_status', 'next_at'))
    for key in ('message.text', 'message.answer', 'message.translation', 'message.attachment',
                'history.note', 'v-html', 'JSON.stringify'):
        assert key not in ticket


def test_611_anonymous_trends_and_only_verified_candidates():
    check_js("""
        import { trendRows, ticketActions } from './care.js'
        const row={month:'2026-10',sku:'A',requests:2,batch_id:1,supplier_id:3,reason:'size'}
        const book={demo:true,roles:['service'],state:{trends:[{...row,batch:'private',supplier:'private'}]}}
        assert.deepEqual(trendRows(book),[row])
        assert.deepEqual(trendRows({...book,roles:['safety']}),[])
        assert.deepEqual(trendRows({...book,demo:false}),[])
        assert.deepEqual(trendRows({...book,state:{trends:[{...row,batch_id:'batch-private'}]}}),[])
        const candidate=message=>ticketActions(book,{status:'open'},message,0).includes('candidate')
        assert.ok(!candidate({status:'manual',citations:[]}))
        assert.ok(candidate({status:'delivered',citations:[{id:1,version:1}]}))
        assert.ok(!candidate({status:'purged',citations:[{id:1,version:1}]}))
    """)


def test_609_replay_does_not_select_an_unrelated_later_ticket():
    check_js("""
        import { receivedTicket } from './care.js'
        assert.equal(receivedTicket([1,2],[{id:2},{id:1}]),null)
        assert.equal(receivedTicket([1],[{id:2},{id:1}]),2)
        assert.equal(receivedTicket([],[{id:1}]),1)
        assert.equal(receivedTicket([],[{id:1},{id:2}]),null)
    """)
    view = (WEB / 'views/CareView.vue').read_text(encoding='utf8')
    assert 'receivedTicket(' in view
    assert 'r.verified' in (WEB / 'views/CareTicket.vue').read_text(encoding='utf8')
    assert 'metrics[key]?.currency' in (WEB / 'views/CareReturns.vue').read_text(encoding='utf8')
