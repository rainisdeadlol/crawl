"""The render default is the stealthier engine.

patchright (full chromium) leaves three fewer detection tells than
headless-shell: plugins, window.chrome and the Notification permission,
measured with a local detector page on 2026-12-09. It costs ~0.9s more per
launch (1.9s vs 1.0s). The engine is not file-configurable (challenger r2
F7 removed the inert browser.engine key); the launcher signatures keep the
engine parameter for internal callers.
"""
import inspect

from crawl.adapters.browser import BrowserHolder, BrowserLauncher, render_html


def test_default_engine_is_patchright_everywhere():
    for func in (BrowserLauncher.__init__, BrowserHolder.get, render_html):
        assert inspect.signature(func).parameters["engine"].default == "patchright"
