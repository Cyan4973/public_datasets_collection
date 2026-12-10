# MSL Curiosity CheMin EDA Co-Kalpha photon-count diffraction maps, native uint8

These are raw 2-D powder X-ray diffraction patterns measured on Mars by CheMin
(Chemistry and Mineralogy) on the Curiosity rover. They come from the NASA PDS
Geosciences Node data set `MSL-M-CHEMIN-2-EDR-V1.0` (volume `mslcmn_0xxx`).

CheMin shines a collimated Co-anode X-ray beam through a vibrating powder cell
onto an e2v CCD-224 (600 x 582) operated in single-photon-counting mode. In
"fully processed" mode the instrument FPGA turns each CCD readout into a 1/0
map, where 1 is an event whose energy falls in the Co-Kalpha window, and sums
those maps over a minor frame into a 582 x 600 counting array. The EDA product
type (APID 151 `ChmnDiffractionAll`, single plus split-pixel events) holds that
array. The result is an energy-filtered transmission Debye-Scherrer pattern:
arcs around the direct-beam position near the right edge of the frame.

Each sample is the `IMAGE` object of one EDA product: 582 lines x 600 samples,
uint8, row-major, copied unchanged. The unit is photons per pixel per minor
frame.

## Selection (bounded subset)

The full EDA population is 3,309 products (1.155 GB of images), which is above
the 1 GB cap. Consecutive minor frames of one analysis night show the same ring
pattern with independent Poisson noise, so the subset favours breadth across
nights:

- candidates: every `index/index.tab` row with `PRODUCT_TYPE == CHEMIN_EDA`
  (3,309 rows, 319 sols, sol 32-4926, releases 0001-0043). ED1, EDS, the
  EEA/EE1/EES energy histograms, EFM film mode, ETR, EHK and ECC products are
  never used.
- eligibility: the detached label must pass strict checks (see `manifest.toml`
  `deterministic_notes`): 349,500-byte record, ^IMAGE at byte 301, 582 x 600
  `MSB_UNSIGNED_INTEGER` 8-bit image, `ChmnDiffractionAll`,
  `COMPLETE_CHECKSUM_PASS`, and a label MD5 that matches the volume manifest.
  All 3,309 labels passed during discovery.
- per sol, products are sorted by label SCLK and 4 evenly spaced ones are kept,
  at positions floor((2j+1)n/8). Sols with 4 or fewer frames are kept whole.
  Sols carry 1-20 EDA frames, mostly 6 (110 sols) or 15 (147 sols).
- result: 1,262 products pinned in `sources.tsv` (1,236 emitted after the
  quality and duplicate policy), 441,069,000 bytes of `.img`
  plus 9,371,368 bytes of `.lbl`.

`discover.sh` documents the metadata-only resolution. `download.sh` only
fetches what `sources.tsv` pins.

## Quality policy

A frame with fewer than 1,000 non-zero pixels (tube off or empty readout) or
fewer than 3 distinct values is dropped and logged in
`filtered/<id>/build_summary.json`. No frame is patched.

CheMin re-processes or re-downlinks stored minor frames on later sols,
sometimes with a different energy window. Such a copy repeats an acquisition
that is already in the pull, so frames are deduplicated by their housekeeping
acquisition key: `TIME` (big-endian uint32 at housekeeping bytes 192:196) and
`RAW_FRAME_NUMBER` (big-endian uint16 at bytes 218:220), as defined in
`CHMN_EDR_HOUSEKEEPING.FMT`. In `sources.tsv` order, a frame is dropped when
its IMAGE bytes are identical to an earlier kept frame, or when its key equals
the key of an earlier kept frame.

A re-processing can also shift the minor-frame boundary by one CCD frame, so
`TIME` and `RAW_FRAME_NUMBER` both change and the key rule misses it. A fourth,
content-based rule catches this case. Each frame's set of non-zero pixel
positions A is compared with the set B of every earlier kept frame, and the
frame is dropped when |A & B| / min(|A|, |B|) >= 0.6. The 0.6 threshold has
a wide margin. Across all pairs of the emitted output, same-night frames
included, containment is at most 0.322 (sol-741 vs sol-2469 frames), typically
0.1-0.3. Re-processed copies
measure 0.99-1.0.

The rules apply in order: quality, identical payload, key, containment.
Payload hashes, keys and masks are registered only for kept frames. `verify.sh`
reads the key from the raw bytes on its own, recomputes the containment rule
with a different mask representation, and requires the same drop set. It also
fails on duplicate payloads, duplicate keys, or containment >= 0.6 between any
two emitted sample files.

19 frames are dropped as duplicates (pairs checked pixel by pixel on the
downloaded files):
- sol 278 `CMB_422135233EDA02780060082CH12331M1`: byte-identical image to the
  sol-273 frame `CMB_421697621EDA02730060068CH12330M1` (key 421679167 / 181;
  the two files differ in only 2 housekeeping bytes);
- sol 73 `CMA_403989001EDA00730050104CH12021M1`, a copy of a sol-72 frame:
  99.4% of pixels equal, and its 18k non-zero pixels are a subset of the
  original's 20k;
- all 4 selected frames of sol 591 (copies of sol 587) and of sol 1236
  (copies of sol 1229): 99.5% and 98.9-99.0% of pixels equal;
- all 4 selected frames of sol 3123 (copies of sol 3114): about 8k non-zero
  pixels each, a strict subset of the original's 48k (narrower window);
- all 4 selected frames of sol 3845 (copies of sol 3843): 91-92% of pixels
  equal, with about 48k non-zero pixels against the original's 37k (wider
  window);
- sol 278 `CMB_422137428EDA02780060082CH12331M1` (containment rule): a
  re-processing of the kept sol-273 frame
  `CMB_421699819EDA02730060068CH12330M1`, with containment 0.995. The
  minor-frame boundary is shifted by one CCD frame, so the keys differ
  (`TIME` 421690023 / `RAW_FRAME_NUMBER` 1262 against 421690033 / 1263).
  99.83% of pixels are equal, and so are 48,298 non-zero values.

## Dominant value (zeros)

Between 83% and 95% of pixels are 0 in the probed frames. That is the physics:
CheMin counts single photons, and in one minor frame most pixels receive no
Co-Kalpha photon. A zero is a genuine count, not fill or no-data. The signal
lives in the spatial structure of the rings and in counts of 1-20 or more along
them. Hot spots near the beam reach about 150.

Probed frames (one per era, sol 32 / 433 / 1499 / 2498 / 3506 / 4926): zero
fraction 0.937 / 0.834 / 0.853 / 0.858 / 0.945 / 0.876, mean 0.06-0.19
photons/pixel, 6-24 distinct values, zlib -9 ratio 0.06-0.13.

## Calibration vs sample cells

Calibration-standard analyses and sample analyses carry the same quantity on
the same detector, and both are kept. The index does not flag the cell type.
`build_summary.json` records, per product, the sequence id, sol, SCLK, start
time and the housekeeping `RAW_FRAME_NUMBER`, `SAMPLE_WHEEL_POSITION` and
frames-per-major-frame parameter as auxiliary metadata. These are not emitted
as series. The housekeeping bytes never enter the primary output.

## Source and rights

- Data set: `MSL-M-CHEMIN-2-EDR-V1.0`, volume
  https://pds-geosciences.wustl.edu/msl/msl-m-chemin-2-edr-v1/mslcmn_0xxx/
- Citation (catalog `chemin_edrds.cat`): Vaniman, D., Mars Science Laboratory
  Chemistry & Mineralogy EDR Data V1.0, MSL-M-CHEMIN-2-EDR-V1.0, NASA
  Planetary Data System, 2012.
- Rights: NASA PDS public archive under the NASA SMD scientific information
  policy (https://science.nasa.gov/researchers/science-data/science-information-policy/),
  the same basis as the accepted `nasa_pds_msl_chemcam_libs_edr_spectra_u16`
  and `nasa_pds_msl_sam_tls_laser_scans_i16`. Anonymous HTTPS access. The
  volume carries no explicit CC/PD text and no stated restriction.
- Pins: `index.tab` MD5 `d816fba2dd03a1bda0e483710b723cef` (2026-10-30). Volume
  MD5 manifest `mslcmn_0xxx_261207.md5` (the file name changes with each
  release; the screener saw `_260730`). `sources.tsv` sha256
  `5e7f42ba85eb4f6407dbe4f349f6c1731f2b18613facd87bdacbc7d7d4205ae8`.

## Scripts

- `download.sh`: resumable curl (`-C -`, `--retry 10`, stall-based speed
  limit, no `--max-time`), 4 in parallel. Checks size and MD5 per file, then
  runs `scripts/chemin.py check` (label and layout) on every pair.
- `build.sh`: `scripts/chemin.py build`. Slices bytes 300-349,499 and writes
  `samples/<id>/chemin_eda_coka_photon_count_map_u8/NNNN_solSSSSS_<product>.u8`
  plus `index/<id>/samples.jsonl` and `filtered/<id>/build_summary.json`.
- `verify.sh`: `scripts/verify_chemin.py`, which does not import `chemin.py`.
  It uses an independent label scanner, takes the image offset from ^IMAGE and
  the size from LINES x LINE_SAMPLES x SAMPLE_BITS/8, byte-compares every
  sample, re-derives the housekeeping acquisition key and the containment rule,
  and checks the index fields, the drop set, duplicate payloads, keys and
  near-copies among emitted samples, and the manifest totals.

## Realized scope

Every number below comes from the rebuilt `filtered/<id>/build_summary.json`.

- 1,236 samples of 349,200 bytes each (582 x 600 uint8), 431,611,200 bytes in
  total, in one primary series.
- 314 of the 319 EDA sols, spanning sol 32-4926 (2012-09-08 to 2026-06-15).
  There is no gap year. Frames per calendar year: 2012 79, 2013 94, 2014 96,
  2015 128, 2016 186, 2017 20, 2018 76, 2019 115, 2020 92, 2021 94, 2022 48,
  2023 68, 2024 79, 2025 50, 2026 11. Sols per year range from 3 (2026) to 47
  (2016).
- 1,262 frames pinned and 26 dropped:
  - 7 near-empty frames with 101-749 non-zero pixels: sol 84, sol 149, three
    of the four selected frames of sol 301, sol 2622 and sol 4340. The fourth
    sol-301 frame (1,521 non-zero pixels) is kept;
  - 1 byte-identical re-downlink (sol 278);
  - 17 re-processed or re-downlinked copies with the same housekeeping
    acquisition key as a frame already kept (sol 73, plus every selected frame
    of sols 591, 1236, 3123 and 3845; see Quality policy);
  - 1 re-processed copy caught by the containment rule (the second sol-278
    frame).
- The 5 sols without a kept frame are 84, 591, 1236, 3123 and 3845.
- Zero fraction per frame: 0.822 min, 0.869 median, 0.996 max (5th-95th
  percentile 0.839-0.950).
- Mean count 0.053-0.188 photons/pixel (5th-95th percentile).
- Frame maximum: 8 / 101 / 165 at the 5th / 50th / 95th percentile, 176
  overall. Distinct values per frame: 3-30, median 18. The sparsest kept frame
  has 1,521 non-zero pixels, and 3 frames have fewer than 5,000.
- 1,002 frames have housekeeping `SAMPLE_WHEEL_POSITION` 0. The rest carry
  other wheel positions. This is auxiliary only; cell type is not resolved.
- 1,232 frames were taken at 180 frames per major frame and 4 at 120.
