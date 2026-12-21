# CESNET-TLS-Year22 per-packet TLS payload sizes (PPI `ppi_size`, uint16)

**Material.** CESNET-TLS-Year22 holds 507,739,073 TLS-over-TCP flows (dst port 443)
observed on the CESNET2 national research backbone over 2022. CESNET's `ipfixprobe`
flow exporter with the PPI (per-packet information) plugin recorded them. For each
flow, the PPI keeps the first ≤30 packets that carry a TCP payload, and for each of
those packets it stores the direction, the inter-packet time and the **L4 payload
size in bytes**. This recipe collects only the payload sizes, `ppi_size`.

One sample is **one daily collection file**, the upstream publication unit (one
daily ipfixprobe export). It holds the `ppi_size` values of every flow of that day,
flow after flow in file row order, packets in PPI order within each flow, stored as
little-endian `uint16`.

| | |
|---|---|
| series | `ppi_size_u16` (single primary series, uint16 LE) |
| samples | 20 collection days |
| values | 373,282,059 (7.6–38.5 M per day; 0.50–2.61 M flows per day) |
| primary bytes | 746,564,118 |
| projected download | 481,786,479 B (footers + `ppi_size` + `ppi_len` chunks only) |
| value range | 1–1460 (1460 = 1500 B MTU − 20 B IPv4 − 20 B TCP) |

## Source and license

- Official dataset: Zenodo record 10608607, <https://doi.org/10.5281/zenodo.10608607>,
  by Hynek, Luxemburk, Pešek, Čejka and Šiška (CESNET). DataCite `rightsList`:
  *Creative Commons Attribution 4.0 International* (`cc-by-4.0`).
- Paper: Luxemburk, J. et al., *CESNET-TLS-Year22: A year-spanning TLS network traffic
  dataset from backbone lines*, Scientific Data 11 (2024),
  <https://doi.org/10.1038/s41597-024-03927-4>.
- Access path: the Hugging Face parquet conversion
  [`Lystea/CESNET-TLS-YEAR22-PARQUET`](https://huggingface.co/datasets/Lystea/CESNET-TLS-YEAR22-PARQUET),
  pinned at revision `bc3e2a48158d481837c9a9427c2de8f747001e7a`. It was converted from
  the cesnet-datazoo ORIG HDF5 database and is published as `license: cc-by-4.0`: "Source dataset © CESNET, published under
  CC-BY-4.0; this conversion keeps that license." Zenodo returns HTTP 403 through this
  environment's proxy (checked 2026-12-20), which is why the HF copy is used. The
  conversion trims PPI arrays to their true `PPI_LEN`, so no storage padding remains.

## Day selection (`days.tsv`, produced by `discover.sh`)

The 357 day files are sorted by name, and the recipe takes every 18th, starting at the 10th
(`D20220110`). Because 18 days is not a multiple of 7, the selection rotates through
weekdays and weekends: 20 days from 2022-01-10 to 2022-12-23. Two of the 357 files,
`D20221115` and `D20221219`, are the only ones whose footer statistics show a `ppi_size`
above 1460 (max 1480, in 3 of 1,202 row groups; survey of all footers on 2026-12-20).
They are excluded, and a selected excluded file is replaced by the next file. This
changed only `D20221115` → `D20221116`. The recipe keeps one strict physical bound
(1460) instead of widening it to admit a handful of out-of-MTU values, and it never
clips them.

For each day, `days.tsv` pins the file size, the LFS sha256, the footer length and sha256,
the row count, the row-group count, the `ppi_size` leaf count and the projected chunk
bytes.

## Pipeline

- `download.sh` (curl only) works through each pinned day:
  1. It sends a HEAD request to the resolve URL and requires `X-Linked-Size` and `X-Linked-ETag`
     (the LFS sha256) to equal the pins.
  2. It range-GETs the 8-byte trailer, then the footer. The footer length and sha256 must
     match the pins.
  3. It range-GETs the `ppi_size.list.element` and `ppi_len` column chunks of every row group.
     Every response must be HTTP 206 with exactly the requested length and
     `Content-Range: bytes a-b/<pinned size>`.
  4. It runs `cesnet_ppi.py check`, a full decode with all the semantic checks below, and
     writes `check.json` with the stream sha256.
- `build.sh` runs only offline. It runs the synthetic self-test, then decodes every day again and writes
  `samples/<id>/ppi_size_u16/D<YYYYMMDD>.bin`, `index/<id>/samples.jsonl` and
  `filtered/<id>/build_stats.json`.
- `verify.sh` decodes every day again, compares the bytes with the sample file and with the
  download-time sha256, and recomputes every index field. It rejects degenerate samples:
  fewer than 500 distinct values, one value covering 80% or more, fewer than 20% of values
  above 255, or any value outside 1..1460. It also checks the manifest totals and the floors.

Decoder (`scripts/cesnet_pq.py`): pure standard-library Python 3.14. It parses the Thrift
compact footer and page headers and decompresses ZSTD with `compression.zstd`. It reads
PLAIN dictionary pages and RLE_DICTIONARY or PLAIN data pages (DATA_PAGE v1 and v2) and
decodes the repetition and definition levels. `ppi_size` is
`optional group (LIST) / repeated group list / optional int32 element`, so its max
repetition level is 1 and its max definition level is 3. Only leaves with def == 3 carry
values. `scripts/selftest_cesnet_pq.py` builds a synthetic parquet file with these exact
shapes, all page kinds, and bit-packed and RLE runs. The decode must reproduce it exactly,
and zero values, values > 1460, empty lists, null lists, null elements, shifted flow
boundaries and corrupted chunks must all be rejected.

Semantic checks per row group, all fatal:
- `ppi_len` has no nulls and lies in 1..30.
- Every `ppi_size` definition level is 3, and the def==3 count equals
  `num_values − null_count`.
- The number of list starts (rep == 0) equals `num_rows`, and each list length equals that
  row's `ppi_len`.
- The leaf count equals `sum(ppi_len)`.
- 1 ≤ value ≤ 1460.

A probe of `D20220110` gives 1,429,834 flows and 21,362,853 values, 1,460 distinct.
62.0% of the values are above 255, and the most common value is 1460 at 6.9%.

## Notes and caveats

- **Natural record.** One flow holds at most 30 values, below the median floor, so the
  sample is the daily collection file. That file is the upstream release unit (one
  ipfixprobe export per UTC day), not a grouping by label or class. Flows are not regrouped
  by service label.
- **Width.** The values are native integers up to 1460. 62% of them exceed 255, so the
  data genuinely needs 16 bits.
- Only `ppi_size` is emitted. `ppi_len` is fetched for cross-checks only. Direction,
  timing, push flags, histograms, IPs, ports, SNI and labels are never downloaded.
- The bytes come from a third-party format conversion of the official release. The values
  are the upstream ones, and the day files and row counts match the paper's 507,739,073
  flows over 357 days.
