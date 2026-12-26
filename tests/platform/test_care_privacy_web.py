from test_workbench_web import WEB, check_js


def test_audit_view_forgets_private_content_on_following_action_and_denial():
    check_js("""
        import { transact } from './domains.js'
        const view={busy:false,book:{shop:'US-01',revision:1}}
        const result={ok:true,data:{shop:'US-01',revision:2,private:{messages:[{data:{text:'PRIVATE'}}]}}}
        await transact(view,{act:async()=>result},'care','inspect_care',{},'inspect')
        assert.equal(view.book.private.messages[0].data.text,'PRIVATE')
        let before
        await transact(view,{act:async()=>{
          before=!!view.book.private
          return {ok:false,status:400,data:{detail:'需要确认'}}
        }},'care','purge',{},'purge')
        assert.equal(before,false)
        assert.equal(view.book.private,undefined)
    """)
    doc = (WEB / "views/CarePrivacy.vue").read_text(encoding="utf8")
    assert "v-html" not in doc and "localStorage" not in doc
    assert "inspect_care" in doc and "private_copy" in doc
    parent = (WEB / "views/DomainView.vue").read_text(encoding="utf8")
    assert "care_admin" in parent and "CarePrivacy" in parent
