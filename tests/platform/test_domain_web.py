"""岗位入口和受保护业务命令。"""
from test_workbench_web import WEB, check_js


def test_scoped_domains_and_revoked_access():
    check_js("""
        import { api } from './api.js'
        import { transact } from './domains.js'
        globalThis.document = {cookie:'platform_csrftoken=local'}
        const calls=[]
        globalThis.fetch=async (path,init)=>{
            calls.push([path,init])
            return {ok:false,status:403,text:async()=>JSON.stringify({detail:'撤销'})}
        }
        await api.duties()
        await api.assign({roles:[]})
        await api.domainOptions('US-01')
        await api.book('supply','US-01')
        const view={book:{revision:4,shop:'US-01',actor:'a'},busy:false}
        await transact(view,api,'supply','plan',{id:'P'},'key1')
        assert.deepEqual(calls.map(([p])=>p),['/api/duties','/api/duties','/api/domain-options?shop=US-01',
            '/api/domains/supply?shop=US-01','/api/domains/supply'])
        const init=calls[4][1]
        assert.equal(init.headers['X-CSRFToken'],'local')
        assert.deepEqual(JSON.parse(init.body),{shop:'US-01',revision:4,key:'key1',action:'plan',data:{id:'P'}})
        assert.equal(view.book,null)
        assert.equal(view.error,'撤销')
        assert.equal(view.busy,false)
    """)
    view = (WEB / "views/WorkspaceView.vue").read_text(encoding="utf-8")
    assert "DutyView" in view and "DomainView" in view and "DomainLinks" in view


def test_campaign_and_market_navigation_includes_quality_and_local_alerts():
    check_js("""
        import { api } from './api.js'
        const calls=[]
        globalThis.fetch=async path=>{
            calls.push(path)
            return {ok:true,status:200,text:async()=>'{}'}
        }
        await api.domainNotices()
        await api.book('market','US-01')
        await api.book('campaigns','US-01')
        assert.deepEqual(calls,['/api/domain-notices','/api/domains/market?shop=US-01','/api/domains/campaigns?shop=US-01'])
    """)
    quality = (WEB / "views/QualityView.vue").read_text(encoding="utf-8")
    assert "DomainLinks" in quality and "market-quality" in quality
