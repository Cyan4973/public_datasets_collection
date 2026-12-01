# Backblaze Drive Stats Seagate SMART lifetime LBA counters uint64 development

## Outcome

Accepted `backblaze_drivestats_seagate_smart_lba_counters_u64`.

The family holds the per-drive lifetime counters that Seagate Exos firmware keeps in SMART attribute 241 raw (Total LBAs Written) and 242 raw (Total LBAs Read). They come from Backblaze's daily fleet snapshots. Each series is one drive model and one attribute; each sample is the column for one first-of-month snapshot.

There is no storage-device or SMART material anywhere in the local or downstream corpus. This is a new source and a new quantity at 64 bits. It is not a new modality, because cumulative counters such as cesnet traffic bytes already exist.

## Source and rights

- **Source:** the Backblaze Drive Stats quarterly zips at `https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data/data_Q<q>_<yyyy>.zip`. There are 28 zips, Q4 2019 to Q3 2026.
- **Fetched:** 83 first-of-month CSV members, each a local header plus deflated data. That is 934,288,493 bytes in total; no zip is fetched whole.
- **Pinning:** `scripts/members.tsv` pins each member's central-directory CRC32, sizes, offset, header length and byte range, and each zip's total size. A re-uploaded zip aborts the download.
- **License:** Backblaze's custom Drive Stats terms. They are open and free to use if you cite Backblaze and accept responsibility for your use. Derivative works may be sold; the data itself may not be sold. I confirmed the terms on the dataset page, and they apply to the zips linked from it. The recipe redistributes no data, and training a compressor is derivative use.
- **Privacy:** the data describes hardware only. Serial numbers are not emitted.

## Shape and conversion

- **Natural record:** one daily fleet CSV, restricted to one model. A sample is that model's `smart_241_raw` or `smart_242_raw` column for day 01 of a month, in source row order. Taking one day per month avoids near-duplicate consecutive days.
- **Column lookup:** columns are found by header name, because the schema grows from 131 to 197 columns over the period. Rows must match the model exactly after stripping whitespace.
- **Conversion:** each cell is converted with `int()` and written as `<Q`, with no scaling or reordering.
- **Missing and invalid cells:** blank cells are skipped and counted, never zero-filled. Non-integer cells and values at or above 2^48 are rejected; there were none.
- **Floor:** a (model, attribute, day) group is emitted only if it has at least 1,000 values. For ST16000NM001G that drops the months before 2021-02 and 2021-03-01, which have only 20-60 source rows each (see `build_report.jsonl`).

## Accepted output

| series | samples | months | values | bytes | max |
|---|---|---|---|---|---|
| lba_written_st12000nm0008 | 83 | 2019-11-01..2026-09-01 | 1,517,648 | 12,141,184 | 228,508,601,279 (38 b) |
| lba_read_st12000nm0008 | 83 | 2019-11-01..2026-09-01 | 1,517,648 | 12,141,184 | 1,294,392,968,622 (41 b) |
| lba_written_st16000nm001g | 67 | 2021-02-01..2026-09-01, no 2021-03 | 1,643,798 | 13,150,384 | 369,277,495,737 (39 b) |
| lba_read_st16000nm001g | 67 | 2021-02-01..2026-09-01, no 2021-03 | 1,643,798 | 13,150,384 | 1,926,451,608,688 (41 b) |

- Primary samples: 300
- Primary values: 6,322,892
- Primary bytes: 50,583,136
- Values per sample: 1,199 minimum, 19,699.5 median, 35,321 maximum
- Blank cells skipped in emitted samples: 1,650 (1,652 including groups below the floor)
- Aggregate SHA-256 of the sample bytes, concatenated in sorted `sample_path` order: `363d8d1bb263283deb2ee4c1976d0575123abd36819f9ad7ab52fdbf5e22d647`

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it and it passed in about 2 minutes. It re-inflates every member in one buffer with a CRC32 check, parses the full CSV with `csv.reader`, and byte-compares all 300 samples, the index fields, min/max, distinctness and the manifest totals.
- **build.sh:** uses only local downloads.
- **Independent decode:** I wrote my own raw-deflate and `csv.DictReader` decode. It reproduced `2024-01-01` lba_read_st16000nm001g (27,432 values) and `2020-06-01` lba_written_st12000nm0008 (14,893 values) byte for byte. Both members do contain the `smart_241_raw` and `smart_242_raw` columns.
- **Bytes:**
  - Width is honest: 95.5–99.2% of values per series are at least 2^32. All values are below 2^41, inside the 48-bit SMART field.
  - Distributions are lognormal-like and bimodal, separating new from long-serving drives. Read counts run 3-5x higher than written, which fits the Backblaze workload.
  - The largest share any single value takes in a sample is 0.25%. The written series contain 99 zeros, from fresh drives.
  - No two sample files are identical.
  - Consecutive months share no identical values, and xz gains nothing from compressing month B after month A, so the monthly samples are not near-duplicates.
- **Rights:** I fetched the terms page myself; the quote matches. Custom terms like these have been accepted before (Citi Bike, Binance, GDELT). No credentials appear in any script.
- **Novelty:** `novelty.py --url/--terms/--vocabulary/--type` shows no storage or SMART family locally, downstream or in the registry. Measured breadth is OK, with the nearest family at 0.061 (cesnet_ts24 institution bytes u64).
- **Volume:** only 5.4% of the transferred bytes are kept, which is tolerable here. 50.6 MB of signal is materially large, the transfer is bounded by range-fetching single members, and the only leaner mirror (Iceberg) needs access keys.
- **Documentation nits (no payload impact):**
  - Each series' `semantic_meaning` says "realized max 1,926,451,608,688". That is true only for lba_read_st16000nm001g; the table above gives the real maxima.
  - The ST16000NM001G series list source zips from Q4 2019 to Q4 2020 that contribute no emitted samples.
  - The README's "1,652 blank cells … across all samples" counts 2 cells from groups below the floor.
- **Optional growth:** the same members also carry ST12000NM001G (about 13k drives), ST14000NM001G (about 11k) and ST12000NM0007. They could be added later as extra per-model series at no extra transfer.
