"""Sprint D: micro-stage sweep of the /crawl hot path.

Measures, per stage, the per-call cost of the small overheads nobody
profiles. All numbers are medians of direct timings (µs unless stated);
no crawl/ source is modified. One cProfile run of a single crawl ranks
the top-20 non-trafilatura-core items.

    .venv/bin/python bench/arsenal_micro_d.py
"""
from __future__ import annotations

import asyncio
import cProfile
import json
import os
import pstats
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bench.perf import LARGE, _Handler  # noqa: E402
from crawl import appconfig  # noqa: E402
from crawl._internal.url import normalize  # noqa: E402
from crawl.adapters.extract import TrafilaturaExtractPort  # noqa: E402
from crawl.net import is_public_host, is_public_url  # noqa: E402
from crawl.schema import CrawlRequest  # noqa: E402

RESULTS = Path(__file__).parent / "results" / "arsenal_micro_d.json"

SAMPLE_URLS = [
    "https://www.example.com/very/deeply/nested/path/segment/with/a/slug?q=1&tag=two#frag",
    "https://EXAMPLE.com/a%2Fb/C%2fd.html?Q=%7Ex%2fy&q=1",
    "http://news.example.com/article/1234567890?output=1&ref=frontpage",
    "https://shop.example.com/category/electronics?q=laptop&sort=price%20asc",
    "https://www.example.com/./to/../resolve/segments/",
    "https://www.example.com:443/default-port",
]


def med(fn, reps=200, warmup=20, *args, **kwargs):
    for _ in range(warmup):
        fn(*args, **kwargs)
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter_ns()
        fn(*args, **kwargs)
        ts.append(time.perf_counter_ns() - t0)
    ts.sort()
    return ts[len(ts) // 2] / 1000.0


def stage_cli_config():
    import argparse

    parser = argparse.ArgumentParser(prog="crawl")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--worker-mode", choices=["fresh", "persistent"], default="persistent")
    parser.add_argument("--cache-mode", choices=["bypass", "read_write", "hit_only", "miss_only"], default="read_write")
    parser.add_argument("--deadline", type=float, default=45.0)
    parser.add_argument("--mode", choices=["full", "content", "structured", "metadata", "changes", "digest"], default="full")
    parser.add_argument("--enhanced", action="store_true")
    parser.add_argument("--engine", choices=["auto", "ours", "rs", "hybrid"], default="auto")
    parser.add_argument("urls", nargs="+")

    argv = ["crawl", "https://www.example.com/a/b", "https://www.example.com/c/d",
            "--workers", "4", "--worker-mode", "persistent", "--cache-mode", "read_write",
            "--deadline", "45", "--mode", "full", "--enhanced", "--engine", "auto"][1:]
    parse = med(parser.parse_args, 500, 50, argv)

    nofile = med(appconfig.load, 200, 20, None)

    tmp = Path("a scratch dir")
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "crawl.toml").write_text("[crawl]\ndeadline_s = 60\n")
    cwd = os.getcwd()
    os.chdir(tmp)
    try:
        withfile = med(appconfig.load, 200, 20, None)
    finally:
        os.chdir(cwd)

    env_flag = med(lambda: appconfig.env_flag("CRAWL_X_NOPE", False), 5000, 500)
    env_get = med(lambda: os.environ.get("CRAWL_X_NOPE"), 5000, 500)

    # the per-record env budget is ~6 os.environ.get calls
    env_six = med(
        lambda: (
            os.environ.get("CRAWL_ENGINE"),
            os.environ.get("CRAWL_TREE_EXTRACT"),
            os.environ.get("CRAWL_NO_MARKDOWN"),
            os.environ.get("CRAWL_DISABLE_GC"),
            os.environ.get("CRAWL_RS_TRAF"),
            os.environ.get("CRAWL_RS_STEAL"),
        ),
        5000, 500,
    )
    return {
        "argparse_parse_args_9args": parse,
        "appconfig_load_no_file": nofile,
        "appconfig_load_with_toml": withfile,
        "env_flag_call": env_flag,
        "env_get_call": env_get,
        "env_get_x6_per_record": env_six,
    }


def stage_url_norm():
    norm = med(normalize, 1000, 100, SAMPLE_URLS[0])
    norm_all = med(lambda: [normalize(u) for u in SAMPLE_URLS], 300, 30)

    pub = med(lambda: is_public_host("www.example.com", resolve=False), 1000, 100)
    pub_url = med(lambda: is_public_url("https://www.example.com/a"), 1000, 100)

    from crawl.adapters.discovery import SitemapDiscoveryPort

    disc = SitemapDiscoveryPort(max_urls=5)
    allowed = med(lambda: disc.allowed(SAMPLE_URLS[0]), 2000, 200)
    disc._remember_robots("https://www.example.com/robots.txt", "User-agent: *\nDisallow: /private/\n")
    allowed_rules = med(lambda: disc.allowed("https://www.example.com/a/b"), 2000, 200)

    def make_req():
        return CrawlRequest(schema_version=1, url="https://www.example.com/a", request_id="x1",
                            cache_mode="bypass", allow_local_fixture=True)

    req_ctor = med(make_req, 500, 50)
    return {
        "normalize_single_url": norm,
        "normalize_6_urls": norm_all,
        "is_public_host_resolve_false": pub,
        "is_public_url": pub_url,
        "discovery_allowed_no_rules": allowed,
        "discovery_allowed_with_rules": allowed_rules,
        "crawlrequest_ctor": req_ctor,
    }


def stage_dns():
    import socket

    from crawl import net

    cache = {"www.example.com": (time.monotonic() + 300.0, ("203.0.113.10", "203.0.113.11"))}

    hit = med(lambda: net._lookup("www.example.com", cache), 10000, 1000)

    def _lookup_notuple(host, cache):
        if cache is not None:
            entry = cache.get(host)
            if entry is not None:
                expires_at, addresses = entry
                if time.monotonic() < expires_at:
                    return addresses
                cache.pop(host, None)
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        return tuple(str(info[4][0]) for info in infos)

    hit_notuple = med(lambda: _lookup_notuple("www.example.com", cache), 10000, 1000)

    real_gai = socket.getaddrinfo

    def fake_gai(host, port, *a, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.10", 0))]

    socket.getaddrinfo = fake_gai
    try:
        # pop each rep so every rep is a genuine miss
        miss = med(lambda: (cache.pop("other.example.com", None), net._lookup("other.example.com", cache))[1],
                   300, 30)
    finally:
        socket.getaddrinfo = real_gai

    real_warm = med(lambda: real_gai("www.example.com", None, type=socket.SOCK_STREAM), 50, 10)
    return {
        "dns_hit_per_call": hit,
        "dns_hit_no_list_copy": hit_notuple,
        "dns_miss_with_mocked_gai": miss,
        "dns_real_getaddrinfo_warm": real_warm,
    }


def stage_attr_calls():
    TrafilaturaExtractPort()

    # per-record dispatch chain: construct + the module calls run() makes
    # for every row before/around extraction
    construct = med(TrafilaturaExtractPort, 500, 50)
    from crawl._internal import capdetect, classifier, policy, script_shell

    dispatch_chain = med(
        lambda: (
            classifier.classify("https://www.example.com/a"),
            capdetect.select_lanes({"http2": False, "cloudflare": False, "json": False,
                                    "pdf": False, "image": False, "js_shell": False,
                                    "safari_impersonation": False}),
            script_shell.is_script_shell("some text"),
            policy.usable_text(b"<html><body><p>words</p></body></html>", "words"),
        ),
        2000, 200,
    )

    from dataclasses import replace

    from crawl.ports import ExtractRecord

    rec = ExtractRecord(title="t", text="body")
    rep = med(lambda: replace(rec, text="longer body text"), 5000, 500)

    # env chain the extractor pays per record
    env_chain = med(
        lambda: (
            __import__("crawl.adapters.extract", fromlist=["_engine_mode"])._engine_mode(),
            os.environ.get("CRAWL_TREE_EXTRACT", "").strip().lower(),
            appconfig.env_flag("CRAWL_NO_MARKDOWN"),
        ),
        2000, 200,
    )

    import logging

    logger = logging.getLogger("arsenal.micro")
    log_none = med(lambda: logger.warning("nope %s", "x"), 5000, 500)
    h = logging.NullHandler()
    logger.addHandler(h)
    log_null = med(lambda: logger.warning("nope %s", "x"), 5000, 500)
    logger.setLevel(logging.DEBUG)
    log_debug = med(lambda: logger.warning("nope %s", "x"), 5000, 500)
    logger.setLevel(logging.CRITICAL)
    logger.removeHandler(h)
    logger.setLevel(logging.NOTSET)

    from crawl.adapters.flaresolverr import is_challenge

    body = LARGE
    is_ch = med(lambda: is_challenge(body), 1000, 100)
    is_ch_big = med(lambda: is_challenge(body * 40), 100, 10)
    from crawl.pipeline import _looks_like_js_shell

    jssl = med(lambda: _looks_like_js_shell(body, ""), 1000, 100)
    return {
        "port_construct": construct,
        "per_record_dispatch_chain": dispatch_chain,
        "env_chain_per_record": env_chain,
        "dataclass_replace": rep,
        "log_disabled_none_handler": log_none,
        "log_disabled_null_handler": log_null,
        "log_enabled_null_handler": log_debug,
        "is_challenge_141KB": is_ch,
        "is_challenge_5.6MB": is_ch_big,
        "js_shell_scan_141KB": jssl,
    }


def stage_markdown_double():
    import crawl.adapters.extract as ex

    orig_e = ex._extraction_html
    calls = []

    def fake(html):
        calls.append(len(html))
        return orig_e(html)

    ex._extraction_html = fake  # both call sites read this module attr at call time
    try:
        TrafilaturaExtractPort().extract(LARGE, "https://www.example.com/a/b")
        n_calls = len(calls)
        lens = list(calls)
    finally:
        ex._extraction_html = orig_e

    t_one = med(lambda: orig_e(LARGE.decode()), 100, 10)

    block = "<ix:hidden>context facts " + ("x" * 200) + "</ix:hidden>"
    xbrl = "<html><body>" + block * 20000 + "</body></html>"  # ~4.5MB
    t_xbrl = med(lambda: orig_e(xbrl), 20, 2)

    from crawl.adapters.markdown import render_markdown

    t_md = med(lambda: render_markdown(LARGE.decode()), 30, 3)
    return {
        "extraction_html_calls_per_record": n_calls,
        "extraction_html_input_lens": lens,
        "extraction_html_141KB": t_one,
        "extraction_html_4.5MB_xbrl": t_xbrl,
        "render_markdown_141KB": t_md,
    }


def stage_cprofile():
    import threading
    from http.server import ThreadingHTTPServer

    from crawl.api import crawl

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        req = CrawlRequest(schema_version=1, url=f"http://127.0.0.1:{port}/large",
                           request_id="micro-d", deadline_s=45, cache_mode="bypass",
                           allow_local_fixture=True)

        async def run_one():
            return await crawl(req)

        prof = cProfile.Profile()
        t0 = time.perf_counter()
        prof.enable()
        result = asyncio.run(run_one())
        prof.disable()
        wall = time.perf_counter() - t0

        stats = pstats.Stats(prof)
        top = stats.stats
        entries = []
        for (file, line, name), (cc, nc, tt, ct, callers) in top.items():
            entries.append({"file": file, "line": line, "name": name,
                            "cc": cc, "nc": nc, "tt": tt, "ct": ct})
        entries.sort(key=lambda e: e["tt"], reverse=True)

        core = [e for e in entries if "trafilatura" not in e["file"]]
        top20 = [
            {"rank": i + 1, "name": f"{e['file'].split('/')[-1]}:{e['name']}",
             "file": e["file"], "line": e["line"],
             "tottime_s": round(e["tt"], 4), "cumtime_s": round(e["ct"], 4),
             "calls": e["nc"], "primitive": e["cc"]}
            for i, e in enumerate(core[:20])
        ]
        return {"crawl_wall_s": round(wall, 3), "status": result.status,
                "text_chars": len(result.fields.get("text") or ""),
                "top20_non_trafilatura_core": top20}
    finally:
        srv.shutdown()


def main():
    out = {
        "stage1_cli_config": stage_cli_config(),
        "stage2_url_norm": stage_url_norm(),
        "stage3_dns": stage_dns(),
        "stage5_attr_calls": stage_attr_calls(),
        "stage7_markdown_double": stage_markdown_double(),
        "stage8_cprofile": stage_cprofile(),
    }
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
