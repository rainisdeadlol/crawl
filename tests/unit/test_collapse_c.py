"""The C collapse accelerator: byte-identity vs the Python path."""

from crawl._internal import collapse_c  # noqa: E402
from crawl.adapters.extract import _collapse_repeated_regions  # noqa: E402


def test_c_path_active_and_identical():
    if not collapse_c.utf8_available():
        return  # no .so on this checkout: the Python path is the engine
    # a repeated-region body: the same block rendered twice, then tail text
    block = ("Alpha beta gamma delta epsilon zeta eta theta iota kappa "
             "continue the data node listing here. ")
    text = block * 4 + "Closing sentence with unique content that stays."
    py_out = _collapse_repeated_regions(text)  # runs through the C path
    assert collapse_c.use_c_collapse()
    # the Python authority must agree byte-for-byte
    import crawl.adapters.extract as ex
    parts = ex._SHAPE_SENTENCE_SPLIT.split(text)
    sentences = parts[0::2]
    n_sentences = len(sentences)
    units: list[list[object]] = []
    for i, sentence in enumerate(sentences):
        key = " ".join(sentence.split()).casefold()
        tokens = ex._CHROME_TOKENS.findall(sentence.casefold())
        if len(key.split()) >= ex._SHAPE_MIN_SENTENCE_WORDS or not units:
            units.append([i, i, key, len(tokens)])
        else:
            unit = units[-1]
            unit[1] = i
            unit[2] = f"{unit[2]} {key}"
            unit[3] += len(tokens)
    index: dict[str, list[int]] = {}
    for pos, unit in enumerate(units):
        index.setdefault(str(unit[2]), []).append(pos)
    keep = [True] * len(units)
    removed = 0
    i = 0
    while i < len(units):
        best = 0
        for j in index.get(str(units[i][2]), ()):
            if j >= i or not keep[j]:
                continue
            length = 0
            while (
                i + length < len(units)
                and j + length < i
                and units[i + length][2] == units[j + length][2]
            ):
                length += 1
            best = max(best, length)
        run_tokens = sum(int(units[i + t][3]) for t in range(best))
        if best >= ex._SHAPE_MIN_RUN_UNITS and run_tokens >= ex._SHAPE_MIN_RUN_TOKENS:
            for t in range(best):
                removed += int(units[i + t][3])
                keep[i + t] = False
            i += best
        else:
            i += 1
    rebuilt: list[str] = []
    for pos, unit in enumerate(units):
        if not keep[pos]:
            continue
        first, last = int(unit[0]), int(unit[1])
        for s in range(first, last + 1):
            rebuilt.append(sentences[s])
            if s < n_sentences - 1:
                rebuilt.append(parts[2 * s + 1])
    assert py_out == "".join(rebuilt)


def test_non_ascii_routes_to_python(monkeypatch):
    if not collapse_c.utf8_available():
        return
    monkeypatch.setenv("CRAWL_COLLAPSE_C", "1")
    text = "Café naïve. Résumé data. Café naïve. Résumé data."
    # the engine must produce the Python path's answer for non-ASCII
    assert _collapse_repeated_regions(text) == text  # lone repeats survive


def test_kill_switch(monkeypatch):
    if not collapse_c.utf8_available():
        return
    monkeypatch.setenv("CRAWL_COLLAPSE_C", "0")
    assert not collapse_c.use_c_collapse()
    monkeypatch.setenv("CRAWL_COLLAPSE_C", "1")
    assert collapse_c.use_c_collapse()


def test_utf8_path_matches_python(monkeypatch):
    """Multilingual identity: casefold expansions, CJK, RTL, No-digits."""
    if not collapse_c.utf8_available():
        return
    monkeypatch.setenv("CRAWL_COLLAPSE_C", "1")
    cases = [
        "Straße Straße. STRASSE STRASSE.\n",
        "ﬁle ﬁle. FILE FILE.\n",
        "İstanbul İstanbul. İstanbul İstanbul.\n",
        "½ litre ½ litre. ½ LITRE ½ LITRE.\n",
        "مرحبا بالعالم. مرحبا بالعالم.\nمرحبا بالعالم.\n",
        "你好世界 你好世界。你好世界 你好世界。\n",
        "Café naïve. CAFE NAIVE. café naïve.\n",
        "e\u0301gal e\u0301gal. ÉGAL Égal.\n",
        "A\u00a0B\u00a0A\u00a0B. a b.\n",
    ]
    for text in cases:
        assert not text.isascii()
        assert _collapse_repeated_regions(text) == _python_collapse(text)


def _python_collapse(text: str) -> str:
    """The Python authority, run with the C path disabled."""
    import os
    os.environ["CRAWL_COLLAPSE_C"] = "0"
    try:
        return _collapse_repeated_regions(text)
    finally:
        os.environ["CRAWL_COLLAPSE_C"] = "1"
