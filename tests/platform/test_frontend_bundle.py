"""按页面实际使用核验 Element Plus 组件、指令及服务样式。"""
import re

from platform_helpers import PLATFORM_DIR


SRC = PLATFORM_DIR / "web" / "src"
MAIN = (SRC / "main.js").read_text(encoding="utf-8")
VIEWS = "\n".join(path.read_text(encoding="utf-8") for path in SRC.rglob("*.vue"))
IMPORT = re.compile(r"""import\s*\{([^{}]+)\}\s*from\s*['"]element-plus['"]""")


def _imports(text):
    return {name for block in IMPORT.findall(text) for name in re.findall(r"\bEl[A-Z]\w+", block)}


def _components():
    names = set(re.findall(r"<(El[A-Z]\w*)\b", VIEWS))
    for tag in re.findall(r"<el-([a-z0-9-]+)\b", VIEWS):
        names.add("El" + "".join(part.capitalize() for part in tag.split("-")))
    return names


def test_only_used_components_are_registered():
    assert ".use(ElementPlus)" not in MAIN
    assert not re.search(r"\bv-(loading|infinite-scroll|popover)\b", VIEWS), "新增指令须显式注册并检查样式"
    used = _components()
    assert used and _imports(MAIN) == used
    registered = re.findall(r"app\.use\((El[A-Z]\w*)\)", MAIN)
    assert sorted(registered) == sorted(used)


def test_styles_cover_views_and_message_services():
    assert "element-plus/dist/index.css" not in MAIN
    required = _components() | _imports(VIEWS)
    styles = set(re.findall(r"element-plus/es/components/([a-z0-9-]+)/style/css", MAIN))
    assert styles == {re.sub(r"(?<!^)([A-Z])", r"-\1", name[2:]).lower() for name in required}
