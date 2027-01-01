# E-commerce extraction landscape: below-zero research report

Research date: 2026-12-26. Every claim below is from a primary source fetched during this pass (repo README, paper HTML/PDF, vendor docs, dataset pages). Secondary write-ups are not used as evidence except where noted as "widely observed, not officially documented". Reference: crawl README headline numbers (93.1% extraction F1 on a 60-page real-page sample; WCXB dev F1 0.9308) define the bar the in-house e-commerce extraction engine is measured against.

## Verdicts up front

| Item | Verdict | One-line reason |
|---|---|---|
| SWDE | **ADOPT (eval-only)** | 124k labeled pages, dead host, no license file, single-record pages (no list segmentation) |
| WDC product corpora | **ADOPT** | 98.9M offers + gold standards; best source of reconciliation labels, but data is already extracted (not an extraction benchmark) |
| extruct | **PORT** | Format coverage is right (JSON-LD, microdata, OG), but drop its rdflib/RDFa path and its perf |
| Shopify storefront JSON | **ADOPT** | Keyless, no hard rate limits, compare_at_price is a free list-price signal |
| WooCommerce Store API | **ADOPT** | Keyless, on_sale + regular_price + sale_price in one response |
| Diffbot product extraction | **REJECT** | No published numeric accuracy figures anywhere; vendor claims only |
| Wrapper induction (implementable) | **ADOPT (DEPTA + WDC heuristics)** | A few hundred lines, no training; RoadRunner/VIPS = EXPERIMENT/PORT |
| Price/title reconciliation | **ADOPT** | Google/Amazon/Shopify/Woo semantics give the rule set; Gulhane/WADaR give the academic prior art |

## 1. SWDE

**What it is.** The official description (mirrored at github.com/woailaosang/swde, which points at the original CodePlex project): 8 verticals, 80 websites (10 per vertical), 124,291 HTML pages, 32 attributes with ground truth, one data record per page. Verticals and page counts: auto 17,923 (model, price, engine, fuel_economy), book 20,000 (title, author, isbn_13, publisher, publication_date), camera 5,258 (model, price, manufacturer), job 20,000, movie 20,000, nbaplayer 4,405, restaurant 20,000, university 16,705. Ground truth is DOM-node level, labeled with handcrafted regexes.

**Download state.** The original host is dead. swde.codeplex.com is archived on the Wayback Machine (captures 2013-2021); the MarkupLM README states the official site is down and points at the Wayback-hosted swde.zip blob. The mirror repo itself ships no license file and no dataset (it is a pointer). Colin Lockard's "Expanded SWDE" page provides extra OpenIE labels for 21 sites in 3 verticals, but explicitly says the HTML must come from the original SWDE archive. Practical position: obtainable only from the Wayback blob or mirrors; 2010-2011 pages; do not redistribute.

**License.** No license statement ships with the dataset (checked mirror README, Expanded SWDE page, and the archived CodePlex homepage, which renders only a Wayback toolbar). Treat as research-use-by-convention until a license file is located. **Do not bundle SWDE HTML in a public release.**

**Prior work scores (page-level F1, from the official MarkupLM README, https://raw.githubusercontent.com/microsoft/unilm/master/markuplm/README.md).** Same metric, same splits:

| System | 1 seed site | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| Render-Full (Hao et al., SIGIR 2011) | 84.30 | 86.00 | 86.80 | 88.40 | 88.60 |
| FreeDOM (Lin et al., 2020) | 82.32 | 86.36 | 90.49 | 91.29 | 92.56 |
| SimpDOM (Zhou et al., 2021) | 83.06 | 88.96 | 91.63 | 92.84 | 93.75 |
| **MarkupLM-Large (Li et al., ACL 2022)** | **85.71** | **93.57** | **96.12** | **96.71** | **97.37** |

DOM-LM (Deng, Shiralkar, Lockard, Huang, Sun; arXiv:2201.10608, Findings NAACL 2024) reports its own number: "For attribute extraction, DOM-LM obtains an average of 94.2 F1 score on SWDE with around 10 webpages from each website for training" (few-shot). Note DOM-LM *pre-trains* on SWDE itself (120k pages, 80 sites, 8 domains), so 94.2 is a best-case transfer number.

**Verdict: ADOPT (eval-only).** Useful as a cheap sanity check (the Auto/Camera verticals have price + model, matching SEE's core fields), and the 84-97 F1 leaderboards are the only apples-to-apples comparison we have. Wrong tool for the main job: single-record pages mean SWDE tests attribute localization, not listing segmentation or sale-vs-list reconciliation, which is where the in-house e-commerce extraction engine actually lives. Not redistributable.

## 2. WDC product datasets

**What exists.** Three artifacts, all from the Web Data Commons project (University of Mannheim):

| Artifact | Size | Notes |
|---|---|---|
| PDC V.2020 (lives at webdatacommons.org/largescaleproductcorpus/v2020/) | **98.9M offers**, 603,545 domains, 80.48M ID-clusters; download `lspcV2020.zip`, **20GB, 359 gzipped JSON files <300MB each** | Extracted from Dec 2020 WDC schema.org Product Microdata + JSON-LD subsets |
| PDC V.2.0 + gold standard | 26M offers from 79k sites, 16M clusters; gold standard 4,400 verified pairs; training sets 9,000-214,000 pairs | Used by ISWC 2020 MWPD Product Matching challenge |
| WDC Products benchmark (released 2022-12, EDBT 2024 paper) | 11,715 offers describing 2,162 entities; 27 variants (3 corner-case ratios x 3 unseen-product ratios x 3 dev-set sizes); test = 4,500 pairs or 1,000 offers | Evaluated with Ditto, HierGAT, R-SupCon |

PDC V.2020 is the one to use. Fields per offer (page 6 of the corpus doc): `node_id`, `url`, `cluster_id`, identifiers (sku, productID, mpn, identifier, gtin14/13/12/8, gtin), and name, description, price, priceCurrency, brand, manufacturer, title. Quality: sampled small clusters have **6.9% noise**, large clusters 1.8%. Also note the corpus page documents exactly the heuristics worth stealing: main-entity detection (entity whose description is 2.5x the mean of all others), listing-page detection (>2 entities and not an ItemPage, which filtered 51.5M entities from 2.7M pages), variation detection (identifier + attribute Levenshtein similarity sum > 1.5), and identifier-error removal (49.7M offers with repeated generic IDs removed).

**Keyless and redistributable?** Yes for downloading (public HTTPS). **License: no explicit data license appears on the V.2020, V.2.0, or WDC Products pages as fetched.** The WDC extraction framework is Apache-2.0; the data pages state no license. The WDC Products benchmark carries a "never in training corpora" canary GUID. Practical position: cite Bizer/Primpeli/Peeters; get written permission for redistribution; never use benchmark data in training.

**Verdict: ADOPT.** This is the best available source of reconciliation labels (price, brand, identifier per product) and of the product-ID clustering method, but two caveats matter for the in-house e-commerce extraction engine. First, WDC data is already-extracted schema.org output: it validates your schema and your reconciliation, not your HTML extraction. Second, WDC offers carry only `price`, no list-price or sale flag, so it cannot teach sale-vs-list conflict resolution. Combine WDC clusters with live pages.

## 3. extruct

**What it is.** scrapinghub/extruct, **0.18.0** on PyPI (Oct 2015 first release, maintained). Supported syntaxes (README): W3C HTML Microdata, embedded JSON-LD, Microformats via mf2py, Facebook Open Graph, RDFa (experimental, via rdflib/pyrdfa3), Dublin Core. Interface: `extruct.extract(html, base_url)` returns a dict keyed by syntax; a CLI exists under the `cli` extra. **License: 3-clause BSD (Scrapinghub)**, confirmed from the repo LICENSE file.

**Dependencies** (from PyPI metadata): lxml, lxml-html-clean, rdflib>=6.0.0, pyrdfa3, mf2py, w3lib, html-text>=0.5.1, jstyleson.

**Known perf issues.** extruct's own issue tracker lists #193 "Very slow extraction for specific string" and #198 "error extracting json-ld for validated json" (scrapinghub/extruct/issues). The structural cause is dependency choice, not bug volume: the RDFa path runs everything through rdflib, and rdflib has its own long-standing performance complaints (its issues list and "Why is rdflib so slow?" on Stack Overflow, 2020, with multi-hundred-MB corpora). For the in-house e-commerce extraction engine, the JSON-LD and microdata paths are the valuable ones and do not need rdflib.

**Verdict: PORT.** Keep the format set as a checklist (JSON-LD, microdata, OG, microformat) and steal the parsing ideas (walk `application/ld+json` script blocks; walk `itemscope`/`itemprop` attributes; read `og:*` metas). Do not take the dependency tree, and do not import rdfa. In practice SEE should parse JSON-LD with stdlib `json` after a tolerant extract, and microdata with an attribute walk, both far cheaper than extruct's stack. extruct's own WCXB-relevant weakness is it only surfaces embedded metadata, never DOM text; it does not solve the product-page problem on its own.

## 4. Platform public shapes: Shopify and WooCommerce

**Shopify storefront JSON.** Primary docs: shopify.dev/docs/api/ajax (About) and /docs/api/ajax/reference/product (Product API reference).

- **Keyless: yes.** "This is an unauthenticated API. It doesn't require access tokens or a client ID to access." No hard rate limits; only Shopify's standard abuse-prevention measures apply. (Contrast with the admin REST API, which is 2 req/s.)
- **Shape** at `/{locale}/products/{handle}.js`: `title`, `handle`, `description`, `vendor`, `type`, `tags`, `price`, `price_min`, `price_max`, `price_varies`, `available`, `compare_at_price`, `compare_at_price_min/max`, `variants[]` (id, title, option1-3, `price`, `compare_at_price`, `inventory_management`, `available`), `published_at`, `created_at`. Prices are in the customer's presentment currency, in the smallest unit (cents). Selling-plan products add `selling_plan_allocations[]` with `price`, `compare_at_price`, `per_delivery_price`.
- **Limits:** product JSON caps the `variants` array at 250.
- **Legacy listing endpoints:** `/products.json` and `/collections/<handle>/products.json` remain keyless in practice and are the standard way to page a whole catalog (`limit=250` per page is the widely observed cap). Shopify does not document these as a public API, so expect abuse-prevention throttling on aggressive crawls, 404s on password-protected or opted-out stores, and silent changes. Marked "widely observed, not officially documented" here.

**Verdict: ADOPT.** The decisive field is `compare_at_price`: it is the list price, and `price` is the selling price. For a keyless engine this is the cheapest reliable sale-vs-list signal in existence, and it comes with variants and SKUs. Risk: store availability varies, and you are one storefront template away from the JSON endpoint being disabled.

**WooCommerce.** Primary docs: developer.woocommerce.com/docs/apis/store-api/ and the Products endpoint page.

- **Store API (keyless): yes.** "The store products API provides public product data so it can be rendered on the client side." Endpoint: `GET /wp-json/wc/store/v1/products` (independent store domains; no auth, no token). Shape: `id`, `name`, `slug`, `variation`, `permalink`, `sku`, `global_unique_id` (GTIN), `summary`, `short_description`, `description`, `on_sale`, `prices{currency_code, currency_minor_unit, price, regular_price, sale_price, price_range}`, `average_rating`, `review_count`, `images[]`, `has_options`, `is_purchasable`, `is_in_stock`, `is_password_protected`, `low_stock_remaining`. Prices are strings in the smallest currency unit. Variations excluded by default; request `type=variation`. Query filters include `on_sale=true`, `sku`, `search`, `category`, `min_price`/`max_price` (also in smallest units). Only published products appear; password-protected products return empty descriptions but keep price/images.
- **REST API v3** (`/wp-json/wc/v3/products`): requires consumer key + secret. **Not keyless.** Reject for open data collection.
- `/wp-json/wp/v2/products`: sometimes public keyless when the product post type exposes REST, but this is not guaranteed; unverified in this pass. Treat as EXPERIMENT-then-check, not a foundation.

**Verdict: ADOPT (Store API).** `on_sale`, `regular_price`, and `sale_price` in one keyless response is exactly the sale-vs-list pair SEE needs, plus `global_unique_id`/`sku` for cross-source clustering. Rates are modest but it is a public catalog API with pagination, so build politeness in.

## 5. Diffbot (vendor claims only)

Diffbot's published product-extraction material, as fetched: the Product API reference (diffbot.com/docs/extract/product) documents the output shape but **publishes no accuracy figure**: `objects[].offerPrice` (string), `offerPriceDetails{symbol, amount, text}`, `productId`, `upc`, `mpn`, `gs1Code`, `productOrigin`, `multipleProducts`, `availability`, `category`, `brand`, `sku`, `specs`, `normalizedSpecs{sku:[{cleanLiteral}]}`, `images[]` with `xpath`, plus `title`. The July 31, 2013 launch press release claims: "automatically identifies and extracts product data from any shopping web page", "regardless of a site's design, layout, markup or even its (human) language", "from billions of web pages", and retrieving "the entire catalog from any e-commerce site -- without need of a published API". The current Extract page claims it classifies "any page on the web" and extracts standard fields like `offerPrice`.

No numeric precision/recall/accuracy number is published on the Product API docs, the Extract product page, or the 2013 release; a targeted search for numeric accuracy claims on diffbot.com returned nothing. These are **vendor claims, qualitative only, not independently benchmarked**, and not comparable to SWDE/WCXB numbers.

**Verdict: REJECT.** Not as an engineering input: the schema is useful (adopt `offerPriceDetails`' split of symbol/amount/text as the output shape, and `multipleProducts` as a flag SEE should compute, not trust), but there is no published number to beat or calibrate against, so Diffbot is a design reference, not a baseline. REJECT as a benchmark source.

## 6. Wrapper induction and repeated-subtree segmentation (implementable, no training)

Filter applied: must be implementable in a few hundred lines with no model training. Results:

| Work | Idea | Verdict |
|---|---|---|
| Zhai & Liu, "Web data extraction based on partial tree alignment" (WWW 2005) / "Structured data extraction from the web based on partial tree alignment" (TKDE 2006, DEPTA) | Two steps: segment data records, then align record subtrees to extract fields. The paper reports "very accurate alignment of multiple data records" across diverse domains. | **ADOPT** as the core algorithm for listing/collection pages |
| RoadRunner (Crescenzi, Mecca, Merialdo, VLDB 2001) | Induce a wrapper by string-comparing several pages of the same template; wrappers from page similarity/difference analysis. | **EXPERIMENT** (needs multiple pages per template; crawl is 1-URL-at-a-time) |
| VIPS (Cai, Yu, Wen, Ma, MSR-TR-2003-79) | Top-down, tag-tree-independent visual block segmentation into a semantic content tree. Works "even when the HTML structure is far different from layout structure". | **PORT** (use its DOM-block approximation, not rendered visual layout) |
| WDC PDC V.2020 heuristics | Main entity = description 2.5x the mean of the rest; listing = >2 entities and not ItemPage; variation = identifier+attribute similarity > 1.5; redundant-ID filtering. | **ADOPT** verbatim (free, from the corpus page, directly applicable to PDPs) |
| Gulhane et al., "Exploiting content redundancy for web information extraction" (PVLDB 3(1), 2010) | Redundant content across page regions bootstraps extraction. | **ADOPT** as the reconciliation signal (see section 7) |
| WADaR: joint wrapper and data repair (Ortona, Orsi, Buoncristiano, PVLDB 2015) | Wrappers plus data repair using off-the-shelf entity recognizers. | **EXPERIMENT** (repair use only) |

Dropped rather than cited with numbers: Thresher (Huggins/Adamic) and "minimal tree pattern" (Scalpel) could not be verified in this pass and are not cited above. The documented SWDE ceiling also shows why model-free is the right v1: Render-Full/VIPS-style systems reach ~84-88 on SWDE while MarkupLM reaches 85.71-97.37, but WCXB shows the real gap is structured page types, where no DOM-only system beats 0.68 F1 on products and JSON-LD content is invisible to them.

**Verdict for the in-house e-commerce extraction engine: ADOPT DEPTA + WDC heuristics.** Record segmentation (repeated-subtree detection by DOM signature: hash tag/class/child-count signature, group repeats, pick the deepest level with >=2 matches) plus subtree alignment (Zhai-Liu partial alignment, simplified) is the entire listing-page strategy, and it is 200-400 lines. The WDC heuristics handle the product-detail-page case (one main entity, recommendations around it) for free.

## 7. Price and title evidence reconciliation, sale-vs-list conflicts

**The conflict semantics.** There is no universal list-price vocabulary; each ecosystem names it differently, and the rule is always the same: the selling price is the current price, and a strikethrough/reference price exists only to show a discount.

| Source | Selling price | List/reference price | Conflict rule |
|---|---|---|---|
| Google Merchant Center | `price` | `sale_price` must be **less than** `price`; when on sale with no sale_price attribute, submit the sale price as `price` (i.e., keep `price` = full price) | sale < price always |
| Shopify | `price` | `compare_at_price` (+ `_min/_max` variants) | compare_at_price > price means on sale |
| WooCommerce Store API | `prices.price` | `prices.regular_price`, plus `on_sale` | on_sale implies sale_price < regular_price |
| Amazon SP-API (productPricing_2022-05-01 model) | offer price | `referencePrices` (confirmed in the official model JSON) | reference price is a comparison, not a transaction price |
| Diffbot | `offerPrice` only | none published | no list price available |
| WDC corpus | `price` only | none | WDC cannot teach list prices |

**Prior art.**

- Domain semantics: the Google Merchant Center rules (sale price must be less than price, https://support.google.com/merchants/answer/6324471) are the de facto standard retailers follow; the Amazon SP-API model uses `referencePrices`; Shopify and WooCommerce both expose the pair explicitly. Any SEE reconciliation layer must encode sale < list as a hard constraint and treat "sale > list" as a data error, not a discount.
- Academic: Zhai-Liu DEPTA aligns fields across record subtrees; Gulhane et al. (PVLDB 2010) exploit cross-region redundancy to decide field values; WADaR (PVLDB 2015) performs joint wrapper and data repair. These are the three works that tell you *how* to reconcile, not *what* to trust. Standard data-fusion conflict resolution (priority/most-frequent/provenance-weighted voting, as in Mannheim's WDI data-fusion teaching material) supplies the voting function.

**The reconciliation rule set the in-house e-commerce extraction engine should implement (evidence-backed):**

1. **Inversion check:** if extracted sale_price >= regular_price (Shopify compare_at_price <= price, WooCommerce on_sale with equal prices), emit a warning and set on_sale = false. Never derive a discount from an inverted pair.
2. **Precedence for the same field:** JSON-LD/schema.org > og:title > `<title>` for titles; structured offer price > visible price > strikethrough price for prices. Rationale: WCXB's product-page analysis shows product descriptions and pricing often live in JSON-LD rather than visible DOM, and "content encoded in JSON-LD structured data is invisible to DOM-only extractors".
3. **Cross-region redundancy vote:** the Gulhane-style signal. If title/price appears in both JSON-LD and the visible DOM, that agreement raises confidence; disagreement falls to rule 2, not to averaging.
4. **Provenance on every field:** attach source (json-ld/microdata/og/dom/platform-api), extract timestamp, and method. Reconciliation needs a winner and a loser trail.
5. **Cluster-based agreement:** WDC's ID-cluster method (group offers by GTIN/MPN/sku; 6.9% noise in small clusters) is the right way to reconcile *across sources* for the same product, with provenance weights standing in for source trust.

**Verdict: ADOPT.** No single paper solves price reconciliation; the rule set above is assembled from verified domain semantics (Google, Amazon, Shopify, WooCommerce) plus Gulhane/WADaR/DEPTA for the mechanism. This is where the in-house e-commerce extraction engine can actually beat DOM-only extractors, because the conflict rules are cheap and the competitors do not implement them.

## 8. Top 5 techniques the in-house e-commerce extraction engine should steal (ranked)

1. **JSON-LD/schema.org-first product extraction with DOM fallback.** Highest leverage, lowest cost. WCXB's product-page result is the justification: best F1 on products 0.670, worst 0.464, and "content encoded in JSON-LD structured data is invisible to DOM-only extractors". SEE should try structured data before any DOM heuristic, and merge both.
2. **Record segmentation + partial subtree alignment (DEPTA) for listing/collection pages**, plus WDC's main-entity heuristic (description 2.5x the mean of the rest) for product-detail pages. This is the entire "which DOM region is the product" problem, in ~300 lines, no training.
3. **Cross-region redundancy reconciliation with hard conflict rules** (sale < list; precedence JSON-LD > og > title; provenance tagging). Cheap, unimplemented by competitors, and directly produces the evidence trail that "evidence reconciliation" in the SEE plan is about.
4. **Keyless platform feeds as cross-check sources and as labeled data**: Shopify `compare_at_price` (list price) and WooCommerce Store API `on_sale`/`regular_price`/`sale_price`. They give near-free gold labels for sale-vs-list conflicts, and `global_unique_id`/SKU give WDC-style clustering keys.
5. **Product-ID-first clustering (WDC method) with provenance weighting** to reconcile the same product across pages and sources, so the engine's evidence reconciliation is per-product rather than per-page. Combine with rule 3 so list prices and titles are reconciled within a cluster, not in isolation.

**What was skipped or not verified this pass:** Thresher and Scalpel (no verifiable primary sources within the timebox, so not cited); `/wp-json/wp/v2/products` keyless availability on WooCommerce sites (unverified, treat as runtime check); `/products.json` pagination limits (widely observed, not officially documented); SWDE and WDC data licenses (no explicit license found on the fetched pages, so nothing here authorizes redistribution).

## Sources (all fetched 2026-12-26)

- SWDE mirror and stats: https://github.com/woailaosang/swde ; expanded labels: https://www.colinlockard.com/expanded_swde.html
- SWDE benchmarks (MarkupLM README, official table): https://raw.githubusercontent.com/microsoft/unilm/master/markuplm/README.md ; MarkupLM paper: https://aclanthology.org/2022.acl-long.420/
- DOM-LM: https://arxiv.org/abs/2201.10608
- WDC V2020: https://webdatacommons.org/largescaleproductcorpus/v2020/ ; WDC V2.0: http://webdatacommons.org/largescaleproductcorpus/v2/ ; WDC Products benchmark: https://webdatacommons.org/largescaleproductcorpus/wdc-products/
- WCXB benchmark paper: https://arxiv.org/abs/2605.21097 (2,008 pages, 7 page types, products 119 pages, F1 0.464-0.670 on products, CC-BY-4.0)
- extruct: https://github.com/scrapinghub/extruct (LICENSE = 3-clause BSD), PyPI 0.18.0 deps, issues #193/#198, rdflib perf: https://github.com/RDFLib/rdflib
- Shopify: https://shopify.dev/docs/api/ajax and https://shopify.dev/docs/api/ajax/reference/product ; admin rate limits: https://shopify.dev/docs/api/admin-rest/usage/rate-limits
- WooCommerce: https://developer.woocommerce.com/docs/apis/store-api/ and .../resources-endpoints/products/
- Diffbot: https://www.diffbot.com/docs/extract/product ; 2013 launch release: https://www.diffbot.com/company/press/2013-07-31-diffbot-releases-product-extraction-api
- Wrapper induction: DEPTA (https://www.cs.uic.edu/~liub/WebDataExtraction/IEEE-TKDE-DEPTA-2006.pdf), RoadRunner (https://rmarcus.info/dbscholar/papers/hbdba100378cdcac0), VIPS (https://www.microsoft.com/en-us/research/wp-content/uploads/2016/02/tr-2003-79.pdf), Gulhane PVLDB 2010 (https://dl.acm.org/doi/10.1145/1772690.1772826), WADaR PVLDB 2015 (researchgate.net/publication/290654820)
- Price semantics: Google Merchant Center https://support.google.com/merchants/answer/6324471 ; Amazon SP-API model https://raw.githubusercontent.com/amzn/selling-partner-api-models/main/models/product-pricing-api-model/productPricing_2022-05-01.json (referencePrices confirmed)
