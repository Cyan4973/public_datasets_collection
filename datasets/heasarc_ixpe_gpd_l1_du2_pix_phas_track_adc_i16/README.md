# IXPE Level-1 GPD photoelectron track images (DU2): per-pixel ROI amplitudes (`PIX_PHAS`, ADC counts), int16

One sample is the `PIX_PHAS` arrays of the **first 3,000 triggers (whole events)**
of one public IXPE Level-1 event file for detector unit 2
(`ixpe<seg>_det2_evt1_vNN.fits.gz`, EVENTS extension). The arrays are
concatenated in trigger (row) order, and each event keeps its ROI's native
pixel order. Values are native signed 16-bit integers, byte-swapped to
little-endian. Each pinned file is one observation segment of a different
target, observed 2022-01..2025-01 (cycles 01–03 plus one early cycle-04
file), all in the same unscaled ADC regime (`sources.tsv`; see *Regime*).

The natural record is the observation-segment event file. Its full `PIX_PHAS`
heap is hundreds of MB to GBs, so the sample is a **bounded leading-event
prefix** of that file: the same N = 3,000 whole events for every file, never cut
mid-event, and never concatenated across files.

## What the numbers are

IXPE (Imaging X-ray Polarimetry Explorer, a NASA SMEX led by MSFC with ASI)
has three identical telescopes. Each focuses onto a Gas Pixel Detector (GPD)
detector unit (DU). An absorbed X-ray ejects a photoelectron in the gas cell.
Its ionisation track drifts through a GEM onto a CMOS ASIC of 300×352
hexagonal pixels (50 µm pitch). Each trigger reads out a rectangular region
of interest (ROI) around the track, which is one row of the Level-1 EVENTS
table:

    TTYPE35 = 'PIX_PHAS' / Amplitudes of ROI pixels
    TFORM35 = 'QI(3952)'   (heap descriptor: int64 count, int64 offset; elements big-endian int16)
    TUNIT35 = 'channel'
    ROI_SIZE (1J) = count;  MIN/MAX_CHIPX, MIN/MAX_CHIPY (1I) = ROI bounds;  NUM_PIX (1I) = track pixels

The values are per-pixel signal in ADC counts after on-board zero
suppression at `ZSUPTHR = 18` ADC (every kept file). Pixels below threshold
are stored as 0. Each event is a sparse 2-D blob, the image of one
photoelectron track, whose shape encodes the emission direction that IXPE
uses to measure polarisation. Realised over the 41 samples (3,000 events
each): 1.55–2.37 M values per sample, 87,113,964 in total. Zeros run
78.4–82.2% (median 81.4%), and the lowest nonzero value is 18 in every file.
Max is 2,159–7,197 (median 6,642), with 1,048–2,446 distinct values. Values
> 255 are 1.11–2.84% per file (median 1.43%) and > 1000 are 0.008–0.099%.
There are no negatives. Median ROI is 440–728 pixels, and ROIs span
120..3952. Every kept file has a contiguous heap from offset 0, and NUM_PIX
≤ nonzero count holds for 100% of events. Per-file
statistics (zero fraction, fraction > 255 and > 1000, negatives, distinct
values, event sizes, heap contiguity, NUM_PIX consistency, STATUS/STATUS2
nonzero fractions) go to `filtered/<id>/file_stats.json`. verify.sh prints
the min/median/max per-file fraction above 255, so the 16-bit width can be
checked across files.

**Fill.** Zeros make up 78–82% of values. They are the genuine
zero-suppressed background of the ROI image, not padding, so the gate's
one-value-≥80% fill warning fires on most files. Policy: fatal only at
≥ 98% zeros.

**Level 1 is unscreened.** The table holds every trigger in time order:
source X-rays, diffuse and particle background, and cosmic-ray tracks
(the long, high-amplitude ROIs), together with events that later processing
flags through STATUS/STATUS2 or GTI. That is the native event stream, and
nothing is filtered. Over the kept events, STATUS is nonzero for 0.6–9.3% of
triggers and STATUS2 for 29–100%. The recipe requires `OBS_MODE = 'OBSERVATION'` in both
headers. **Not determined:** whether IXPE's on-board calibration-source
triggers (taken during Earth occultation) also appear in these L1 science
files. The obs directories have no separate calibration event product,
only `event_l1/`, `event_l2/`, `hk/` and `auxil/`. If such triggers are
present, they are part of the native DU2 L1 stream, use the same detector
and quantity, and are kept. The STATUS words stay out of the payload. Their
nonzero fractions over the kept events are recorded in `file_stats.json`.

**Why only DU2.** DU1/DU3 are identical detectors looking at the same sky.
Their track images are statistically identical siblings, so breadth comes
from more targets instead. DUs are never mixed. DU2 also keeps this recipe
disjoint from the accepted `heasarc_ixpe_gpd_l1_event_livetime_pha_i32`,
which downloads DU1 table prefixes only and never fetches the heap.

**Homogeneity and regime (build-phase restriction).** All samples come from
one instrument and DU, one pipeline product, and one quantity on one
unscaled ADC lattice with the same 18-ADC suppression threshold. The target
changes the energy spectrum (track length, amplitude) and the background
share, but not the generation process.

The first build over the 54 discovered files exposed a second value regime.
Files of observations from mid-2025 on (13 of them: 12 cycle-04/05 files
with `ZSUPTHR = 26`, plus GRS 1915+105 `04003501`, 2025-05, `ZSUPTHR = 18`)
are produced by HEASoft 6.36 / TLM2FITS 1.11. Their EVENTS headers carry
`XPPHASCL = T` and `PHASCALE = 0.688`, which means the stored PIX_PHAS
amplitudes are rescaled. It shows in the data: the lowest nonzero value is
17 (or 12 for GRS 1915+105), roughly 0.688 × the threshold, zeros run 59–71%
instead of 81%, and the max is about 4,000 instead of about 7,000. These
are not the same numbers, so they were dropped instead of mixed. All three
scripts (and `discover.py`) now reject any file with `PHASCALE` ≠ 1.0 or
`ZSUPTHR` ≠ 18, which leaves **41 files**.

The kept cycle-1 files were reprocessed with the same newer software. They
carry `XPPEDMAP = T`, `XPPHASCL = T` and `PHASCALE = 1.0`. The cycle-2/3
files (TLM2FITS 1.5–1.9.2) and the one un-reprocessed cycle-1 file
(`01006401`) carry `XPPEDMAP = F` and no PHASCALE. The two groups were
compared directly. Per-value frequencies at 18..27 agree to 0.001, the odd
fraction is 0.488 vs 0.488, and the tails > 500 and > 2000 are of the same
order. The lowest nonzero value is 18 in both, and the zero fraction is
about 81% in both. So `PHASCALE = 1.0` with `XPPEDMAP = T` did not
visibly change the stored amplitudes, and both groups are kept as one
regime. `XPPEDMAP` is not used as a filter.

## Novelty

- Measurement type: `xray_polarimeter_photoelectron_track_image`.
  Instrument line: IXPE GPD DU2 Level-1. Archive: NASA HEASARC IXPE obs.
- Nearest local i16 X-ray families:
  - `cxc_chandra_acis_evt1_faint_phas_island_i16` holds CCD 3×3 event
    islands of fixed size, bias-subtracted with negative noise.
  - `heasarc_xrism_resolve_pulse_record_adc_i16` holds 1-D microcalorimeter
    pulse waveforms.

  This recipe instead holds variable-size (120–3952 pixel) zero-suppressed
  2-D gas-detector track images with a hard threshold edge. Other
  pixel-detector families (hybrid-pixel ToA, XFEL frames) are different
  processes.
- Same mission as `heasarc_ixpe_gpd_l1_event_livetime_pha_i32`, but a
  different DU (no shared file) and a data object (the heap) that recipe
  never fetches. The NICER precedent is the same: `nasa_heasarc_nicer_pi_i16`
  and `nasa_heasarc_nicer_detector_u8` are both accepted from the same
  event files.

## Selection (pinned in `sources.tsv`; `discover.sh` / `discover.log`)

1. List `https://heasarc.gsfc.nasa.gov/FTP/ixpe/data/obs/<cycle>/` for
   cycles 01..05, as listed on 2026-12-23.
2. In each `event_l1/`, keep public DU2 files
   `ixpe<seg>_det2_evt1_vNN.fits.gz` (highest version per segment). det1/det3,
   encrypted proprietary `*.gpg` files and uncompressed `.fits` are ignored.
3. Per directory, take the smallest listed segment (≥ 8 MB). The download
   cost is dominated by the fixed table, which comes before the heap. Read
   the header (128 KB range GET) and require `TELESCOP=IXPE`, `INSTRUME=GPD`,
   `DETNAM=DU2`, `FILE_LVL=1`, `OBS_MODE=OBSERVATION`, `OBS_ID` matching the
   name, `PIX_PHAS` as `QI(n)` without TZERO/TSCAL/TNULL, the ROI columns, and
   NAXIS2 ≥ 3000.
4. Skip files whose estimated prefix (0.70 × uncompressed headers+table, plus
   2 MB) exceeds 90 MB. Keep at most one file per target: a file is a repeat
   when its normalised `OBJECT` matches an earlier one or its `RA_OBJ/DEC_OBJ`
   is within 0.1° of one.
5. Visit the eligible files round-robin over cycles, up to 80 files or an
   estimated 3.0 GB of prefixes.

Discovery result (2026-12-23, `discover.log`; 54 files, before the build-phase
regime restriction above): 268 directories. 14 had no public
gzip det2 file, 2 had no usable segment (one because of a transient TLS
error on the header read), 131 were too costly (only long segments), and
67 repeated a target (e.g. Mrk 501, 1ES 1959+650, Her X-1 monitoring; 2 with an empty OBJECT are also dropped). No
budget stop. That leaves **54 files**, with cycles 01/02/03/04/05 =
12/13/15/8/6, covering blazars, Seyferts, X-ray binaries and pulsars,
magnetars, SNRs and PWNe, the Galactic centre clouds, a GRB, and one
background pointing (`Point-Standby Bgd1`). Estimated prefix download is
2.81 GB at a 0.70 ratio (~2.6 GB at the probed 0.63), against 9.26 GB for
the full files. (The author-phase estimate of about 230 MB of output for 54
files was superseded by the restriction below.)

After the build-phase regime restriction, **41 files** remain (cycles
01/02/03/04 = 12/13/15/1, DATE-OBS 2022-01-29..2025-01-24). Their prefixes
total 2,018,048,412 bytes, and the primary output is 174,227,928 bytes.
Re-running `discover.py` now applies the PHASCALE/ZSUPTHR rule, but
upstream reprocessing can change the selection anyway. The pins are
authoritative.

Pinned per file: URL, full gzip size, ETag, Last-Modified, NAXIS1/NAXIS2/
PCOUNT, table offset, heap start (THEAP or NAXIS1·NAXIS2), PIX_PHAS
descriptor offset (114 of 146 bytes on the probe, but always recomputed from
the TFORMs), the EVENTS `CHECKSUM`/`DATASUM` keyword strings, OBJECT, RA/Dec,
DATE-OBS, ONTIME and ZSUPTHR, plus `table_sha256` and `pix_sha256`. The
two hashes were pinned from the first realised download
(`downloads/<id>/prefixes.tsv`, 2026-12-23), and download, build and verify
all enforce them. **Version drift:** HEASARC reprocesses old observations
under new `_vNN` names, and the cycle-1 files were reprocessed in 2026. If a
pinned version is removed or its ETag changes, download.sh stops; the pins
are not silently replaced. A reprocessing that adds `PHASCALE` ≠ 1 would
take a file out of this regime.

## Bounded prefix download

Each `.fits.gz` is a single gzip stream with the primary header, the EVENTS
header, the fixed table (146 B/row), and then the PIX_PHAS heap. The kept
events' arrays sit at the start of the heap: the probe showed contiguous
offsets from 0. The scripts still read per descriptor, so the needed prefix
is the table plus `max(offset + 2·count)` over rows 1..3000. `download.sh`
does the following:

- It checks upstream Content-Length and ETag against the pins.
- It fetches byte ranges from offset 0 in 16 MiB chunks. Each chunk must come
  back as HTTP 206 with the exact length and is appended to a `.part` file
  (resumable). It uses `--speed-limit/--speed-time`, never `--max-time`.
- It starts at 0.55 × (uncompressed header+table length) and runs
  `scripts/download_check.py check`, which decodes with
  `zlib.decompressobj(31)`. That check either accepts or asks for more bytes,
  sized from the measured table ratio. Once the table is covered, the step is
  sized from a heap ratio (int16 heap ≈ 0.26 compressed on the probe), so the
  overshoot stays small.
- It validates headers, descriptors and values, and records the prefix size,
  value count, decoded need, and the SHA-256 of the decoded table and of the
  sample in `downloads/<id>/prefixes.tsv`.

On the probe file, the table (29.6 MB decoded) took 18.7 MB of gzip, and the
3,000 kept events added about 1.1 MB.

Integrity caveat: the gzip CRC and the FITS DATASUM cover the whole
file/heap, so they cannot be checked on a prefix. Integrity rests on the
pinned ETag/length, a clean deflate decode, the pinned header geometry, the
structural descriptor checks and the SHA-256 pins.

## Missing values and checks (download, build and verify alike)

PIX_PHAS has no null convention, and 0 is a real suppressed pixel. These are
fatal:

- count ≠ `ROI_SIZE`, or ≠ `(MAX_CHIPX−MIN_CHIPX+1)·(MAX_CHIPY−MIN_CHIPY+1)`
- count outside 1..3952, or a heap range outside PCOUNT
- `NUM_PIX` greater than the event's nonzero pixel count for more than 1% of
  events (`NUM_PIX` is the reconstructed track's pixel count; on the probe it
  was ≤ nonzero for 100%)
- constant samples, < 50 distinct values, ≥ 98% zeros, or max ≤ 255
- header/pin mismatches, or a prefix that does not cover the table plus the
  kept arrays
- `PHASCALE` present and ≠ 1.0 (rescaled amplitudes), or `ZSUPTHR` ≠ 18

Negative values are allowed. They are kept and counted, never clipped. A
scaled column (TZERO/TSCAL, e.g. uint16 via TZERO=32768) is rejected.

## Scripts

- `discover.sh` / `scripts/discover.py`: documentation tooling (listings,
  HEAD, header range reads) that regenerates `sources.tsv`.
- `download.sh` + `scripts/download_check.py`: the bounded prefix fetch.
- `build.sh`: first runs `scripts/selftest.py` on synthetic IXPE-like FITS
  files. The self-test covers Q descriptors, single- and multi-member gzip,
  truncated prefixes in the table and heap phases, a THEAP gap, a
  non-contiguous heap, and negatives: DU1, TZERO/TSCAL, a 32-bit P
  descriptor, ROI/rectangle mismatch, an out-of-range heap, a zero-length
  array, constant/low-range/NUM_PIX failures, PHASCALE=0.688, ZSUPTHR=26
  (PHASCALE=1.0 with XPPEDMAP=T must pass), OBS_ID, NAXIS1, too few rows,
  corrupt deflate, and pin mismatches. Then `scripts/build.py` writes
  `samples/<id>/ixpe_gpd_du2_l1_pix_phas_roi_adc_i16/<file stem>.bin`,
  `index/<id>/samples.jsonl` (min/max from stored int16) and
  `filtered/<id>/file_stats.json`.
- `verify.sh`: an independent re-decode with the `gzip` module, using its own
  FITS card reader, TFORM arithmetic and descriptor reads. It compares the
  stored bytes exactly and re-checks the index, stats, hashes, floors,
  duplicates and the manifest counts.

## Rights

The NASA SMD data license reads: "Unless the data file is marked with a
restrictive notice or license, data that is provided from a NASA-led mission
including observations, engineering, calibration, and auxiliary data are
licensed as Creative Commons Zero." The HEASARC policy adds: "HEASARC
materials are all available freely for your use." IXPE is NASA-led (MSFC),
the L1 headers carry no restrictive notice, and only unencrypted public data
are used.
