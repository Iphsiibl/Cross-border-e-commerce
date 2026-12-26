"""工作台导航、空态、登录恢复和本机布局约束。"""
from test_workbench_web import WEB, check_js


def test_brand_in_tab_and_shared_header():
    title = (WEB.parent / "index.html").read_text(encoding="utf8")
    brand = (WEB / "views/ProductBrand.vue").read_text(encoding="utf8")
    assert "<title>博志舸" in title
    assert "博志舸" in brand and "Bozhige" in brand
    for page in ("App.vue", "views/WorkspaceView.vue"):
        assert "<ProductBrand" in (WEB / page).read_text(encoding="utf8")


def test_navigation_tracks_the_active_panel_and_shop_domain():
    check_js("""
        import { activeSection } from './workbench.js'
        assert.equal(activeSection(false), 'home')
        assert.equal(activeSection({mode:'domain',id:'care'}), 'care')
        assert.equal(activeSection({mode:'sync',id:'center'}), 'sync')
        assert.equal(activeSection({mode:'detail',id:'15'}), 'history')
        assert.equal(activeSection({mode:'quality',id:7}), 'quality')
    """)


def test_workspace_accessible_navigation_and_single_entry():
    view = (WEB / "views/WorkspaceView.vue").read_text(encoding="utf-8")
    assert 'aria-controls="workspace-menu"' in view
    assert ':aria-expanded=' in view and '@keydown.esc' in view and 'aria-current' in view
    assert view.count('>手工录入</el-button>') == 1
    assert 'v-if="canEnter"' in view and 'v-if="canOperate(identity)"' in view
    assert 'role="status"' in view and 'aria-label="店铺"' in view
    assert 'class="empty"' in view and 'state.board[key].length' in view


def test_bootstrap_has_recoverable_error_and_keyboard_focus():
    app = (WEB / 'App.vue').read_text(encoding='utf8')
    assert 'catch' in app and '@click="bootstrap"' in app and 'role="alert"' in app
    css = (WEB / 'styles.css').read_text(encoding='utf8')
    assert ':focus-visible' in css and 'prefers-reduced-motion' in css
    assert 'https://' not in css and 'http://' not in css


def test_mobile_navigation_keeps_safety_queue_visible():
    shell = (WEB / 'views/WorkspaceView.vue').read_text(encoding='utf8')
    links = (WEB / 'views/DomainLinks.vue').read_text(encoding='utf8')
    assert 'class="urgent-queue"' in links and '紧急工单待接收' in links
    assert ':not(.urgent-queue)' in shell
    assert 'campaigns:' in (WEB / 'views/UiIcon.vue').read_text(encoding='utf8')
