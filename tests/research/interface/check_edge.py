"""本机可选复验。安装 Playwright 和 Edge 后在仓库根目录运行此脚本。"""
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from research.interface.web import ResearchWebServer
from interface_support import KEYWORD, run_cli


def check(page, server):
    page.goto(server.url)
    errors = []
    for index, scenario in enumerate(("default", "category_failure", "trend_down")):
        page.select_option("#scenario", scenario)
        page.fill("#keyword", KEYWORD)
        page.click("#send")
        page.wait_for_selector('.stage[data-status="运行中"]')
        if page.text_content("#report") or page.text_content("#notice"):
            errors.append((scenario, "stale report or notice"))
        assert page.locator("#chat .message").count() == index * 2 + 1
        page.wait_for_selector("#send:enabled")
        cli = run_cli(KEYWORD + "\n", argv=["--scenario", scenario])
        assert page.text_content("#report").strip() == cli.report_text().strip()
        if "未接入" not in page.text_content("#notice"):
            errors.append((scenario, "missing routing notice"))
        width = page.evaluate("document.body.scrollWidth")
        if width > page.viewport_size["width"]:
            errors.append((scenario, width))
    page.reload()
    if page.input_value("#scenario") != "trend_down" or "未接入" not in page.text_content("#notice"):
        errors.append("refresh")
    assert page.locator(".stage-status", has_text="跳过").count() == 7
    print(page.viewport_size, errors)
    assert not errors


if __name__ == "__main__":
    server = ResearchWebServer(stage_delay_seconds=0.15)
    server.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            for width in (390, 1280):
                check(browser.new_page(viewport={"width": width, "height": 844}), server)
            browser.close()
    finally:
        server.stop()
