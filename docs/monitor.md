# Monitoring: cron re-crawl + change digest

The monitor is two `crawl` calls over one URL list:

1. re-crawl with `--cache-mode miss_only`, the only mode where the crawler
   compares the fresh body against the stored one and writes `changed` plus
   the field-level `changes` into the result row. `read_write` replays the
   old body forever and reports nothing.
2. report with `--mode digest`, which reads the cache's index and result rows
   and prints a compact digest. It does not crawl and does not touch the
   network.

## Setup

A persistent cache directory, because the default lives under the temp dir
(`$TMPDIR/crawl-cache`) and a temp-dir cache loses its baseline on reboot:

```sh
export CRAWL_CACHE_DIR=/srv/crawl/cache
```

A URL list, one URL per line, in `/srv/crawl/urls.txt`:

```text
https://example.com/pricing
https://example.com/status
https://example.com/docs
```

## Cron one-liner

Daily at 06:17 local cron time: re-crawl, keep the JSON diff log, then digest and mail it.

```cron
PATH=$HOME/.local/bin:/usr/bin:/bin
17 6 * * * cd /srv/crawl && CRAWL_CACHE_DIR=/srv/crawl/cache crawl $(tr '\n' ' ' < urls.txt) --cache-mode miss_only --mode changes >> changes.jsonl; CRAWL_CACHE_DIR=/srv/crawl/cache crawl $(tr '\n' ' ' < urls.txt) --mode digest > digest.txt && mail -s "crawl digest $(date +\%F)" ops@example.com < digest.txt
```

- The PATH line is required: `uv tool install` puts `crawl` in `~/.local/bin`,
  which is not on cron's default PATH.
- `CRAWL_CACHE_DIR` is set inside the job because cron does not inherit shell
  exports; without it the cache falls back to the temp dir and change
  baselines reset on reboot.
- `;` before the digest: `crawl` exits nonzero when any URL fails, and `&&`
  would silently kill the report on one dead URL.
- The digest step needs `mail` and a configured MTA.

Reading the output:

- `--mode changes` prints one JSON line per URL; the row's `fields` hold the
  field-level from/to diff and are empty when nothing changed (first run
  included: that run stores the baseline).
- `--mode digest` prints the human report, for example:

```text
crawl digest: 2 urls
changed=true   https://example.com/pricing
  text: from '$49/mo' to '$59/mo'
  title: from 'Pricing' to 'Pricing - Updated'
changed=false  https://example.com/status
```

- `changed=?` means the URL has an index row but its result row could not be
  found. Digest rebuilds the result key with the CLI defaults (no query text,
  the default deadline). To resolve the line, crawl with the same defaults.
- `not seen` means the cache has no index row for that URL at all.
- Run the digest alone at any time: `crawl $(cat urls.txt) --mode digest`.

## Incremental frontier

`--frontier` uses the same persisted index rows. The first run downloads
every discovered page. Later runs revalidate each known URL with one HEAD
against the stored `ETag`/`Last-Modified` and take the network only for URLs
that are new or whose validators moved; unchanged URLs replay from the
result cache. Origins that expose no comparable validators are replayed, not
guessed, so use `--cache-mode miss_only` when every URL must be checked.
