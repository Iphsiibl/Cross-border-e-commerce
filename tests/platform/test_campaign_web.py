"""FR-099 离线广告组件。使用服务端真实样例和 Vue 服务端渲染，不发起请求。"""
import json

import pytest

from campaigns import analysis
from test_workbench_web import WEB, check_js


def test_606_607_forms_and_scope_boundaries():
    page = (WEB / "views/CampaignView.vue").read_text(encoding="utf8")
    assert all(k in page for k in ("book.shop", "book.username", "book.actor", "book.roles",
                                   "book.revision", "mayDecide", "mayRecord", "busy"))
    code = "\n".join(p.read_text(encoding="utf8") for p in (WEB / "views").glob("Campaign*.vue"))
    assert "v-html" not in code and "fetch(" not in code
    for key in ("readReport", "newRow", "MarketInput", "linked_report", "linked_propose", "references",
                "stop_acos", "rollback", "interference", "promotion", "negative_keyword", "comparison"):
        assert key in code


def test_606_scope_and_607_switching_identity():
    check_js("""
        import {readReport, references, mayDecide, mayRecord} from './campaign.js'
        const input = """ + json.dumps(analysis.sample()["report"]) + """
        assert.deepEqual(readReport('US-01',JSON.stringify(input)),input)
        assert.throws(()=>readReport('other',JSON.stringify(input)))
        input.rows[1].spend = 1.25
        assert.throws(()=>readReport('US-01',JSON.stringify(input)))
        const g = {sku:'A-01',currency:'USD'}
        const links = {profits:[{...g,period:'2026-11'}],inventory:[{...g,as_of:'2026-11-30'}]}
        assert.deepEqual(references(links,g,input),{profits:[],inventory:[]})
        input.end='2026-11-30'
        assert.deepEqual(references(links,g,input),links)
        const book = {roles:['ads_lead','operator'],username:'A',actor:'B',state:{}}
        const p = {id:1,status:'pending',username:'C',actor:'D'}
        assert.ok(mayDecide(book,p))
        for (const who of ['C','D']) {
            assert.ok(!mayDecide({...book,actor:who},p))
            assert.ok(!mayDecide({...book,username:who},p))
        }
        p.status='approved'
        assert.ok(mayRecord(book,p))
        book.state.experiments=[{proposal_id:p.id}]
        assert.ok(!mayRecord(book,p))
    """)


def test_vue_renders_real_groups_exclusions_and_decision_permissions():
    if not (WEB.parent / "node_modules/vue").exists():
        pytest.skip("安装锁定的前端依赖后运行 Vue 组件测试")
    op = dict(shop="US-01", site="US", timezone="America/Los_Angeles", actor="甲", username="运营",
              roles=["operator"], time="2026-12-26T13:00:00+08:00", demo=True)
    report = analysis.sample()["report"]
    report["rows"].append(dict(report["rows"][0], window=None, term="<script>"))
    state = {}
    analysis.apply(state, "report", report, op)
    analysis.apply(state, "propose", analysis.sample()["propose"], op)
    book = dict(op, revision=2, events=[], state=state, sample=analysis.sample())
    pending = json.dumps(book)
    lead = dict(op, actor="乙", username="审批员", roles=["ads_lead"])
    analysis.apply(state, "decide", analysis.sample()["decide"], lead)
    analysis.apply(state, "report", analysis.sample()["after"], op)
    analysis.apply(state, "record", analysis.sample()["record"], op)
    check_js("""
        import {registerHooks} from 'node:module'
        import {readFileSync} from 'node:fs'
        import {parse,compileScript} from 'vue/compiler-sfc'
        import {h} from 'vue'
        import {renderToString} from 'vue/server-renderer'
        registerHooks({
          resolve(name,ctx,next) {
            return next(['../market','../campaign'].includes(name) ? name+'.js' : name,ctx)
          },
          load(url,ctx,next) {
            if (!url.endsWith('.vue')) return next(url,ctx)
            const {descriptor}=parse(readFileSync(new URL(url),'utf8'),{filename:url})
            const script = compileScript(descriptor,{id:'test',inlineTemplate:true})
            return {format:'module',source:script.content,shortCircuit:true}
          }
        })
        const {default:Page}=await import('./views/CampaignView.vue')
        const book = """ + pending + """
        const render = () => renderToString(h(Page,{book}))
        let html = await render()
        for (const label of ['16.00%','15.00%','错误','阅读桌灯','提交建议','载入基准样例',
                               book.state.reports[0].blocked[0].reason]) assert.ok(html.includes(label),label)
        assert.ok(!html.includes('<script>') && !html.includes('批准建议'))
        book.roles=['ads_lead']
        book.username='审批员'
        assert.ok(!(await render()).includes('批准建议'))
        book.actor='乙'
        html=await render()
        assert.ok(html.includes('批准建议') && !html.includes('载入基准样例'))
        book.state = """ + json.dumps(state) + """
        html=await render()
        for (const label of ['已复盘','已达到停止线','30.00%','不可归因','人工恢复原竞价','同期促销',
                              book.state.experiments[0].note]) assert.ok(html.includes(label),label)
        assert.ok(!html.includes('批准建议') && !html.includes('保存复盘'))
    """)
