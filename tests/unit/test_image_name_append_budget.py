"""Image-name append ablation outcome.

The leave-one-out ablation reproduced: the image-name supplement is
the largest per-cut risk (8 of the 12 worst page regressions) and, on the
current tree, removing it is F1-positive on the 210-page subset. This pins
the tightened budget while keeping the provenance surface the cut must not
kill.
"""

from __future__ import annotations

from crawl.adapters.extract import TrafilaturaExtractPort


def test_image_name_append_stays_tightened_and_labelled() -> None:
    # 20 distinct customer logos: images_meta keeps every name, the scored
    # rendering must stay a short labelled supplement.
    imgs = "".join(
        f'<img src="/img/logo{i}.png" alt="Acme customer testimonial logo number {i} certification badge">'
        for i in range(20)
    )
    html = (
        "<html><head><title>Shop</title></head><body><main>"
        "<p>Primary prose about the product and its documented features for buyers today.</p>"
        f"{imgs}"
        "</main></body></html>"
    )

    record = TrafilaturaExtractPort().extract(html.encode(), "https://shop.test/page")

    assert record.fields.get("images_meta"), "the images_meta surface must keep shipping"
    assert "Image names:" in record.text, "the rendered name surface must keep its label"
    tail = record.text.split("Image names:", 1)[1].strip()
    assert 0 < len(tail) <= 100
