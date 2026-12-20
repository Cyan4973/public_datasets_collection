# Flashbots Mempool Dumpster: Ethereum mainnet inclusion delay (ms), int32

This recipe collects, for every Ethereum mainnet transaction that the
[Flashbots Mempool Dumpster](https://mempool-dumpster.flashbots.net/index.html)
collectors saw in the public mempool and that was later included on-chain,
the **mempool-to-inclusion delay in integer milliseconds**:
`inclusionDelayMs = includedBlockTimestamp - timestamp` (block timestamp minus
first-seen receive time). One sample is one published UTC day file. It keeps
all included transactions in the published row order, which is receive-time
order, with no sorting.

The quantity is a 12 s slot-quantized waiting time. Inside one block the values
fall in a sawtooth (rows sorted by receive time share one block timestamp:
10835, 10829, 10722, ...). Transactions that waited many slots form a heavy
tail into hours. A small negative band (1.3-2.7 % of rows per day, down to
-11,982 ms) comes from block timestamps being the slot start. The source
column is INT64 and int16 cannot hold the values.

## Publisher inclusion cutoff (right-censored tail)

From 2023-09-25 on, each day file is published with inclusion resolved up to
a cutoff of about D+1 04:00 UTC: on the pinned days the largest included
block timestamp falls between D+1 02:02 and 04:04 UTC (all 98 days). A transaction first
seen on day D but included after the cutoff is published as not included
(height 0, delay 0) and is removed by the height filter. The tail is therefore
right-censored at about 4-28 h, depending on the time of day the transaction
was received; the largest delay is 100,678,451 ms (about 1.17 days). Both
scripts enforce this as a hard invariant: every included row's
`includedBlockTimestamp` must be before (D+1) 06:00:00 UTC, otherwise the
day fails. No pinned day fails, and the smallest margin is 1.9 h.

**Why 2023-08-08..2023-09-24 are excluded.** Those files were backfilled
retroactively in one pass with a single cutoff near 2023-09-24 17:56 UTC
instead of a per-day cutoff. Their delays run to 47 days, some beyond the
int32 range, and they keep transactions that later files record as not
included. On 2023-08-18..2023-08-30 they also disagree with the publisher's
own summaries. Mixing them in would put two censoring regimes into one
series, so the window starts at 2023-09-25.

## Scope

- Ethereum mainnet only, Mempool Dumpster schema as of late 2023.
- Every UTC day from 2023-09-25 to 2023-12-31: 98 days, listed in `days.tsv`
  (0.98-2.12 M parquet rows per day, 116.1 M in total).
- Realized: 98 samples, 92,156,939 int32 values, 368,627,756 bytes (median
  about 0.94 M values per day). There are no int32 drops
  (`processing.dropped_out_of_int32 = 0`). 3,663 values are a genuine 0 ms.

## Download: column projection, not whole files

Each daily parquet file is 0.6-1.4 GB because it carries raw transactions. The
CSV zips are about 100 MB per day. `download.sh` instead fetches by HTTP Range:

1. the exact footer tail of each day file, checked against the length and
   SHA-256 pinned in `days.tsv`. The footer pins every column-chunk offset and
   length.
2. only the `timestamp`, `includedAtBlockHeight`, `includedBlockTimestamp`
   and `inclusionDelayMs` column chunks of every row group: about 5 MB per day,
   520,949,216 bytes in total for the 98 days (the full parquet objects total
   about 82 GB).
3. the day's `_summary.txt` (about 4 KB).

It then decodes every page (gzip CRC, value counts against the footer) and
cross-checks the day against its summary: "Unique transactions", "Included
on-chain" and "Not included" must each match the parquet within 10 rows. On
all 98 pinned days they match exactly. It also applies the
cutoff bound above. Cached days are re-validated on every run. Hashes,
addresses, calldata and raw transactions are never downloaded.

The footers were inspected during discovery (`discover.sh`, metadata only:
HEAD plus a 64 KiB tail per day). The writer is `parquet-go`, and the projected
columns are REQUIRED INT64. Pages are GZIP-compressed (codec 2) DATA_PAGE with
PLAIN encoding, with no dictionary and no definition levels. Both scripts
reject anything else. The decoding uses only the Python standard library.

## Build and verify

- `build.sh` (`scripts/mdpq.py build`) keeps rows with
  `includedAtBlockHeight != 0`. It does not filter on delay != 0, because a
  genuine 0 ms delay is possible. It packs `inclusionDelayMs` as `<i`. A value
  outside int32, or an included block timestamp at or after (D+1) 06:00 UTC,
  is fatal. Nothing is dropped or clipped.
- `verify.sh` (`scripts/verify_delay.py`, a separate thrift and zlib decoder
  that does not import the build module) re-decodes everything. It enforces
  `delay == includedBlockTimestamp - timestamp` for every included row, and
  `delay == 0`, `includedBlockTimestamp == 0` for not-included rows. It
  re-applies the cutoff bound and the 10-row summary rule, treats any delay
  outside int32 as fatal, byte-compares each sample with the re-derived
  stream, and checks the index and the manifest scope (which must declare zero
  drops). It rejects tiny or degenerate samples.

```bash
bash staging/flashbots_mempool_dumpster_inclusion_delay_ms_i32/download.sh
bash staging/flashbots_mempool_dumpster_inclusion_delay_ms_i32/build.sh
bash staging/flashbots_mempool_dumpster_inclusion_delay_ms_i32/verify.sh
```

Logs are written under `.data/logs/flashbots_mempool_dumpster_inclusion_delay_ms_i32/`.

## License

CC0-1.0. The landing page reads: "The data is dedicated to the public domain
under the CC-0 license." The project README
(github.com/flashbots/mempool-dumpster) reads: "Data is published under the
CC-0 public domain license". `download.sh` re-checks the landing-page sentence.

## Caveats

- The tail is censored by the publisher's cutoff (see above), not by this
  recipe.
- The collector set (apool, bloxroute, chainbound, eden, infura, local,
  mempoolguru in 2023-10) can vary slightly from day to day. That shifts
  first-seen times by milliseconds, but it does not change the definition of
  the quantity.
- Column chunks have no published checksum. Integrity rests on the pinned
  footer SHA-256, the per-page gzip CRC32, the exact chunk lengths, the
  summary count cross-checks, and the arithmetic identity that verify enforces.
