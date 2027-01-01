"""Speed-lane pin for content_region.detect_main_region (speed-region lane).

The profile measured detect_main_region at 12.6% of battery wall with r=0.981
against element count: every element walked its whole subtree (text_content
plus two descendant xpath queries), so cost tracked O(sum of subtree sizes).
The rewrite scores bottom-up in one O(document) pass, and must keep the
selection identical. Two pins:

- identity: a golden tree where the three fold hazards (comment text,
  self heading, sibling order) each flip the winner off the master selector;
- cost: two trees with the same text volume and near-equal element counts,
  whose subtree volume differs 36x, must cost about the same.
"""

import statistics
import time

from crawl._internal.content_region import detect_main_region

# Chrome ids/classes keep html/body out of the scoring race so the golden
# tree's winner is decided by the two content elements.
_GOLDEN = (
    '<html id="top"><body class="nav">'
    '<h2 class="wrap">seed <span> a</span><span>b </span>'
    "<!-- a huge comment with many words that must not count --></h2>"
    '<div class="rival">one two three</div>'
    "</body></html>"
)

_LEAF = '<p class="u">alpha bravo charlie delta echo</p>'
_SHELLS = 250  # chain depth 254, under libxml2's 256-deep parse cap
_LEAVES_PER_SHELL = 8
_LEAVES = _LEAF * (_LEAVES_PER_SHELL * (_SHELLS + 1))  # 2,008 leaves


def _flat() -> str:
    # ~2,011 elements, depth 4, subtree volume ~8k.
    return "<html><body><main id='c'>" + _LEAVES + "</main></body></html>"


def _chain() -> str:
    # ~2,261 elements, depth 254, subtree volume ~293k (36x the flat tree).
    leaves = _LEAF * _LEAVES_PER_SHELL
    body = leaves
    for _ in range(_SHELLS):
        body = f"<div>{leaves}{body}</div>"
    return "<html><body><main id='c'>" + body + "</main></body></html>"


def _median_ms(html: str, reps: int = 7) -> float:
    detect_main_region(html)  # warm up lazy interpreter state
    samples = []
    for _ in range(reps):
        start = time.perf_counter()
        detect_main_region(html)
        samples.append((time.perf_counter() - start) * 1000)
    return statistics.median(samples)


def test_region_fold_selects_the_master_winner():
    # Master scores wrap=2 (comment text skipped, ' a'+'b ' fuse, self h2
    # not counted, children in document order) and rival=3. Each fold hazard
    # raises wrap to 3, and wrap comes first, so it would win on a tie.
    assert detect_main_region(_GOLDEN) == ".rival"


def test_region_cost_does_not_track_subtree_volume():
    flat, chain = _flat(), _chain()
    t_flat, t_chain = _median_ms(flat), _median_ms(chain)
    # Same leaves, 12% more elements, 36x subtree volume. Per-element subtree
    # scoring costs ~3.3x here; one bottom-up pass costs ~1.1x. The bar sits
    # between so a regression to pairwise rescoring fails.
    assert t_chain < 2.0 * t_flat, (
        f"deep tree ({t_chain:.1f} ms) cost {t_chain / t_flat:.1f}x the flat "
        f"tree ({t_flat:.1f} ms); scoring tracks subtree volume"
    )
