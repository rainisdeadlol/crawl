"""The trafilatura patch infrastructure: shape-guarded apply/revert.

Covers the prune/link-density patches, the OVERALL_DISCARD Python port and
the tree-cleaning undo guard. The tests prove the mechanism: the patch
installs on the audited shape, produces identical output, reverts cleanly,
and skips itself when upstream drifts.
"""

import pytest

from crawl._internal import trafilatura_patches


def test_apply_revert_roundtrip():
    if not trafilatura_patches.apply():
        pytest.skip("upstream shape drifted; the patch skips itself")
    try:
        import trafilatura.htmlprocessing as hp
        import trafilatura.main_extractor as me

        assert hp.prune_unwanted_nodes is trafilatura_patches._patched_prune_unwanted_nodes
        assert me.prune_unwanted_nodes is trafilatura_patches._patched_prune_unwanted_nodes
        if link_density_available():
            assert hp.link_density_test is trafilatura_patches._patched_link_density_test
    finally:
        trafilatura_patches.revert()
    import trafilatura.htmlprocessing as hp
    import trafilatura.main_extractor as me

    assert hp.prune_unwanted_nodes is trafilatura_patches._upstream
    assert me.prune_unwanted_nodes is trafilatura_patches._upstream
    if link_density_available():
        assert hp.link_density_test is trafilatura_patches._upstream_link_density


def link_density_available():
    from crawl._internal import link_density_accel

    link_density_accel._init()
    return link_density_accel.available()


def test_patched_output_identical():
    from crawl.adapters.extract import _extraction_html, _trafilatura_surface

    page = (
        "<html><head><title>t</title></head><body>"
        "<nav>menu menu menu</nav>"
        + ("<p>Usable sentence with enough words to survive the floor. </p>" * 6)
        + "<footer>copyright privacy terms</footer></body></html>"
    )
    if not trafilatura_patches.apply():
        pytest.skip("upstream shape drifted")
    try:
        from crawl.adapters.extract import _collapse_repeated_regions  # noqa: F401
        patched = _trafilatura_surface(_extraction_html(page)).text
    finally:
        trafilatura_patches.revert()
    unpatched = _trafilatura_surface(_extraction_html(page)).text
    assert patched == unpatched


def test_cleaning_guard_installs_and_keeps_scripts_out():
    """Upstream #1232: the cleaning undo must not restore scripts or styles.

    The output red-state is on record in the campaign ledger (the PR
    investigation probe: vanilla 2.4.0 leaks window.checkout JSON on the
    shop page, 276 chars). This test pins the mechanism: the guard is
    present in the LIVE tree_cleaning while installed, absent after the
    revert, and the shop page's extraction carries no script/style text
    with the guard.
    """

    import trafilatura.htmlprocessing as hp

    from crawl.adapters.extract import _extraction_html, _trafilatura_surface

    if not trafilatura_patches.apply():
        pytest.skip("upstream shape drifted")
    try:
        assert "non_content" in hp.tree_cleaning.__code__.co_varnames
        page = "<html><body><aside><p>Hi guys</p><script>window.checkout = 1;</script></aside></body></html>"
        out = _trafilatura_surface(_extraction_html(page)).text or ""
        assert "checkout" not in out
    finally:
        trafilatura_patches.revert()
    assert "non_content" not in hp.tree_cleaning.__code__.co_varnames


def test_c_link_density_uses_float_short_link_ratio():
    """The C port must not divide shortelems/elemnum as integers.

    With 5 short links out of 6 the Python predicate sees 5/6 > 0.8 and
    marks the element; C integer division computed 0 and skipped it.
    """
    if not link_density_available():
        pytest.skip("C link_density accelerator not built")
    import trafilatura.htmlprocessing as hp
    from lxml import html as lxml_html

    from crawl._internal import link_density_accel

    el = lxml_html.fromstring(
        '<div class="downloads">'
        "<ref>ab</ref> <ref>ab</ref> <ref>ab</ref> <ref>ab</ref> <ref>ab</ref>"
        "<ref>a longer link label</ref>"
        " filler text that keeps the element's total length well above the link length"
        "</div>"
    )
    py = hp.link_density_test(el, False)
    c = link_density_accel.link_density_c(el, False)
    assert py == (True, True)
    assert c == py
