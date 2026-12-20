# Fermi GBM trigger CSPEC NaI-n0 time-sequenced response matrices (rsp2), float32

Native IEEE float32 detector-response elements (effective area, cm^2) from
300 Fermi Gamma-ray Burst Monitor trigger response files
`glg_cspec_n0_bnYYMMDDFFF_vNN.rsp2`. All files are for the single NaI(Tl)
detector n0, CSPEC (128-channel) data type, and span 2008-08 to 2026-11. Each
file holds `DRM_NUM` OGIP `SPECRESP MATRIX` extensions, one per
spacecraft-pointing step during the trigger. Each extension has 140
incident-photon-energy rows (5 keV-50 MeV) by 128 pulse-height channels,
stored grouped-sparse. One sample is one file: all MATRIX elements of all
matrices, in RSP_NUM order and energy-row order, byte-swapped from big- to
little-endian and otherwise unchanged.

- Source: NASA HEASARC Fermi GBM trigger archive, through its anonymous S3
  mirror `https://nasa-heasarc.s3.amazonaws.com/fermi/data/gbm/triggers/`
  (same tree as `https://heasarc.gsfc.nasa.gov/FTP/fermi/data/gbm/triggers/`).
- License: CC0-1.0, from the NASA Science Data license for NASA-led missions.
  It names calibration data explicitly. See `manifest.toml` `[license]` for
  the quote.
- Neighbouring local families from different products:
  `fermi_gbm_daily_cspec_nai_channel_counts_u16` (CSPEC count spectra) and
  `fermi_gbm_tte_nai_photon_arrival_times_f64` (TTE event times). No local or
  downstream family holds response or redistribution matrices; `novelty.py`
  finds no match for rsp2, SPECRESP or "response matrix".

## Selection

`discover.sh` runs `scripts/select_triggers.py`. It is documentation only:
`download.sh` reads the pinned `sources.tsv`.

1. List all 13,173 trigger directories from bn080714086 to bn261130840.
2. List each trigger's `current/glg_cspec_n0_` prefix. 5,322 triggers hold
   a CSPEC n0 `.rsp2`; take the highest `vNN`. The other 7,851 have none:
   - before ~2017, rsp2 files were made only for the detectors selected by
     source geometry;
   - most non-GRB triggers have no rsp2 at all.

   Another detector is never substituted. CTIME rsp2, plain `.rsp` and BGO
   files are never used.
3. Take 300 evenly spaced members of that eligible population, ordered by
   trigger id. Range-probe the first 64 KiB of each and validate the
   PRIMARY, EBOUNDS and first MATRIX headers. No target had to be skipped or
   shifted.

The selection is proportional to the population, so recent years dominate:
41 files come from 2008-2016 and 259 from 2017-2026.

| Property | Distribution |
|---|---|
| Versions | v00 26, v01 203, v02 59, v03 9, v04 3 |
| OBJECT | GRB 181, SFLARE 80, SGR 25, TRANSNT 14 |
| Matrices per file | 2-38 (median 13), 4,085 total |
| File size | 175,680-3,185,280 bytes, 340,007,040 total |

## Decode

`scripts/gbm_rsp2.py` is a pure-stdlib FITS walker. For each
`SPECRESP MATRIX` HDU it validates:
- NAXIS2 = NUMEBINS = 140, DETCHANS 128 and RSP_NUM;
- the column layout `ENERG_LO 1E, ENERG_HI 1E, N_GRP 1I, F_CHAN PI(n), N_CHAN PI(n), MATRIX PE(128)`.

It honours THEAP (default NAXIS1*NAXIS2). For each energy row it reads the
`MATRIX` descriptor (count, offset) and checks it against
`sum(N_CHAN[:N_GRP])`, with channel groups in 1..128. The heap interleaves each
row's F_CHAN/N_CHAN int16 values with its MATRIX elements, so slicing the heap
wholesale would yield fake floats: the int16 pair (128, 1) reads as
1.1755e-38. The scout's "FLT_MIN fill" observation came from that artefact.
The descriptor walk emits only real elements.

Both parsers were tested on a synthetic rsp2 file before use. It had
multi-group rows, an explicit THEAP gap, PI(128) F_CHAN/N_CHAN and a heap
written in reverse row order. `scripts/verify_rsp2.py`, an independent
implementation, reproduces the same bytes. Probe files decode as follows:

| File | Matrices | Values | Exact zeros | Maximum (cm^2) |
|---|---|---|---|---|
| bn100101988 v00 | 3 | 51,220 | 29.9 % | 14.14 |
| bn230307656 v02 | 14 | 234,676 | 29.2 % | 9.56 |

## Realized output

300 samples, 70,677,497 float32 values, 282,709,988 bytes. Values per sample
range from 33,793 to 670,128 (median 219,752). 30.9 % of the values are exact
zeros, and there are 32,296,670 distinct 32-bit words. `verify.sh` checks that
the samples are byte-identical to an independent decode. `gate.py` passes.
A Strict v2 preview (`tools/autocollect/strict_v2.py gate`) gives verdict OK:
own best ratio 2.08 (top op `zl.sparse_num`), gap -4.5 % against production,
nearest family `glw4_2015_da_heads_per_cell_f32` at fdist 0.396, no clone, no
fill warning.

## Caveats

- These are instrument responses that the GBM Response Generator computes
  from the GBM detector-response database (Monte Carlo based) for each
  source direction. They are not photon measurements, but they are the
  archive's official calibration product.
- Successive pointing-step matrices in one file are close to each other,
  which gives long-range repetition inside a sample.
- Generator versions span GBMRSP V1.81, V1.9 and V2.0 (285 of 300 files are
  V2.0). The product definition and unit are the same.

## Scripts

- `download.sh`: resumable, stall-bounded curl for each pinned key. It checks
  size, FITS magic, MD5 (equal to the S3 ETag), the full schema walk and
  DRM_NUM, then writes `download_inventory.json`. It also soft-fetches the
  license page.
- `build.sh`: one `<trigger>_vNN.f32` sample per file, plus
  `samples.jsonl` with per-file statistics computed from the stored float32
  values, and `ingest_stats.json`.
- `verify.sh`: independent re-decode checked for byte equality; checks index
  fields, inventory and manifest totals; rejects constant, all-zero-heavy
  (>= 80 % zeros), low-diversity and duplicate samples.
