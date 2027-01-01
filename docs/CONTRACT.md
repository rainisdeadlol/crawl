# /crawl evaluation contract

The public eval runner is `eval/runner.py`. It crawls the fixtures in
`eval/fixtures/` through the public `/crawl` API and scores the result with
`eval/runner.py`'s `score_result` function.

## Sentinels

A sentinel is a ground-truth assertion attached to one fixture and one output
field. A gated sentinel must hold. Two kinds do not gate:

- `{"pending": reason}`: the producer row has not landed yet. The sentinel is
  reported, not gated.
- `{"na": reason}`: the assertion is not applicable to this fixture. The
  sentinel is reported, not gated, and never counted as pending.

Every pending or N/A sentinel must state its reason verbatim in this file.

## Pending and N/A sentinel reasons

- `shadow_dom_page` / `text`:
  `SENTINEL-JS-SHADOW-TEXT exists only in a runtime attachShadow root; the fetched bytes never carry it and no lane pierces runtime shadow roots for this fixture`
- `social_rehydration_page` / `video_metadata`:
  `video_metadata is N/A for this fixture: B26's lane self-gates to known video hosts (tiktok.com) and the shaped payload exposes no video_metadata key`
- `shadow_dom_ops_page` / `text`:
  `SENTINEL-OPS-SHADOW-WIDGET exists only in a runtime attachShadow root; the fetched bytes never carry it and no lane pierces runtime shadow roots for this fixture`
- `shadow_dom_nested_page` / `text`:
  `SENTINEL-NEST-SHADOW-NOTE exists only in a runtime attachShadow root; the fetched bytes never carry it and no lane pierces runtime shadow roots for this fixture`
