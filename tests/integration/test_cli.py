import json

from crawl.cli import main


def test_cli_single_url(local_page, capsys):
    rc = main([local_page, "--allow-local-fixture", "--cache-mode", "bypass"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out.strip().splitlines()[0])
    assert data["status"] == "ok"
    assert data["fields"]["text"]


def test_cli_batch(local_page, capsys):
    base = local_page.rsplit("/", 1)[0]
    urls = [f"{base}/a", f"{base}/b"]
    rc = main(urls + ["--allow-local-fixture", "--cache-mode", "bypass", "--workers", "2"])
    assert rc == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 2
    assert all(json.loads(line)["status"] == "ok" for line in lines)


def test_cli_failure_exit_code(capsys):
    rc = main(["http://127.0.0.1:1/", "--allow-local-fixture", "--cache-mode", "bypass"])
    assert rc == 1
    data = json.loads(capsys.readouterr().out.strip().splitlines()[0])
    assert data["status"] == "error"


def test_cli_frontier(capsys):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    page = (b"<html><head><title>F</title></head><body>"
            b"<p>cli frontier page, a plain article used to check the frontier "
            b"crawl route.</p></body></html>")

    class H(BaseHTTPRequestHandler):
        routes = {}

        def do_GET(self):
            body = self.routes.get(self.path)
            if body is None:
                self.send_error(404)
                return
            ctype = (
                "application/xml" if self.path.endswith(".xml")
                else "text/plain" if self.path.endswith(".txt")
                else "text/html"
            )
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    H.routes = {
        "/": page,
        "/robots.txt": f"Sitemap: {base}/sitemap.xml\n".encode(),
        "/sitemap.xml": (
            '<?xml version="1.0"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"<url><loc>{base}/p1</loc></url><url><loc>{base}/p2</loc></url></urlset>"
        ).encode(),
        "/p1": page,
        "/p2": page,
    }
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        rc = main([base + "/", "--frontier", "5", "--allow-local-fixture", "--cache-mode", "bypass"])
    finally:
        srv.shutdown()
        srv.server_close()
    assert rc == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 2
    assert all(json.loads(line)["status"] == "ok" for line in lines)


def test_cli_mode_content_drops_surfaces(local_page, capsys):
    rc = main(
        [local_page, "--allow-local-fixture", "--cache-mode", "bypass",
         "--mode", "content"]
    )
    assert rc == 0
    data = json.loads(capsys.readouterr().out.strip().splitlines()[0])
    assert data["fields"]["text"]
    assert "markdown" not in data["fields"]
    assert "links" not in data["fields"]


def test_cli_mode_metadata_only(local_page, capsys):
    rc = main(
        [local_page, "--allow-local-fixture", "--cache-mode", "bypass",
         "--mode", "metadata"]
    )
    assert rc == 0
    data = json.loads(capsys.readouterr().out.strip().splitlines()[0])
    assert "text" not in data["fields"]
    assert data["fields"].get("page_type")
    # Challenger r1 F3: the README documents the mode as "title, dates,
    # authors, links"; links were silently dropped from the keep set.
    assert "links" in data["fields"]


def test_cli_mode_full_is_default(local_page, capsys):
    rc = main([local_page, "--allow-local-fixture", "--cache-mode", "bypass"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out.strip().splitlines()[0])
    assert "markdown" in data["fields"]


CHANGED_PAGE = (
    b"<html><head><title>Changed Fixture</title></head>"
    b"<body><p>This body was replaced between crawls, a second crawl fixture.</p>"
    b"</body></html>"
)


def test_cli_mode_changes_ships_only_the_diff(tmp_path, mutable_page, capsys, monkeypatch):
    monkeypatch.setenv("CRAWL_CACHE_DIR", str(tmp_path / "cache"))
    url, state = mutable_page

    # First sight: no previous row, so the diff is empty.
    rc = main(
        [url, "--allow-local-fixture", "--cache-mode", "miss_only",
         "--mode", "changes"]
    )
    assert rc == 0
    first = json.loads(capsys.readouterr().out.strip())
    assert first["fields"] == {}

    state["body"] = CHANGED_PAGE
    rc = main(
        [url, "--allow-local-fixture", "--cache-mode", "miss_only",
         "--mode", "changes"]
    )
    assert rc == 0
    second = json.loads(capsys.readouterr().out.strip())
    diff = second["fields"]
    assert diff["title"] == {"from": "Crawl Fixture", "to": "Changed Fixture"}
    assert "text" in diff and diff["text"]["from"] != diff["text"]["to"]
    assert "http_status" not in diff

    # Warm replay (read_write hits fetch and result): the flag stays True and
    # full mode does not ship the reserved diff.
    rc = main(
        [url, "--allow-local-fixture", "--cache-mode", "read_write",
         "--mode", "full"]
    )
    assert rc == 0
    third = json.loads(capsys.readouterr().out.strip())
    assert third["fields"]["changed"] is True
    assert "changes" not in third["fields"]


def test_cli_rejects_non_http_url(capsys):
    # Boundary: a file:// (or other scheme) URL is a usage error with a fix,
    # not a traceback from schema validation.
    rc = main(["file:///tmp/fixture.html"])
    captured = capsys.readouterr()
    assert rc == 2
    assert "http" in captured.err
    assert "allow-local-fixture" in captured.err


def test_cli_mixed_batch_isolates_invalid_urls(local_page, capsys):
    # One invalid URL must not sink the rest of the batch: it becomes an
    # error row, the valid URLs still crawl, exit code reflects the failure.
    rc = main([local_page, "file:///tmp/fixture.html", "--allow-local-fixture",
               "--cache-mode", "bypass"])
    captured = capsys.readouterr()
    lines = [json.loads(line) for line in captured.out.strip().splitlines()]
    assert rc == 1
    assert len(lines) == 2
    by_url = {row["url"]: row for row in lines}
    assert by_url[local_page]["status"] == "ok"
    assert by_url["file:///tmp/fixture.html"]["status"] == "error"
    assert by_url["file:///tmp/fixture.html"]["errors"]


def test_print_config_shows_flag_overrides(tmp_path, monkeypatch, capsys):
    # A CLI flag beats the config file, and --print-config must show the
    # value a run will actually use (challenger r1 F1: it printed the file
    # value while the flag silently won). A value over the run's cap shows
    # the capped value, because that is what the run will use (r2 F5).
    (tmp_path / "crawl.toml").write_text('[crawl]\nworkers = 4\ndeadline_s = 7\n')
    monkeypatch.chdir(tmp_path)
    rc = main(["--print-config", "--workers=8", "--deadline", "9"])
    out = capsys.readouterr().out
    assert rc == 0
    # equals-form and space-form flags both beat the file in the printed view
    assert "crawl.workers = 4  # flag" in out
    assert "crawl.deadline_s = 9.0  # flag" in out


def test_print_config_shows_file_values_without_flags(tmp_path, monkeypatch, capsys):
    (tmp_path / "crawl.toml").write_text('[crawl]\nworkers = 4\ndeadline_s = 7\n')
    monkeypatch.chdir(tmp_path)
    rc = main(["--print-config"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "crawl.workers = 4  # file:crawl.toml" in out
    assert "crawl.deadline_s = 7.0  # file:crawl.toml" in out or \
        "crawl.deadline_s = 7  # file:crawl.toml" in out


def test_config_worker_mode_and_deadline_apply(monkeypatch, tmp_path):
    # Challenger r1 F2: crawl.worker_mode and crawl.deadline_s were accepted,
    # printed, and never applied to a run.
    (tmp_path / "crawl.toml").write_text(
        '[crawl]\nworker_mode = "fresh"\ndeadline_s = 7\n')
    monkeypatch.chdir(tmp_path)
    import asyncio

    import crawl.cli as cli_mod

    seen = {}

    async def fake_crawl_many(requests, **kwargs):
        seen["worker_mode"] = kwargs.get("worker_mode")
        seen["deadline_s"] = [r.deadline_s for r in requests]
        return []

    monkeypatch.setattr(cli_mod, "crawl_many", fake_crawl_many)
    monkeypatch.setattr(cli_mod, "run_with_diagnostics", asyncio.run)
    rc = main(["http://127.0.0.1:1/a", "http://127.0.0.1:1/b",
               "--allow-local-fixture"])
    assert rc == 0
    assert seen["worker_mode"] == "fresh"
    assert seen["deadline_s"] == [7.0, 7.0]


def test_config_worker_mode_flag_beats_file(monkeypatch, tmp_path):
    (tmp_path / "crawl.toml").write_text('[crawl]\nworker_mode = "fresh"\n')
    monkeypatch.chdir(tmp_path)
    import asyncio

    import crawl.cli as cli_mod

    seen = {}

    async def fake_crawl_many(requests, **kwargs):
        seen["worker_mode"] = kwargs.get("worker_mode")
        return []

    monkeypatch.setattr(cli_mod, "crawl_many", fake_crawl_many)
    monkeypatch.setattr(cli_mod, "run_with_diagnostics", asyncio.run)
    rc = main(["http://127.0.0.1:1/a", "http://127.0.0.1:1/b",
               "--worker-mode", "persistent", "--allow-local-fixture"])
    assert rc == 0
    assert seen["worker_mode"] == "persistent"


CHALLENGE_PAGE = (
    b"<html><head><title>Just a moment...</title></head><body>"
    b"<h1>Just a moment...</h1><p>Verifying you are human.</p>"
    b"<script src='/cdn-cgi/challenge-platform/h/b/orchestrate'></script>"
    b"</body></html>"
)


def test_challenge_wall_error_names_the_render_outcome(capsys):
    # Challenger r1 F4: an unrecovered challenge page errored as a bare
    # "unusable content" row, hiding what the render lane actually did.
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(CHALLENGE_PAGE)))
            self.end_headers()
            self.wfile.write(CHALLENGE_PAGE)

        def log_message(self, format, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        rc = main([f"http://127.0.0.1:{srv.server_address[1]}/",
                   "--allow-local-fixture", "--cache-mode", "bypass"])
    finally:
        srv.shutdown()
    data = json.loads(capsys.readouterr().out.strip().splitlines()[0])
    assert rc == 1
    assert data["status"] == "error"
    assert data["errors"][0].startswith("unusable content")
    assert "render" in data["errors"][0]


def test_check_config_recognizes_config_equals_form(tmp_path, monkeypatch, capsys):
    # Challenger r2 F1: the config-verb block parsed only the two-token form,
    # so --config=/missing.toml validated the DEFAULT config and printed
    # "configuration ok" for a file that does not exist.
    monkeypatch.chdir(tmp_path)
    rc = main(["--check-config", "--config=/nonexistent-xyz.toml"])
    captured = capsys.readouterr()
    assert rc == 1
    assert "nonexistent-xyz.toml" in captured.err


def test_check_config_dangling_config_is_a_usage_error(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    rc = main(["--check-config", "--config"])
    captured = capsys.readouterr()
    assert rc == 2
    assert "--config" in captured.err


def test_check_config_empty_config_equals_is_a_usage_error(tmp_path, monkeypatch, capsys):
    # Challenger r3-03: --config= (empty value after equals) skipped the
    # F-17 guard, fell through to default discovery, and printed
    # "configuration ok" for a file the user never named.
    monkeypatch.chdir(tmp_path)
    rc = main(["--check-config", "--config="])
    captured = capsys.readouterr()
    assert rc == 2
    assert "--config" in captured.err


def test_run_path_rejects_config_that_check_config_rejects(tmp_path, monkeypatch, capsys):
    # Challenger r2 F2: the run path applied crawl.workers/deadline_s/
    # worker_mode without validate(), so a file --check-config rejected
    # still crawled with silently clamped values.
    (tmp_path / "crawl.toml").write_text(
        '[crawl]\nworkers = 0\ndeadline_s = -5.0\nworker_mode = "bogus"\n')
    monkeypatch.chdir(tmp_path)
    rc = main(["http://127.0.0.1:1/a", "http://127.0.0.1:1/b",
               "--allow-local-fixture"])
    captured = capsys.readouterr()
    assert rc == 1
    assert "config error" in captured.err


def test_print_config_shows_the_caps_a_run_applies(tmp_path, monkeypatch, capsys):
    # Challenger r2 F5: a run clamps workers to config.MAX_WORKERS and the
    # deadline to config.DEADLINE_S; the printed view showed the raw values.
    monkeypatch.chdir(tmp_path)
    rc = main(["--print-config", "--workers", "8", "--deadline", "999"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "crawl.workers = 4  # flag" in out
    assert "crawl.deadline_s = 45.0  # flag" in out


def test_deadline_cap_warning_names_the_config_file(tmp_path, monkeypatch, capsys):
    # Challenger r2 F6: the warning said "--deadline 999.0 ..." for a value
    # that came from crawl.toml; no such flag was passed.
    (tmp_path / "crawl.toml").write_text("[crawl]\ndeadline_s = 999.0\n")
    monkeypatch.chdir(tmp_path)
    import asyncio

    import crawl.cli as cli_mod

    async def fake_crawl_many(requests, **kwargs):
        return []

    monkeypatch.setattr(cli_mod, "crawl_many", fake_crawl_many)
    monkeypatch.setattr(cli_mod, "run_with_diagnostics", asyncio.run)
    rc = main(["http://127.0.0.1:1/a", "http://127.0.0.1:1/b",
               "--allow-local-fixture"])
    err = capsys.readouterr().err
    assert rc == 0
    assert "crawl.toml" in err
    assert "--deadline" not in err


def test_print_config_last_config_flag_wins(tmp_path, monkeypatch, capsys):
    # Challenger r3-05: with two --config flags, print-config showed the
    # FIRST file while a run applies the LAST (argparse semantics).
    (tmp_path / "a.toml").write_text("[crawl]\nworkers = 1\n")
    (tmp_path / "b.toml").write_text("[crawl]\nworkers = 3\n")
    monkeypatch.chdir(tmp_path)
    rc = main(["--print-config", "--config", "a.toml", "--config", "b.toml"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "crawl.workers = 3  # file:b.toml" in out


def test_print_config_shows_the_floor_a_run_applies(tmp_path, monkeypatch, capsys):
    # Challenger r3-05: a sub-floor --deadline is clamped to 0.1 by the run
    # (max(0.1, ...)) with no warning; print-config showed the raw value.
    monkeypatch.chdir(tmp_path)
    rc = main(["--print-config", "--deadline", "0.05"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "crawl.deadline_s = 0.1  # flag" in out


def test_file_driven_env_switches_apply(tmp_path, monkeypatch):
    # Challenger r3-02: ~20 env-backed keys accepted crawl.toml values,
    # printed them as effective, and read only os.environ at runtime. The
    # config layer must honor the file when the environment is silent.
    (tmp_path / "crawl.toml").write_text(
        "[extraction]\nraw_html = true\n\n[recovery]\nfresh_only = true\n"
        "\n[social]\ninstagram = false\n")
    monkeypatch.chdir(tmp_path)
    from crawl import appconfig
    from crawl.adapters import social_profile

    appconfig.reset_cache()
    try:
        assert appconfig.env_flag("CRAWL_RAW_HTML") is True
        # env unset: the file's fresh_only=true is the value a run applies
        assert appconfig.env_flag("CRAWL_FRESH_ONLY") is True
        assert appconfig.env_flag("CRAWL_FRESH_ONLY", True) is True
        assert social_profile._enabled("instagram") is False
        assert social_profile._enabled("tiktok") is True
    finally:
        appconfig.reset_cache()


def test_file_driven_raw_html_reaches_the_row(local_page, tmp_path, monkeypatch):
    (tmp_path / "crawl.toml").write_text("[extraction]\nraw_html = true\n")
    monkeypatch.chdir(tmp_path)
    from crawl import appconfig

    appconfig.reset_cache()  # the merged view caches per process; cwd moved
    try:
        import asyncio

        from crawl import crawl
        from crawl.schema import CrawlRequest

        request = CrawlRequest(schema_version=1, url=local_page, request_id="fc",
                               cache_mode="bypass", allow_local_fixture=True)
        result = asyncio.run(crawl(request))
        assert result.status == "ok"
        assert "raw_html" in result.fields, "crawl.toml raw_html was ignored"
    finally:
        appconfig.reset_cache()
