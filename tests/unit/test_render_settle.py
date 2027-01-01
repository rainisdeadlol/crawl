"""The render settle is bounded and DOM-quiet driven, not a blind sleep."""
import asyncio

from crawl.adapters import browser


class FakeCDP:
    async def send(self, method, params):
        return None


class FakePage:
    def __init__(self, calls):
        self.calls = calls

    async def goto(self, url, timeout=None, wait_until=None):
        self.calls.append(("goto", wait_until))

    async def evaluate(self, script, *args):
        self.calls.append(("evaluate", script))

    async def wait_for_timeout(self, ms):
        self.calls.append(("wait_for_timeout", ms))

    async def content(self):
        return "<html>settled</html>"


class FakeContext:
    def __init__(self, page, calls):
        self.page, self.calls = page, calls

    async def add_init_script(self, script):
        self.calls.append(("context.add_init_script",))

    async def route(self, pattern, handler):
        self.calls.append(("context.route",))

    async def new_page(self):
        return self.page

    async def new_cdp_session(self, page):
        return FakeCDP()

    async def close(self):
        self.calls.append(("context.close",))


class FakeLauncher:
    def __init__(self, context):
        self.context = context

    async def new_context(self):
        return self.context


def test_settle_waits_on_the_dom_not_a_fixed_sleep(monkeypatch):
    monkeypatch.setattr(browser.net, "is_public_url", lambda url: True)
    calls: list[tuple] = []
    launcher = FakeLauncher(FakeContext(FakePage(calls), calls))

    html = asyncio.run(browser.render_html("https://example.com", launcher=launcher))

    assert html == "<html>settled</html>"
    assert ("goto", "domcontentloaded") in calls
    assert any(call[0] == "evaluate" for call in calls)
    assert not any(call[0] == "wait_for_timeout" for call in calls)
