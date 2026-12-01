# Backblaze Drive Stats: Seagate Exos SMART lifetime LBA counters (uint64)

Per-drive SMART raw counters from Backblaze's daily hard-drive fleet snapshots:

- attribute 241 raw, **Total LBAs Written**
- attribute 242 raw, **Total LBAs Read**

Both are lifetime counters kept by the Seagate firmware in 512-byte LBA units.
The recipe covers two Seagate Exos enterprise models, ST12000NM0008 and
ST16000NM001G. Most values range from about 1e8 to 2e12 (27-41 bits; realized max
1,926,451,608,688), so 32 bits is not enough. A handful of drives report 0, kept as reported. They are stored unchanged as little-endian `uint64`.

## Source and rights

- Page: <https://www.backblaze.com/cloud-storage/resources/hard-drive-test-data>
- Bucket: `https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data/data_Q<q>_<yyyy>.zip`.
  There is one zip per quarter, and each zip holds one CSV per day covering the whole fleet.

Terms, verbatim from the page (section "How you can use the Drive Stats data",
fetched 2026-11-30):

> The Drive Stats dataset is open source and available for you to download below, all we ask is is the following:
> - Cite Backblaze as the source if you use the data,
> - Accept that you are solely responsible for how you use the data,
> - You may sell derivative works based on the data, but
> - You can not sell the data itself to anyone; it is free.

These are custom terms, not an SPDX license. Use is free with attribution, and
derivative works may be sold; the only restriction is that the raw data itself
may not be sold. This recipe cites Backblaze. It redistributes no raw data: it
contains only scripts that fetch from Backblaze's own bucket. It does not sell
the data or offer it for sale.

## Scope

- The snapshots are the files for **day 01 of each month**, from 2019-11-01 to 2026-09-01:
  83 daily members drawn from 28 quarterly zips (Q4 2019 to Q3 2026).
  - Using one day per month means no two samples come from consecutive days.
  - 2019-11 is the first month in which ST12000NM0008 appears; probes found none on 2019-10-01.
- There are four series, one per (model, attribute) pair:

  | series | model | column |
  |---|---|---|
  | `lba_written_st12000nm0008` | ST12000NM0008 | `smart_241_raw` |
  | `lba_read_st12000nm0008` | ST12000NM0008 | `smart_242_raw` |
  | `lba_written_st16000nm001g` | ST16000NM001G | `smart_241_raw` |
  | `lba_read_st16000nm001g` | ST16000NM001G | `smart_242_raw` |

- **One sample** holds every kept value of one series on one snapshot day, in
  source CSV row order. For ST12000NM0008 that is about 19k drives (2021-01-01: 19,287).
- A (model, attribute, day) group is emitted only when it has at least 1,000
  kept values.
  - ST16000NM001G had only 20-60 drives until its fleet rollout, so its series starts later than ST12000NM0008's, at 2021-02-01 (1,199 drives).
    The source drops back to 59 matching rows on 2021-03-01, so that month is skipped as well. Its series has 67 months.
  - Skipped groups are listed in `index/<id>/build_report.jsonl`.
- Vendors are never mixed. WDC, HGST and Toshiba encode 241/242 differently or
  not at all. Other Seagate models are excluded so that each series is one
  drive population.

## Realized output

| series | samples | months | values | bytes |
|---|---|---|---|---|
| `lba_written_st12000nm0008` | 83 | 2019-11-01..2026-09-01 | 1,517,648 | 12,141,184 |
| `lba_read_st12000nm0008` | 83 | 2019-11-01..2026-09-01 | 1,517,648 | 12,141,184 |
| `lba_written_st16000nm001g` | 67 | 2021-02-01..2026-09-01 (no 2021-03) | 1,643,798 | 13,150,384 |
| `lba_read_st16000nm001g` | 67 | 2021-02-01..2026-09-01 (no 2021-03) | 1,643,798 | 13,150,384 |

In total there are 300 samples and 50,583,136 bytes, with 1,199 to 35,321 values per sample.
1,652 blank cells were skipped across all samples, and no values were rejected as non-integer or >= 2^48.

## Download (bounded range fetch)

The quarterly zips are 0.6-2.1 GB each, and none is downloaded whole.

1. `discover.sh` makes small metadata probes and pins everything in `scripts/members.tsv`. For each zip, it:
   - HEADs the zip;
   - range-GETs the last 256 KiB, which contains the EOCD and the central directory;
   - parses that tail (zip64-aware) and skips `__MACOSX/._*` entries;
   - range-GETs 1 KiB at each chosen member's local header to learn the exact header length.

   The table records the member name, central-directory CRC32, sizes, offset, header length and exact byte range.
2. `download.sh` fetches exactly those ranges: local file header plus deflated bytes.
   - Total: **934,288,493 bytes** for 83 members, 7-23 MB each.
   - Each range must come back as HTTP 206 with a Content-Range whose total equals the pinned zip size. If the zip was re-uploaded, the script aborts rather than mixing versions.
   - It then checks the exact length and local-header name and length, inflates the whole member, and checks the uncompressed size, the CRC32 against the central directory, and the CSV header.
   - Partial ranges resume. The script uses curl with stall-based limits, and no hard timeout.
   - Members flagged with a data descriptor (bit 3) are sized from the central directory, so the descriptor is never needed.

## Build and verify

- `build.sh`:
  - stream-inflates each member and recomputes CRC32;
  - finds `model`, `smart_241_raw` and `smart_242_raw` **by header name** in every member, because the schema grows from 131 columns (2019-2020) to 149, then 193, then 197;
  - keeps rows whose stripped `model` equals the target model exactly.
  - Cell handling:
    - blank cells are skipped and counted, never zero-filled;
    - non-integer cells and values ≥ 2^48 are rejected and counted;
    - every kept cell is `int()`-parsed and packed as `<Q`.
  - Output files are `samples/<id>/<series>/<YYYY-MM-01>.bin`.
  - The index rows carry the standard fields plus the date, model, source column and member, min/max, and the skip/reject counts.
- `verify.sh` re-derives every sample independently:
  - whole-buffer inflate with CRC32;
  - a full `csv.reader` parse;
  - the same policy and the same 1,000-value rule.

  It compares the bytes exactly, and checks the index fields and min/max, that every file is indexed, distinctness (at least 50% distinct values, not constant), at least 5 samples per series, the floors, the 1 GB cap, and the manifest totals.

## Caveats

- Monthly snapshots repeat largely the same drives in a similar row order. The
  counters only grow, so consecutive monthly samples of one series are
  correlated, but they are not duplicates.
- Extraction ratio: the output keeps about 4-5% of the transferred bytes, because each member
  carries about 190 columns for the whole fleet of 125k-330k drives. No leaner public anonymous source
  exists: the Iceberg mirror requires access keys.
- The transfer is about 0.93 GB, somewhat above the screener's soft target of
  about 0.8 GB. The overshoot comes from the 2026 members, which are about 20 MB each
  (about 11 MB in 2024-2025). They were kept so the scope runs to the latest
  published quarter.
