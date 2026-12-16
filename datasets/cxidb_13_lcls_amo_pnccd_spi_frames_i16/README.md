# CXIDB ID 13: LCLS AMO back-pnCCD single-shot T4 phage diffraction frames (int16)

The material is single-shot X-ray free-electron-laser diffraction frames of
aerosolized T4 bacteriophage. They were recorded by the **back pnCCD** of the
CAMP end-station at the LCLS AMO beamline in experiment **amo15010**
(18-20 June 2010, 1.0 nm). The pixels are the native dark-subtracted signed
int16 ADU of the per-event CXI (HDF5) files in
[CXIDB entry 13](https://cxidb.org/id-13.html) (Kassemeyer et al., Opt.
Express 20, 4149 (2012), doi:10.1364/OE.20.004149; dataset
doi:10.11577/1096915).

- Licence: CC0. The page says "Licensed under the CC0 Public Domain
  Dedication Waiver." Its JSON-LD has
  `"license" : "http://creativecommons.org/about/cc0"`. Both are checked by
  `download.sh` and `build.sh`, as is a link to every pinned tar.
- Output: 1 primary series `back_pnccd_frame_i16`, made of 69 samples
  (23 runs x 3 shots) of 1024x1024 int16 (2,097,152 B each),
  144,703,488 B in total.
- Download: 23 byte-range tar prefixes totalling 100,217,349 B (length and
  SHA-256 pinned), plus the landing page.

## Selection and homogeneity

- **Campaign.** Entry 13 holds 6 amo10510 tars (26 June 2010) and 53 amo15010
  tars (18-21 June 2010). Only amo15010 is used. amo10510 is a separate
  beamtime with a different file layout: 511-row halves, a short sample
  name, no dark-calibration notes.
- **Geometry cut-over inside amo15010.** I surveyed the first member of
  every amo15010 tar, then the 3 kept members of each:
  - every file up to and including the 1st shot of r0133
    (2010-06-20 11:59:29) stores the back-pnCCD halves as **512**x1024;
  - every file from the 2nd shot of r0133 (11:59:31) onward stores them as
    **511**x1024. Apart from the dims and the per-shot values, the CXI
    metadata is identical.

  Rather than mix two frame geometries, the recipe keeps the **23 tars
  r0068-r0131** whose kept shots are all 512x1024. That excludes r0133-r0188
  (28 tars) and the empty 10,240-byte r0070. Row counts are pinned per member
  in `scripts/sources.tsv` (`half_rows`) and enforced.
- **Detector.** Each file has four 512x1024 halves. They are identified by
  their `description` dataset, not by index:

  | index | description |
  |---|---|
  | `detector_1` | `font pnCCD top half` (sic) |
  | `detector_2` | `front pnCCD bottom half` |
  | `detector_3` | `back pnCCD top half` |
  | `detector_4` | `back pnCCD bottom half` |

  The front pnCCD (corner z = 64 mm, wide angle) is almost pure readout
  noise: 0.05-1.7 % of pixels with |v|>20 in probes. The back pnCCD
  (z = 0.777 m in every kept file) records the small-angle speckle pattern.
  Only the back pnCCD is emitted; the front one would be a second, weaker
  regime, not a useful sibling.
- **Records.** One sample is one shot, top half (`detector_3`, rows 0-511)
  then bottom half (`detector_4`, rows 512-1023), each in stored orientation
  (no flip, mask or offset). The recipe takes the first 3 members in tar
  order from every run, with no hit/miss selection. Run tars are CXIDB's
  "selected runs", not hit-filtered by this recipe. No shots are
  concatenated.
- **Dark offset.** Dark-calibration runs 73, 113 and 127 are used by the kept
  shots (note recorded in each index row). The modal value is 0 for runs on
  darks 73/113 and -5/-6 ADU for r0129/r0131 on dark 127, a residual offset
  of the Cheetah/CASS dark subtraction. The detector, pipeline and ADU scale
  are the same.

## Realized statistics

These come from a scratch build of all 69 frames with this recipe's code,
from the pinned prefixes:

| quantity | value |
|---|---|
| min / max over all frames | -526 / 13,477 ADU |
| order-0 entropy per frame | 3.80-6.06 bits/value (median 4.14) |
| distinct values per frame | 407-8,777 (modal fraction at most 0.152; no constant rows) |
| fraction of pixels with \|v\| > 20 ADU, per frame | min 0.0069, median 0.0286, max 0.186 |
| halves whose pixel sum equals `data_sum` exactly | 88 of 138 |

The other 50 halves are congruent to `data_sum` modulo 2^16, because
Cheetah's accumulator wraps on strong frames. Build and verify require this
congruence for every half, as an independent decode check.

Strict v2 risk (screener note 6): most pixels are near-zero readout noise.
The median frame has about 2.9 % of pixels above 20 ADU, and
order-0 entropy is about 4.1 bits, far below the 6-7 bit noise-dominated
profiles. Per-frame `frac_abs_gt20` and `entropy_bits` are in every index
row. After a build, `filtered/<id>/ingest_stats.json` holds the aggregate.

## Decode

`scripts/cxi_h5.py` is a deliberately narrow pure-stdlib HDF5 reader. It
supports only:
- superblock v0/1 and v1 object headers with continuations;
- symbol-table groups (TREE/SNOD/HEAP; soft links skipped);
- contiguous string and scalar datasets;
- 2-D int16 datasets with a chunked layout (v1 B-tree type 1) and a filter
  pipeline of exactly `[deflate]`.

Anything else fails loudly: shuffle or other filters, a non-zero chunk
filter mask, a dims or dtype mismatch, missing or duplicate chunks. Edge
chunks are cropped to the dataset extent; 512 is a multiple of 64, but the
self-test covers 130x300, 511x256 and 1x5. `scripts/synth_h5.py` writes
synthetic files of the same structure. `build.sh` and `verify.sh` first run
the self-test, which covers:
- edge chunks;
- a 2-level chunk B-tree with keys out of raster order;
- full-frame assembly;
- `data_sum` wrap;
- rejection of shuffle, wrong dims, wrong description, wrong `data_sum` and
  wrong sample;
- tar truncation;
- degenerate-frame rejection.

`verify_frames.py` extracts members with the stdlib `tarfile` module instead
of the manual ustar walk. It recomputes the statistics with its own code,
byte-compares every sample, and checks the sample directory against the
index, the realized pins, and the manifest totals.

## Download notes

cxidb.org is served through Cloudflare, which intermittently answers a Range
GET with a full-body `200`. Probes saw it on the 640 MB, 896 MB and 4.3 GB
tars. `download.sh` therefore:
- sends `--max-filesize` with every chunk;
- requires an exact `206 Content-Range: bytes S-E/<pinned tar size>`;
- retries with backoff;
- resumes partial prefixes;
- bounds transfers by stall (`--speed-limit/--speed-time`).

Every completed prefix is validated in full before it is renamed into place:
length, SHA-256, tar checksums, names, offsets and sizes against
`scripts/sources.tsv`, then HDF5 decode, `data_sum` congruence and the
degeneracy rules.

`scripts/discover_pins.py` documents how `sources.tsv` was resolved on
2026-12-16:
1. tar links from the ID 13 page;
2. HEAD sizes;
3. 512-byte header range GETs to locate the first 3 members;
4. one fetch per prefix for its SHA-256 and the member geometry;
5. the 512-row filter.

## Files

- `download.sh`, `build.sh`, `verify.sh`: the script contract; logs go to
  `$DATA_DIR/logs/<id>/`.
- `scripts/cxidb13.py`: pins, licence check, range-header check, prefix
  validation, build, self-test.
- `scripts/verify_frames.py`: the independent verifier.
- `scripts/cxi_h5.py`, `scripts/synth_h5.py`: the HDF5 reader and the
  synthetic writer.
- `scripts/sources.tsv`, `scripts/discover_pins.py`: the pins and how they
  were resolved.

## Novelty

`novelty.py --url https://cxidb.org/ --terms cxidb pnCCD "single particle"`
finds no recipe, registry or downstream match (only this candidate's ledger
row). The nearest local 16-bit diffraction families are:
- `irrmc_aps19id_adsc_q315_diffraction_frames_u16`: unsigned Bragg frames
  with a +40 pedestal;
- `empiar_10318_microed_diffraction_frames_u16`;
- `zenodo_silicon_diffraction_tiff_u16`.

All three are unsigned crystalline diffraction. This family is signed,
zero-centred, dark-subtracted pnCCD data from non-crystalline single
particles. Its Strict v2 standing has not been measured yet; the gate
decides it at build time.
