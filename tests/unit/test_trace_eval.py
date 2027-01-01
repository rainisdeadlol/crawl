import json

from bench.trace_eval import classify, load


def test_classify_and_load(tmp_path):
    a = tmp_path / "a.jsonl"
    a.write_text(
        json.dumps({"url": "https://x.test/1", "status": "ok", "errors": []}) + "\n"
        + json.dumps({"url": "https://x.test/2", "status": "error",
                      "errors": ["HTTP 403 for https://x.test/2"]}) + "\n"
        + json.dumps({"url": "https://x.test/3", "status": "error",
                      "errors": ["task exceeded the remaining budget after 30s"]}) + "\n"
    )
    rows = load(str(a))
    assert len(rows) == 3
    assert classify(rows["https://x.test/1"]) == "ok"
    assert classify(rows["https://x.test/2"]) == "HTTP 403"
    assert classify(rows["https://x.test/3"]).startswith("task exceeded")
