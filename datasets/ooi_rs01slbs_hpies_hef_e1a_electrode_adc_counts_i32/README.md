# OOI Slope Base HPIES horizontal electric field, electrode e1a raw ADC counts, int32

Native integer ADC counts of electrode channel **e1a** of the horizontal
electric field (HEF) sensor of the UW-APL HPIES (Horizontal Electric Field,
Pressure and Inverted Echo Sounder) `HPIESA101`. The instrument sits on the
OOI Cabled Array Slope Base seafloor node RS01SLBS-LJ01A, at about 2,900 m.
The HEF measures the motional-induction voltage of seawater moving through
the geomagnetic field, across Ag-AgCl electrode pairs. Every few minutes a
motor swaps the electrodes to cancel electrode drift: the `#3__HE05 E/f a/b`
headers mark these half-cycles. Each day therefore holds blocks of about 265
records (DE index 9 … 2649 in steps of 10). The blocks show plateaus,
switching transients and noise on a deployment-dependent ADC offset.

One series, one little-endian int32 sample per complete UTC-day port-agent
file, values in file order:

| series | source field | meaning |
|---|---|---|
| `hef_e1a_electrode_adc_counts_i32` | 3rd integer of `#3__DE <index> <e1c> <e1a> <e1b> <e2c> <e2a> <e2b>*<crc>` | HEF electrode channel e1a, raw ADC counts |

- Source: <https://rawdata.oceanobservatories.org/files/RS01SLBS/LJ01A/HPIESA101/>
  (OOI raw archive, one port-agent file per UTC day, anonymous HTTPS).
- License: OOI Data Use Policy 1102-00010, section 4.1: a broad written grant
  to use, copy, redistribute and create derivative works, plus NSF/OOI
  attribution under 1102-00020. These are the same terms and the same archive
  as the accepted `ooi_*` recipes. Policy PDF sha256 `52dc5db1…990d2`,
  re-fetched 2026-12-23, unchanged.

## Field names and CRC (confirmed against the OOI driver)

The OOI instrument driver `mi-instrument`
(`mi/instrument/uw/hpies/ooicore/driver.py`, `HEFDataParticle`) parses
`#3__DE` with seven integers: `index, channel_1 … channel_6`. It maps them to
`hpies_eindex, hpies_e1c, hpies_e1a, hpies_e1b, hpies_e2c, hpies_e2a,
hpies_e2b`, so e1a is the third integer. The 4-hex suffix is `crc3kerm`
(`mi/instrument/uw/hpies/crclib.py`, CRC-16/KERMIT). It covers the text from
`#3__DE` up to, but not including, the `*`. Example from 2019-01-05:
`#3__DE 19 326217 280739 352392 7603 314092 329591*05fb` gives e1a = 280,739.

About 0–0.7 % of DE lines (in probes) carry a literal two-character `\r`
(backslash, r) before the `*`, for example
`#3__DE 449 326019 280682 352448 7700 314208 329559\r*c16d`. The CRC covers
the `\r`, and it verifies, so these are valid instrument records and are kept.
The OOI driver's regex would skip them.

## Format and decoding

Port-agent frames (binary era, 2015-07 onward) have the same layout as in the
accepted CTD/SPKIR OOI recipes: sync `a3 9d 7a`, a type byte, a big-endian
uint16 length that includes the 16-byte header, a big-endian uint16 XOR
checksum, and an 8-byte NTP timestamp. HPIES lines are split across frames at
arbitrary byte positions. `scripts/hef.py` therefore walks the frames in file
order, keeps the XOR-valid type-1 payloads and concatenates them before
parsing lines. A frame that fails sync, length or XOR triggers a resync to the
next sync sequence, and the skipped bytes are counted.

A DE record counts only if all of the following hold:

- the full grammar matches: `#3__DE`, a space, the index, six signed
  integers, an optional literal `\r`, then `*`, 4 hex digits and CR LF;
- the Kermit CRC verifies.

Lines with a CRC failure are dropped and counted. `#3__DE` occurrences that
do not match the grammar (truncated lines, a lost frame) are dropped and
counted as malformed. No value is imputed. Lines are dropped whole, never
repaired.

Early-2015 files wrap the records in ASCII `<OOI-TS …>` text framing. They are
out of scope. Probes found binary framing from 2015-07-10 on, and none of the
selected days is ASCII-framed.

## Day selection (`discover.sh`, run 2026-12-23)

1. A day qualifies when it has exactly one port-agent file, named
   `..._YYYYMMDDT00MM_UTC.dat` with MM 00–09, last modified on its own date at
   or after 23:30. The port-agent day roll sometimes drifts to
   `T0001`–`T0003`, mostly in 2025–2026; 33 of the 257 selected files have
   such names.
   Days with a restart file (for example `..._20200601T1912_UTC.dat`) are
   excluded.
2. Days are grouped into 15-day slots counted from 2015-07-01. Within a slot,
   candidates are tried by distance to the slot middle, at most 4 per slot.
3. Pre-screen: a HEAD request (size, ETag, Last-Modified), then one multipart
   range GET of 6 × 12,288 bytes centred on the six sixths of the file. A
   candidate passes when the file is ≥ 3,000,000 bytes and the windows hold
   ≥ 400 CRC-valid DE records with ≤ 3 CRC failures, every e1a value is in
   1 … 2^23−2, and there are ≥ 100 distinct e1a values.

Result: 279 slots had candidates, 257 were filled, and 348 candidates were
tried (`prescreen.tsv`). 76 candidates were stub files under 3 MB (mostly
2024-10 … 2025-08, when only `#2_TOD` and status lines were written), and 15
were rejected for too few DE records. Most of those 15 are 2015-08 … 2015-10
commissioning days dominated by `#3__DC` calibration records. Empty slot
ranges:

- 2015-07-31 … 08-14 and 2015-08-30 … 09-28 (calibration-dominated)
- 2023-12-01 … 12-15
- 2024-10-26 … 2025-08-06 (stub files only)

Selected days per year: 2015 9, 2016 25, 2017 24, 2018 24, 2019 25, 2020 24,
2021 24, 2022 25, 2023 23, 2024 20, 2025 10, 2026 24. Pinned download: 257
files, 1,514,411,669 bytes.

## Full-day screen (download, build and verify)

- ≥ 30,000 CRC-valid DE records (probes: 44 k … 79 k per day);
- CRC failures ≤ 0.5 % and malformed `#3__DE` occurrences ≤ 0.5 % of records;
- bytes outside valid frames ≤ 0.1 % of the file;
- the port-agent clock spans 23.5 h … 24.25 h between the first and last
  type-1 frame. Completeness uses the span, not the absolute time, because
  the port-agent clock was unset (1970-01-02) in the July 2015 files, for
  example 20150710. Which UTC day a file covers is already pinned by its name
  (start `T00MM`) and its listing time (≥ 23:30 on its own date);
- e1a "not live" values (≤ 0, or ≥ 2^23−1) ≤ 0.1 % of records; they are kept,
  not removed;
- ≥ 500 distinct e1a values, mode share ≤ 2 %, longest identical run ≤ 30.

`download.sh` records a correctly downloaded day that fails the screen as
`rejected: <reason>` in `download_plan.tsv` and deletes it. At least 85 % of
the pinned days must pass.

## Homogeneity notes

- One instrument position (HPIESA101 at Slope Base), one channel (e1a), one
  unit (raw ADC counts) and one record layout over the whole period. The
  physical unit is serviced at Cabled Array turnarounds, so the ADC offset
  shifts between deployments (probed e1a levels: about 2.1 × 10^5 in 2018–2019,
  2.9–3.0 × 10^5 in 2020–2021, 3.2–3.6 × 10^5 in 2021–2023, 2.9–3.2 × 10^5 in
  2025–2026). The lattice (1 count), the record cadence and the process stay
  the same.
- Deliberately excluded:
  - the sibling channels e1b, e2a and e2b. They have the same electrode
    physics, so they would be sibling clones;
  - e1c and e2c, which are dead (constant 0) or sit on a different offset in
    several deployments;
  - the Axial Base unit HPIESA301, whose e1a swings about 30× more (a
    different variance regime);
  - DC calibration, DM motor-current and IES travel-time records.

## Width honesty

e1a is a native decimal ADC integer below 2^23, about 2–4 × 10^5. In the
int32 the top byte is always 0x00, and the next byte changes only with the
deployment offset and the larger switching excursions. This is the same shape
as the accepted OOI CTD/SPKIR 24-bit counts stored as 32-bit words. The values
are not widened from a smaller type: they exceed the 16-bit range by more than
3×.

## Breadth (early Strict v2 probe)

Before writing the recipe, 10 days spread over 2015-2026 were probed
(600 KB mid-file windows, 23–32 KB e1a samples each) with
`zlsim.py gate`. Verdict: OK, not redundant. The nearest family was the
Binance kline `trade_count` (fdist 0.157, d_bf 11 %). The CTF MEG axial
gradiometer counts had d_bf 4.4 % and c_top3 6.9 % but fdist 0.24. The gate
must be re-run on the full-day samples.

Full-day re-run (build phase, 2026-12-24, all 257 samples): `zlsim.py gate`
verdict OK, no redundant series, no sibling clones, no fill or interleave
warnings. best_bf 3.44 (`zl.delta_int`), mode share 0.27 %. Nearest
neighbours: Binance USD-M kline `trade_count` (fdist 0.159, d_bf 13.8 %),
Binance spot `trade_count` (fdist 0.201, d_bf 9.2 %), NDBC DART BPR water
column height (fdist 0.204, d_bf 63 %).

## Realized build (2026-12-24)

- 257 of 257 pinned days passed the download screen and were built.
  Download 1,514,411,669 bytes.
- 257 samples, 18,109,340 int32 values, 72,437,360 bytes. Per day: 55,395 …
  71,947 values (median 70,811).
- CRC failures: 0 on every day. Malformed `#3__DE` occurrences: 405 in total,
  at most 0.047 % of any day. Records with an escaped `\r` (kept): 45,874.
- e1a: no value outside the live range. Per-day ranges run from 178,125 to
  373,309. Per day: 685 … 32,291 distinct values, mode share ≤ 0.51 %,
  longest identical run ≤ 5.
- Frame-clock span 86,120 … 86,401 s. Two July 2015 days have an unset
  port-agent clock (1970).
- Byte lanes (LE): lane 3 is always 0x00, lane 2 takes 4 values
  (0x03 … 0x05), lane 1 has 7.71 bits of entropy, lane 0 has 8.0 bits.
- `verify.sh` re-derives all 257 samples independently, and they match
  byte for byte. `gate.py` passes.

## Outputs

- `samples/<id>/hef_e1a_electrode_adc_counts_i32/<YYYYMMDD>.bin`
- `index/<id>/samples.jsonl`: one row per day, including min/max computed
  from the stored int32 values, the sha256 of the sample and of the source file
- `filtered/<id>/ingest_stats.json`: per-day decode counters, e1a statistics
  and byte-lane entropies
- logs under `logs/<id>/`

The manifest `sample_count` / `total_size_bytes` are set from the realized
build.
