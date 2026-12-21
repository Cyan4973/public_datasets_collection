# BioImage Archive S-BIAD1636 — HydraHarp 400 TCSPC per-photon microtimes (uint16)

Raw time-correlated single-photon-counting (TCSPC) microtimes from the
FRET-FLIM data of BioImage Archive study **S-BIAD1636**. The study is
"Root stem cell homeostasis in Arabidopsis involves cell-type-specific
transcription factor complexes" (Strotmann, García-Gómez, Stahl),
DOI 10.6019/S-BIAD1636, license **CC BY 4.0**.

The data were recorded on a Zeiss LSM780 with the PicoQuant upgrade: a
HydraHarp 400 in T3 mode, Tau-SPAD detectors, a 485 nm pulsed diode laser at
32 MHz and a 534/30 donor emission filter. Files were written by SymPhoTime 64
as `.ptu`. Samples are nuclei of transiently transformed *N. benthamiana*
epidermal leaf cells expressing mVenus (or split-mVenus) fusions of BRAVO,
WOX5, PLT3, BES1D and TPL, with or without an mCherry-tagged FRET acceptor.

## What is emitted

One primary series, `hydraharp_t3_ch0_donor_photon_microtime_u16`. Each sample
is one complete PTU acquisition: a 256x256 scan of about 36 s. The sample holds
the 15-bit `dtime` (delay after the laser sync, 1 ps bins) of every photon on
routing channel 0, in arrival order, as little-endian uint16. Codes run from
1 to about 31259 (the period is 31,250 ps). The histogram rises at the IRF,
decays multi-exponentially over about 3 ns, and then flattens into background.

The following parts of the files are not emitted:

- macrotimes (sync counters)
- line/frame markers and overflow records
- the other three detector channels

## Channel rule (why channel 0 only)

Every `_y.ptu` file carries four photon routing channels. Channels 0 and 1 are
on HydraHarp module 2; channels 2 and 3 are on module 3. Their cable offsets are
320, 1270, 160 and 910 ps, identical in all 24 sessions probed during
authoring (one file per session, first 1 MiB each).

| channel | share of photons | decay τ | interpretation | used? |
|---|---|---|---|---|
| 0 | always the largest, 33–47% | ~2.7–3.4 ns | mVenus donor-band detector | kept |
| 1 | about half of channel 0 | same ~3 ns | sibling detector of the same band, statistically a clone | dropped |
| 2, 3 | — | shorter, ~2.0–2.9 ns, mixed | second detector pair (acceptor/red side); channel 2 is missing in one session | out of scope |

`build.sh` re-checks for every file that input channel 0 is enabled on module 2
with offset 320 ps.

The `_r.ptu` companion files (mCherry acceptor images) have uniform,
unsynchronised microtimes and are excluded.

## Selection

`scripts/discover_selection.py` reads `Study_component_1_file_list_final_2.json`
and writes `scripts/selection.tsv`. It keeps `Study_component_1/<session>.sptw/*_y.ptu`
entries with Laser 485, 32 MHz, 256x256 and Filter 534/30. For each of the 24
sessions (2019-12-20 to 2024-09-13) it takes the 2 smallest files of at least
10 MB. The result is 48 whole files of 19.0–35.0 MB, 1,308,423,184 bytes in
total. Files are never truncated. `download.sh` re-derives the selection from
the downloaded file list and fails if it differs.

## Validation

- **download.sh** checks the study accession, DOI, license and instrument text.
  For every PTU file it checks:
  - the pinned size
  - `PQTTTR` magic and HW_Type HydraHarp
  - T3 mode and rectype 0x01010304
  - resolution 1e-12 ± 1e-15 s
  - sync 32 MHz ± 10 kHz
  - a 256x256 scan
  - channel-0 routing
  - header length + 4 × NumberOfRecords == file size

  The file list publishes no checksums. The SHA-256 of each file was recorded
  on the first download (2026-12-20) and is now pinned in the `sha256` column
  of `scripts/selection.tsv`. A mismatch on re-download is fatal.
- **build.sh** re-applies the regime checks and emits the samples, the index
  `index/<id>/samples.jsonl` (min/max computed from the stored uint16 values)
  and `filtered/<id>/ingest_stats.json`. Any failure is fatal.
- **verify.sh** uses its own header walker and a per-field record decoder, and
  byte-compares every sample against that decode. It also checks the index and
  the manifest totals. It requires all 48 samples, and rejects samples that are
  constant, have fewer than 5000 distinct codes, or are not decay-shaped (peak
  1 ns bin at 1–6 ns and more than 20× the median 20–30 ns background bin).

Parsers were self-tested on synthetic PTU files, including negative cases: a
tampered sample, a wrong resolution, a wrong size, and uniform microtimes.

## Realized output (build 2026-12-20)

- 48 samples, 127,382,984 photons, 254,765,968 bytes
- 1.78M–3.26M channel-0 photons per sample (median ≈2.6M), codes 1–31274
- every sample's peak sits in the 2–3 ns bin, with a peak/background ratio of 440–740
- Strict v2: verdict OK. The nearest family is `susy_met_mag` (fdist 0.223,
  d_bf 0.074, not a clone). OpenZL best_bf is 1.21 (`zl.range_pack`) and
  gap_pct is −0.02.

## Running

```bash
bash staging/bia_sbiad1636_hydraharp_tcspc_photon_microtime_u16/download.sh   # ~1.31 GB
bash staging/bia_sbiad1636_hydraharp_tcspc_photon_microtime_u16/build.sh
bash staging/bia_sbiad1636_hydraharp_tcspc_photon_microtime_u16/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to `$DATA_DIR/logs/<id>/`.

## Caveats

- The stream is close to i.i.d. draws from the per-pixel decay mixture: order-0
  entropy is about 12.7 bits and generic compressors give only about 1.1–1.2x.
  It may sit near other near-incompressible 16-bit event lists (X-ray PI
  channels) in Strict v2.
- Which channel is the donor detector is inferred from the decay constants and
  photon shares, not from an explicit detector label. PTU files carry no
  detector-name tags.
