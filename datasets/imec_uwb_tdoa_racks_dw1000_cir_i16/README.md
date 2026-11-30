# imec-IDLab UWB TDoA "Racks" run: DW1000 channel impulse responses per superframe (int16)

Raw ultra-wideband **channel impulse responses** (CIR) from Qorvo DW1000
receivers (Wi-PoS anchors) in the imec-IDLab / Ghent University Industrial IoT
Lab, a 240 m² warehouse with large metal racks (NLOS). A mobile robot carries
the tag. The authors exported a 300-tap window of the DW1000 preamble
accumulator for every anchor reception, as hex-encoded little-endian int16
(re, im) pairs.

## Source and license

- Dataset card (data creators, `iwine-ugent`):
  <https://huggingface.co/datasets/iwine-ugent/uwb-positioning-datasets>,
  pinned at revision `d813ce72783241142102723b77c09c0f5fa165d1`
  (README sha256 `bb3c2706…28cd`, 26,862 B).
- License evidence, quoted from that card:
  - front matter: `license: apache-2.0`
  - "This repository offers multiple open source UWB Positioning Datasets,
    collected in two **imec-IDLab, Ghent University** testbeds"
  - table under "UWB CIR Dataset for TDoA Correction and Fingerprinting":
    `| Racks | 15 | 15505 | NLOS | [Download](https://cloud.ilabt.imec.be/index.php/s/7FpmH2WqGNYdjcE) |`
  - "Please always refer to our publication [9] when using this dataset."
    [9] Coppens, Shahid, De Poorter, *UWB TDoA Error Correction using
    Transformers: Patching and Positional Encoding Strategies*,
    arXiv:2507.03523 (2025).
- The Nextcloud share itself carries no license file; the license comes from
  the creators' card, which links this exact share. `download.sh` re-checks
  the license line and the Racks row on both the pinned and the live card.
- Data file: `processed.csv` from the public share `7FpmH2WqGNYdjcE`, via
  the WebDAV endpoint `https://cloud.ilabt.imec.be/public.php/dav/files/7FpmH2WqGNYdjcE/processed.csv`
  (anonymous; needs the header `X-Requested-With: XMLHttpRequest`).
  254,771,020 B, etag `c476647a9a6937c10c4823016d44b5b5`, last modified
  2023-11-30. The share exposes no checksum, so the sha256 is recorded on the
  first complete download and then pinned.

## Natural record: one TDoA superframe

The card defines the `superframe` column as follows: "a superframe indicates
one transmission by the tag (received by multiple anchors) using this
superframe, data at multiple anchors from the same transmission can be
combined". In TDoA positioning the measurement is the set of arrival
observations of **one** tag blink across the synchronized anchor array: the
position fix comes from differences between anchors, so a single anchor's
reception is not a TDoA measurement. The card's own `#samples` column for
Racks (15,505) counts superframes, not rows (processed.csv has 100,557
data rows). The probe confirms that one superframe is one blink. Within a
superframe the anchors' synchronized `ts` values agree to about 3,000 DW1000
ticks (~47 ns; one anchor carries a constant offset), and consecutive
superframes are about 107 ms apart.

So a sample is a superframe: the CIRs of every anchor that logged that blink,
concatenated in ascending numeric anchor id. Shape `[n_anchors, 300, 2]`,
C order (anchor, tap, re/im). Realized superframes hold 2-12 anchors, i.e.
1,200-7,200 values. A single CIR has 600 values, below the 1,000-value
median floor. That is why superframes seen by only one anchor are **dropped
and not padded**: they carry no TDoA pair.

The full file has many of them. Its 21,188 distinct superframe ids are
5,677 single-anchor ones (about 26.8%) and 15,511 heard by 2-12 anchors.
After the row filters, the build keeps 15,507 superframes, against 15,505
on the card. So the card's sample count matches the multi-anchor
superframes, not all ids. The single-anchor groups are real separate blinks,
not stray rows from a neighbouring superframe. Their `ts` sits about one
107 ms period (6.85e9 ticks) away from the nearest multi-anchor superframe,
never within 1e5 ticks of it. Most (4,754) have no multi-anchor superframe
within +-2 ids, and they come mostly from perimeter anchors (0x1578, 0x1624,
0x9D0D, 0x15AC, ...). They are coverage holes of the NLOS rack aisle, not a
grouping artefact. The build fails if more than 30% of superframe ids are
single-anchor, or if fewer than 13,950 superframes survive.

## Conversion

- `csv.reader` with a raised `field_size_limit`. Exact 21-column header.
- Each row's `cir`: length check (2400 hex chars), then `bytes.fromhex`
  gives 1200 bytes, which are 600 LE int16 (`struct '<600h'`), re/im
  interleaved as stored. The bytes are written unchanged: no scaling, no
  rxpacc normalisation, no magnitude.
- PHY configuration check: `tag=0, channel=5, bitrate=110, tx_power=30`
  (constant in every probed row from the head, middle and tail of the file).
  The CSV has no PRF or preamble-length columns. `rxpacc` (preamble
  accumulation count, 265-555 in probes) varies per reception by nature and is
  kept as auxiliary metadata. Deviating rows are dropped and counted; more
  than 5% is fatal.
- Malformed rows, wrong-length or non-hex `cir`, and constant CIRs are
  dropped (more than 1% is fatal). A superframe with a repeated anchor is
  dropped (more than 1% is fatal).
- Auxiliary series `cir_row_metadata_i32`: one run-level int32 table
  `[superframe, anchor_id, rxpacc, fp_index_milli_taps]`, one row per emitted
  CIR in primary order. `anchor`, `rxpacc` and `fp_index` are auxiliary only.

## Scope and homogeneity

The Racks run only: one 36.5-minute robot run, one tag, 15 anchors per the
card (17 anchor ids appear in `dataset_information.txt`), one hardware type,
one PHY configuration and a fixed 300-tap window. The LOS runs (Tour,
Random, Grid), Racks 2 (recorded six months later, with a different
environment) and the TWR or PHY-settings datasets from the same project are
deliberately not merged.

Realized output (build of 2026-11-30, processed.csv sha256 `33b46be3...9293`):

- 100,557 data rows, all with the same PHY configuration (0 deviations).
  324 rows (0.32%) were dropped because their `cir` hex string was truncated
  (lengths 428-1982 chars). 0 constant CIRs and 0 duplicate-anchor
  superframes.
- 20,898 superframe ids remained after the row filters. 5,391 of them are
  single-anchor and dropped (25.8%), leaving 15,507 superframe samples (the
  card says 15,505).
- Anchors per sample: 2:1717, 3:1509, 4:1139, 5:1209, 6:1837, 7:2979,
  8:2629, 9:1705, 10:607, 11:154, 12:22. The median is 7 anchors, i.e. a
  median of 4,200 values, with a range of 1,200-7,200.
- Primary: 56,905,200 int16 values, 113,810,400 bytes, 94,842 CIRs.
  Auxiliary: one 1,517,472-byte int32 table.

## Novelty

The corpus has no UWB channel impulse response family (`novelty.py`: no hits
for uwb, dw1000, channel impulse or tdoa). The nearest material is complex
int16 IQ (ultrasound channel data, SDR captures). A UWB CIR differs: it is a
multipath delay profile, with a quiet pre-cursor, a sharp first path near tap
100, then a decaying tail.

`zlsim.py gate` (run 2026-11-30) gives verdict OK, not redundant, own ratio
1.534. The nearest family is `fsdd_spoken_digits:fsdd_pcm16`, at feature
distance 0.0548 (threshold 0.05) and compression loss 0.0276 (threshold
0.03). So its compressor is compression-equivalent, but the feature
fingerprint is just outside the threshold. The second nearest is the
downstream `fsdd_pcm16_1d_var` (0.0645 / 0.0201). Every other family is at
distance >= 0.115. This is a marginal pass, not a large gap.

## Scripts

- `download.sh`: checks the card (pinned bytes and live license/row), runs
  a PROPFIND on the share (size and etag), then fetches `processed.csv` with
  `curl -fL -C -` and restarts if a resume is refused. It records and checks
  the sha256, and checks the header and the first and last rows.
- `build.sh`: runs the synthetic self-test (`scripts/selftest.py`), then
  `scripts/build_samples.py`.
- `verify.sh`: `scripts/verify_samples.py`, an independent re-parse
  (`csv.DictReader`, `binascii` + `array('h')`) that compares every payload by
  SHA-256 and re-checks the index, statistics, auxiliary table and manifest
  totals.
