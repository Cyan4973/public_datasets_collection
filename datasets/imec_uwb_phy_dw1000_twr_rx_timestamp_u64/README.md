# imec-IDLab UWB PHY Settings: DW1000 ADS-TWR tag RX timestamp T4 (uint64)

The imec-IDLab (Ghent University) **UWB PHY Settings Dataset** was recorded on
the 9th floor of the OfficeLab. 15 ceiling-mounted Wi-PoS nodes (Qorvo DW1000)
took turns as the tag. The campaign *attempted* asymmetric double-sided
two-way ranging (ADS-TWR) against the 14 other nodes over 72 PHY
configurations: channel 3/5/7, PRF 16/64 MHz, preamble 128/1024/4096,
110/6800 kbps and two TX power gains. The share's `Experiment description.md`
says "864k ranges are collected".

What the published successful-exchange rows actually contain is narrower:

- all 36 channel × bitrate × preamble × PRF combinations;
- TX power only as 4 `txpower_tag` register words (`85858585`, `8b8b8b8b`,
  `c0c0c0c0`, `d1d1d1d1`), giving 57 distinct
  channel/bitrate/preamble/PRF/txpower 5-tuples;
- 3–12 anchors per tag file, not 14.

This recipe emits one column, **T4**: the tag-side DW1000 receive timestamp of
the anchor's response message. It is the full-resolution 40-bit system-time
counter in units of 1/(128 × 499.2 MHz) ≈ 15.65 ps. Values are stored as
native little-endian `uint64`, one sample per tag-node file
`office_lab_node_NN_short.csv` (NN = 01..15), in file row order.

The stream is **piecewise**, not one continuous sawtooth. Each file is a
sequence of (anchor, PHY-setting) blocks. Within a block the counter ramps
one slot per row and wraps at 2^40 about every 40 rows. At most block
boundaries the firmware re-initialises the DW1000 and the counter restarts
near zero (see "Generation process" below).

## Source and rights

- Dataset card: <https://huggingface.co/datasets/iwine-ugent/uwb-positioning-datasets>,
  pinned at revision `d813ce72783241142102723b77c09c0f5fa165d1`. Its front
  matter says `license: apache-2.0`. Its section "UWB PHY Settings Dataset"
  links the share: "[The Dataset can be downloaded here](https://cloud.ilabt.imec.be/index.php/s/rFWMHfD5WaD6HWy)".
  It asks for citation of Coppens, Shahid, De Poorter, IEEE TCCN 10(1):64-79.
- The share itself has no license text; its `Readme.md` is a single byte.
  The rights chain (the creators' card licenses and links the share) is the
  same one under which `imec_uwb_tdoa_racks_dw1000_cir_i16` was accepted.
  That recipe uses a different share and a different quantity: CIR taps.
- Access is through the anonymous WebDAV endpoint
  `https://cloud.ilabt.imec.be/public.php/dav/files/rFWMHfD5WaD6HWy/`, with
  the header `X-Requested-With: XMLHttpRequest`.

## What is downloaded (≈253 MB)

| file | bytes |
|---|---|
| `Processed files (csv)/office_lab_node_01..15_short.csv` | 253,145,666 total (6.5-31.2 MB each) |
| HF `README.md` (pinned and live), `Experiment description.md`, PROPFIND listing | < 0.1 MB |

The full `office_lab_node_NN.csv` files (0.37-1.75 GB each, ≈14.2 GB total) hold
the same rows plus CIR hex, and are **never fetched**. No leaner source
exists. The short CSVs are the smallest published objects that contain T4,
and the share offers no column projection. The kept signal is about 6.8 MB of
primary data out of 253 MB downloaded.

The share publishes no checksums. Sizes and the sha256 values recorded from
the 2026-12-21 download are pinned in `scripts/common.py` (`SHORT_FILES`);
`download.sh` rejects any file whose sha256 differs.

## Why T4 only

The file has 31 columns. Six of them are the processed ADS-TWR timestamps T1..T6:

- **T1, T5**: the tag's scheduled (delayed) TX times. They sit on the DW1000's
  512-tick delayed-TX lattice (`T1 mod 512` is constant, `T1 − RAWT1` =
  16,460 on every row), so they are a deterministic schedule, not a
  measurement.
- **T2, T3, T6**: the anchor's clock. They are structural siblings of the tag
  timestamps, in a different clock domain. Emitting them would add
  near-clone series.
- **T4**: the measured, LDE-adjusted RX_STAMP. RAWT4 is the coarse RX_RAWST
  (always a multiple of 512), and `T4 − RAWT4` has p01..p99 of about
  −16,530..−14,920 ticks. The jitter in T4 is of order 1e5 ticks. In-band
  second differences of T4 within blocks have p05..p95 of about
  −2.6e5..+3.8e5 ticks, so `T4 mod 512` covers all 512 residues. This is the
  one representative primary series.
- **RAWT1..RAWT6** are low-resolution raw register copies and are not emitted.

## Unit evidence

The card only calls T1..T6 "processed timestamps", so the tick is
established from the data. The ADS-TWR formula
`ToF = (Ra·Rb − Da·Db)/(Ra+Rb+Da+Db)`, with Ra = T4−T1, Db = T3−T2,
Rb = T6−T3 and Da = T5−T4 (all mod 2^40), is converted at 15.65 ps per tick
and multiplied by c. It reproduces the published `distance` column (mm)
within 2 mm on 100% of rows in all 15 files. `build.sh` enforces this check
on every file (at least 50% of rows within 2 mm).

Observed range over all 15 samples: min 72,247,637 (node 13), max
1,099,271,396,622 (node 10), bit length 40. Per node, the minima are
72.2e6..164.4e6 and the maxima 1.09925e12..1.09927e12; node 09, for
example, spans 127,069,403..1,099,269,049,384.

## Generation process and ordering

- **Blocks.** The tag firmware runs one (anchor, PHY-setting) configuration
  for at most `maximumtries = 505` tries (successful plus failed), then
  switches. A block is a maximal run of rows with identical `anchor_ID_tag`,
  `channel`, `bitrate`, `preamble`, `prf` and `txpower_tag`. There are 2,059
  blocks in all, with a median length of 503 rows and a maximum of 504.
  Per file: node 01: 93, 02: 124, 03: 238, 04: 55, 05: 160, 06: 219, 07: 148,
  08: 117, 09: 242, 10: 193, 11: 124, 12: 97, 13: 100, 14: 91, 15: 58.
- **Counter restarts.** At each PHY switch the firmware reconfigures the
  DW1000 and the system-time counter restarts. At 1,829 of the 2,044 block
  boundaries, T1 at block start is below 60e9 ticks (within 1–2 slots of
  reset). Wraps alone would give a baseline of about 5.5%.
- **Within a block** each row is one slot later than the previous one
  (`slot_ID_tag` +1, except after failed tries). The slot length is a
  deterministic function of (preamble, bitrate), measured as the median T1
  step per slot:

  | preamble | bitrate (kbps) | ticks per slot |
  |---|---|---|
  | 128 | 6800 | 26.767e9 |
  | 1024 | 6800 | 26.942e9 |
  | 128 | 110 | 27.092e9 |
  | 1024 | 110 | 27.267e9 |
  | 4096 | 6800 | 27.541e9 |
  | 4096 | 110 | 27.866e9 |

  The counter wraps at 2^40 (≈17.2 s) about every 40 rows. Build requires at
  least 50% of modular T4 steps inside 25e9..30e9 ticks; realized
  97.8–99.0% per file.
- **Natural record.** `slot_ID_tag` never decreases within a file. It
  advances by a median of 5 slots across block boundaries (minimum 4) and by
  1 within blocks. Each file is therefore one continuous tag session,
  published by the upstream as one file. The blocks are segments of that
  session, not separately issued records, so the recipe keeps one sample per
  file.

## Output

- `samples/<id>/dw1000_twr_tag_rx_response_t4_u64/node_NN.bin`: raw `<Q`
  array, one per tag node (15 samples, 847,464 values = 6,779,712 bytes in total,
  21,854-104,757 per sample).
- `index/<id>/samples.jsonl`: one row per sample with the standard fields,
  plus `tag_node`, `source_rows`, `dropped_rows`, `min`, `max`,
  `distinct_values`, `counter_wraps` (T4 decreases inside a block, i.e.
  2^40 wraps), `counter_reinits` (T4 decreases at a block boundary),
  `config_blocks` and `sha256`.
- `filtered/<id>/ingest_stats.json`: per-file row, drop, in-band, wrap,
  reinit, block, slot-order and ToF-match statistics, plus totals.

## Realized build (2026-12-21)

All 15 files: 847,464 rows, 0 dropped (0.0000%), 6,779,712 bytes. Results:

- In-band slot steps: 97.8–99.0% per file. `slot_ID_tag` never decreases
  (0 decreases in all files).
- ADS-TWR ToF matches `distance` within 2 mm on 100% of rows of every file.
- `T4 mod 512` covers all 512 residues in every file. Distinct-value share is
  above 99.99%.
- 2,059 configuration blocks, 20,558 in-block counter wraps and 2,007 T4
  decreases at block boundaries (`counter_reinits`).
- `counter_reinits` counts every T4 decrease at a boundary, so it can include
  a few ordinary wraps that happen to fall on one. The T1 < 60e9 criterion
  above (1,829 boundaries) is the stricter restart count.

## Missing values

T4 has no sentinel value. Empty or non-integer T4 cells and rows with the
wrong field count are dropped and counted. Dropping more than 1% of a file's
rows is fatal. `<digits>.0` tokens are kept as integers. A value outside
0..2^40−1 is fatal. `verify.sh` applies the same policy independently, using
`csv.DictReader` and its own regex, and compares every payload byte for byte.

## Caveats

- Volume is modest: about 6.8 MB of primary data. The recipe takes the whole
  natural population: 15 tag files, all rows.
- The series is piecewise: per-block slot ramps (six slot lengths), 2^40
  wraps about every 40 rows, and counter restarts at most block boundaries.
  It is not a single continuous counter and must not be read as one.
- Rows exist only for successful exchanges. The 72 attempted PHY
  configurations and 14 anchors per tag are the campaign design. The rows
  realize 36 channel/bitrate/preamble/PRF combinations, 4 TX-power register
  words and 3–12 anchors per tag file.
- Strict v2 neighbours to watch: other u64 time-tag families, such as
  QKD/NIST time tags, GNSS `received_sv_time_nanos`, and epoch-ns arrival
  streams. T4 differs from them: it is a 40-bit counter whose top 3 bytes are
  always zero, and it wraps every ≈40 values and restarts at block
  boundaries, which breaks plain delta coding. Measured with `tools/autocollect/strict_v2.py gate`
  (2026-12-21): verdict OK, not redundant. Nearest neighbour is
  `hf_olmo_power_telemetry_phase_start_mono_ns_i64` (fdist 0.333, d_bf 0.12,
  c_top3 0.19), then `tr_train:jpl_cad_jd` (fdist 0.349) and
  `hisparc_station_shower_trigger_ext_timestamp_ns_u64` (fdist 0.438). Best
  depth-3 ratio 3.74 (`zl.delta_int`), production gap −1.0%.
- uint64 is the smallest standard width that holds 40 bits. The DW1000
  driver also reads timestamps into a uint64.

## Scripts

- `download.sh`: validates the card, the description and the listing, then
  fetches the 15 short CSVs (resumable) and checks each one: header, T4
  column, complete last line, and valid first and last rows.
- `build.sh`: runs `scripts/selftest.py` (a synthetic CSV with
  wraps, drops and `.0` tokens, plus an exact ADS-TWR round trip), then
  `scripts/build_samples.py`.
- `verify.sh`: runs `scripts/verify_samples.py`, which re-derives every sample
  independently and checks the index and the manifest totals.
