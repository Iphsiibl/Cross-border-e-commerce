"""首次开通业务区应显式提供配置，不能把店铺值带入演示区。"""
from test_workbench_web import WEB, check_js


def test_setup_sends_only_explicit_business_values():
    check_js("""
        import { businessFields, setupPayload } from './setup.js'
        const values = {code:'LOCAL', display_name:'工作区', shop_code:'SHOP', site:'US',
                        timezone:'America/New_York', currency:'USD', source_label:'本地录入'}
        const form = {username:'owner',password:'local',passwordConfirm:'never',
                      workspaceKind:'business',manual:true,values:{...values,site:' US ',unknown:'discard'}}
        const base = {username:'owner',password:'local',workspace_kind:'business'}
        assert.deepEqual(Object.keys(businessFields).sort(),Object.keys(values).sort())
        assert.deepEqual(setupPayload(form),{...base,workspace_values:values})
        assert.deepEqual(setupPayload({...form,manual:false}),base)
        assert.deepEqual(setupPayload({...form,workspaceKind:'demo'}),{...base,workspace_kind:'demo'})
        for (const key of Object.keys(values)) {
            assert.throws(()=>setupPayload({...form,values:{...values,[key]:'  '}}),/请填写/)
        }
    """)
    view = (WEB / "views/SetupView.vue").read_text(encoding="utf8")
    assert "setupPayload(" in view and "businessFields" in view
    assert "使用本机部署配置" in view and "手动填写" in view
    assert "localStorage" not in view and "sessionStorage" not in view
