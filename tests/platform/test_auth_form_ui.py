"""本机首次开通和登录均使用一次原生表单提交，失败后可重试。"""
import pytest
from test_workbench_web import WEB, check_js


@pytest.mark.parametrize("name", ["SetupView", "LoginView"])
def test_keyboard_submit_and_autocomplete(name):
    view = (WEB / "views" / f"{name}.vue").read_text(encoding="utf8")
    assert 'label-position="top"' in view
    assert '@submit.prevent="submit"' in view and 'native-type="submit"' in view
    assert '@click="submit"' not in view and ':disabled="submitting"' in view
    assert 'autocomplete="username"' in view
    assert ('autocomplete="new-password"' if name == "SetupView"
            else 'autocomplete="current-password"') in view


def test_login_rejects_duplicate_submit_and_recovers_from_network_failure():
    view = (WEB / "views/LoginView.vue").read_text(encoding="utf8")
    submit = view.split("async function submit()", 1)[1].split("</script>", 1)[0]
    check_js("""
        const submitting = { value: false }, errorText = { value: '' }
        const form = { value: { username: 'owner', password: 'test' } }
        const events = []
        const emit = (...args) => events.push(args)
        let reject, count = 0
        const api = { login: () => new Promise((_, fail) => { count++; reject = fail }) }
        async function submit() """ + submit + """
        const first = submit()
        const duplicate = submit()
        assert.equal(count, 1)
        assert.ok(submitting.value)
        reject(new Error('private network details'))
        await Promise.all([first, duplicate])
        assert.equal(submitting.value, false)
        assert.ok(errorText.value && !errorText.value.includes('private'))
        assert.deepEqual(events, [])
        api.login = async () => ({ ok: false, data: { detail: '登录失败' } })
        await submit()
        assert.equal(errorText.value, '登录失败')
        api.login = async () => ({ ok: true, data: { username: 'owner' } })
        await submit()
        assert.equal(errorText.value, '')
        assert.deepEqual(events, [['logged-in', { username: 'owner' }]])
    """)
