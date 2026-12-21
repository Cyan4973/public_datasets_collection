# CESNET-QUICEXT-25 per-packet inter-packet times of QUIC flows (PPI `ppi_ipt`, ms, uint16)

**Material.** CESNET-QUICEXT-25 holds 194,296,462 QUIC flows observed on the CESNET3
100 Gb/s national research backbone from 2024-06-01 to 2025-05-31, with 1:100 flow
sampling. CESNET's `ipfixprobe` flow exporter recorded them with its PPI (per-packet
information) plugin. For each flow, the PPI keeps the first ≤30 packets, and for each
packet it stores the direction, the payload size and the **inter-packet time**: the
integer milliseconds since the previous packet of the same flow (0 for the first packet).
This recipe collects only the inter-packet times, `ppi_ipt`.

One sample is **one daily collection file**, the upstream publication unit (one daily
ipfixprobe export). It holds the `ppi_ipt` values of every flow of that day, flow after
flow in file row order, packets in PPI order within each flow, stored as little-endian
`uint16`.

| | |
|---|---|
| series | `ppi_ipt_ms_u16` (single primary series, uint16 LE) |
| samples | 24 collection days (the 1st and 15th of every month, 2024-06-01 … 2025-05-15) |
| values | 253,886,860 (0.36–24.4 M per day; 14,750–1,023,533 flows per day) |
| primary bytes | 507,773,720 |
| projected download | 196,026,092 B (footers + `ppi_ipt` + `ppi_len` chunks only) |
| value range | 0–64,999 ms (footer statistics of all 24 days) |

## Source and license

- Official dataset: Zenodo record 17249078, <https://doi.org/10.5281/zenodo.17249078>,
  *CESNET-QUICEXT-25: A year-long QUIC traffic dataset with EXTended attributes*, by
  Luxemburk, Hynek and Mücke (CESNET). DataCite `rightsList`:
  *Creative Commons Attribution 4.0 International* (`cc-by-4.0`), checked 2026-12-21.
- Paper: Mücke, J. et al., <https://doi.org/10.1145/3768988>.
- Access path: the Hugging Face parquet conversion
  [`Lystea/CESNET-QUICEXT25-PARQUET`](https://huggingface.co/datasets/Lystea/CESNET-QUICEXT25-PARQUET),
  pinned at revision `4180d7d97e440e7fdf9e43693e052509074999a4`. It was converted from
  the cesnet-datazoo ORIG HDF5 database, because the raw Zenodo parquet ships without PPI
  sequences. Its card front matter says `license: cc-by-4.0`, and the card states: "Source
  dataset © CESNET, published under CC-BY-4.0; this conversion keeps that license."
  Zenodo returns HTTP 403 through this environment's proxy, so the HF copy is used. The
  conversion trims PPI arrays to their true `PPI_LEN`, so no padding remains.

## Day selection (`days.tsv`, produced by `discover.sh`)

The rule is fixed: every day file dated the **1st or the 15th** of a month, 24 days in
total. Upstream collection gaps (2024-10-31, 2024-12-11..14) do not fall on a selected
date. If a selected date were missing, it would be skipped, not substituted. If a day
ever violated the exact-integer policy below, it would be listed in `EXCLUDE` in
`scripts/cesnet_ppi.py` and skipped; currently none is. Daily volume varies a lot
(1.5–91 MB day files). The smallest day, `D20240601`, holds 360,329 values, which is far
above the 1,000-value median floor. The next smallest, `D20250315`, holds 1,089,864
values. No day is excluded for size.

For each day, `days.tsv` pins the file size, the LFS sha256, the footer length and sha256,
the row count, the row-group count, the `ppi_ipt` leaf count and the projected chunk bytes.

## Pipeline

- `download.sh` (curl only) processes each pinned day:
  1. It sends a HEAD request to the resolve URL and requires `X-Linked-Size` and `X-Linked-ETag`
     (the LFS sha256) to match the pins.
  2. It range-GETs the 8-byte trailer, then the footer. The footer length and sha256 must
     match the pins.
  3. It range-GETs the `ppi_ipt.list.element` and `ppi_len` column chunks of every row
     group. Every response must be HTTP 206 with exactly the requested length and
     `Content-Range: bytes a-b/<pinned size>`.
  4. It runs `cesnet_ppi.py check`, a full decode with all the semantic checks below, and
     writes `check.json` with the stream sha256 and the per-day statistics.
- `build.sh` runs offline. It runs the synthetic self-test, decodes every day again,
  and writes `samples/<id>/ppi_ipt_ms_u16/D<YYYYMMDD>.bin`, `index/<id>/samples.jsonl` and
  `filtered/<id>/build_stats.json`. `build_stats.json` records, per day, the zero fraction,
  the share of values above 255, the distinct count, the maximum, the count of stored
  `-0.0` patterns, and the number of flows whose first IPT is non-zero.
- `verify.sh` decodes every day again. It re-checks the conversion through a second path:
  it reinterprets the raw binary32 patterns as `array('f')` and requires `float == uint16`
  element by element. It compares the bytes with the sample file and with the
  download-time sha256, and recomputes every index field. It rejects degenerate samples:
  fewer than 500 distinct values, one value covering 80% or more, a maximum ≤ 255, or fewer
  than 0.5% of values above 255. It also checks the manifest totals and the floors.

Decoder (`scripts/cesnet_pq.py`): this is the pure standard-library Python 3.14 reader of the
accepted `hf_cesnet_tls_year22_ppi_packet_payload_size_u16` recipe, copied so the
recipe stays self-contained and extended with **FLOAT leaves**. FLOAT values go through the
same 4-byte PLAIN and dictionary paths, but they are returned as raw binary32 bit patterns
(`array('I')`), so `-0.0`, NaN and non-integers stay visible to the converter. `ppi_ipt` is
`optional group (LIST) / repeated group list / optional float element`, so its max
repetition level is 1 and its max definition level is 3.
`scripts/selftest_cesnet_pq.py` builds a synthetic parquet file with these exact shapes,
all page kinds (dictionary, v1/v2, RLE_DICTIONARY/PLAIN, bit-packed and RLE runs), and
both +0.0 and −0.0. The decode must reproduce it exactly. The self-test also checks that
the following are rejected:
- 1.5, NaN, +inf, −1.0, 65536.0 and denormals, both with and without footer statistics
- empty lists, null lists and null elements
- shifted flow boundaries and `ppi_len` 31
- structurally corrupted chunks

### Integer conversion (exact or fatal)

The parquet stores `ppi_ipt` as FLOAT, but ipfixprobe exports integer milliseconds.
The converter checks each distinct bit pattern once:
- `0x00000000` and `0x80000000` (−0.0) map to 0.
- Every other pattern must be a finite, positive, integer-valued float ≤ 65535.

If any value fails, the whole day is rejected. Nothing is rounded, clipped or dropped. The
footer statistics show a minimum of `-0.0` on every row group. This is the parquet-writer
convention for a zero minimum on float columns: the decoded chunks of the two probed days
contain no stored `-0.0` pattern. `build_stats.json` reports the count for every day.

Semantic checks per row group, all fatal:
- `ppi_len` has no nulls and lies in 1..30.
- Every `ppi_ipt` definition level is 3, and the def==3 count equals
  `num_values − null_count`.
- The number of list starts (rep == 0) equals `num_rows`, and each list length equals that
  row's `ppi_len`.
- The leaf count equals `sum(ppi_len)`.
- The value policy above holds.

## Probe results (author phase, 2026-12-21)

The full chunks of the two smallest selected days were range-fetched (about 1.2 MB)
and decoded end to end with this recipe's code:

| day | flows | values | zero frac | > 255 frac | distinct | max | flows with first IPT ≠ 0 | stored −0.0 |
|---|---|---|---|---|---|---|---|---|
| 2024-06-01 | 14,750 | 360,329 | 0.5243 | 0.0308 | 4,437 | 64,982 | 0 | 0 |
| 2025-03-15 | 45,094 | 1,089,864 | 0.5218 | 0.0324 | 7,909 | 64,993 | 0 | 0 |

The scout decoded `D20250501` (6.46 M values): 52.1% zeros, 1.86% above 255, max 64,999.
On `D20250315`, the most common values are 0 (52.2%), 1 (12.5%), 2 (4.5%), 3 (2.2%),
and then a slowly decaying body. Compression ratios: zlib-9 3.33x, xz 4.14x.
The first IPT of each flow was 0 in every probed flow. That 0 is kept, not stripped,
because it is part of the upstream PPI sequence. It accounts for 1/`ppi_len` of each
flow's values, about 4% overall. The full per-day statistics are produced by `build.sh`.

## Notes and caveats

- **Natural record.** One flow holds at most 30 values, below the median floor, so the
  sample is the daily collection file, as in the accepted TLS-Year22 `ppi_size` recipe.
  That file is the upstream release unit, not a grouping by label or class, and flows
  are not regrouped by `label_service`.
- **Width honesty.** The values are native integers up to just below 65,000 ms. Only
  about 2–3% of them exceed 255, and over half are 0. The high byte carries a genuine
  heavy tail (idle gaps, keep-alives, retransmission timeouts), not a body above 255.
  Squeezing the values into 8 bits would require clipping or a remap. This tail-heavy
  16-bit profile is the main risk for a strict width-honesty reading.
- **Strict v2 neighbours.** The nearest local families are the accepted
  `hf_cesnet_tls_year22_ppi_packet_payload_size_u16` (same exporter, different
  dataset and quantity: payload sizes 1–1460 with 62% above 255, MSS spikes), and
  zero-heavy u16 delta or count families such as MIDI delta ticks or UMI counts. Here
  the data has no tick lattice and a smooth, geometric-like body from 1 ms.
- Only `ppi_ipt` is emitted. `ppi_len` is fetched for cross-checks only. Sizes,
  direction, push flags, histograms, IPs, ports, SNI and labels are never downloaded.
- The bytes come from a third-party format conversion of the official release. Day files
  and the 194,296,462-row total match the HF card's description of the upstream release.
