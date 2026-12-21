# LRO LOLA GDR polar laser-return count maps (uint8) development

## Outcome

Accepted `nasa_pds_lro_lola_gdr_polar_shot_count_u8`. It holds seven whole LRO LOLA Gridded Data Record polar LDEC
"COUNT" maps. Each pixel holds the number of LOLA laser returns binned into it to build the matching LDEM elevation
grid, and the maps are emitted as native uint8, one map per sample.

This is a separate family from the accepted `nasa_pds_lola_rdr_spot_radius_range_i32`. That recipe holds per-shot RDR
radius and range values (int32 mm). This one holds the gridded per-pixel sampling-density product (LDEC). It is also
distinct from `pgc_arcticdem_v41_mosaic_dem_count_u8`, which counts stereo strip DEMs on Earth and forms
piecewise-constant strip plateaus. These counts are Poisson-like and laid down along orbit tracks. Strict v2 does not
even place ArcticDEM nearest. Novelty kind: new source of a per-pixel observation-count raster.

## Source and rights

- Source: NASA PDS Geosciences Node, volume `lrolol_1xxx`, `data/lola_gdr/polar/img/ldec_<cap>_<scale>.img` + `.lbl`
  (PDS3). The fallback mirror is imbrium.mit.edu (same bytes; not used in the logged run).
- Data set `LRO-L-LOLA-4-GDR-V1.0`, product version `V2.1`, producer LRO LOLA Team (D. E. Smith, GSFC).
  - North maps: created 2016-09-15, data 2009-07-13..2016-04-21, through LRO_ES_45.
  - South maps: created 2017-06-15, data through 2017-02-02, LRO_ES_54.
- Pinning: per-file IMG/LBL sizes and MD5s come from the PDS volume list `lrolol_1xxx_261215.md5` (in `sources.tsv`).
  Per-file SHA-256 is recorded at download.
- License: NASA SMD Scientific Information Policy (SMD-funded information is made publicly available; mission data
  released as soon as possible). No restriction appears in the labels or the volume. This is the same basis as the
  accepted recipes from the same volume and host.

## Shape and conversion

Each natural record is one complete LDEC map product: a headerless FIXED_LENGTH raster with
`LINES = LINE_SAMPLES = FILE_RECORDS = RECORD_BYTES`, `SAMPLE_BITS 8`, `SCALING_FACTOR 1`, `OFFSET 0`. The IMG content
is the decoded raster, so each sample is the file copied unchanged, row-major. The label says `LSB_INTEGER`, but label
maxima of 199 and 159 show the values are unsigned counts, so they are stored as uint8 with no change.

Zero is a real count (no return in the pixel) and stays in place. The selection takes at most one map per
(pole, pixel size). Same-scale pairs are byte crops of each other: `ldec_85s_40m` lies inside `ldec_80s_40m`.

## Accepted output

| product | shape | bytes | max | zero frac | distinct |
|---|---|---|---|---|---|
| ldec_75n_120m | 7624² | 58,125,376 | 199 | 0.394 | 177 |
| ldec_80n_80m | 7600² | 57,760,000 | 98 | 0.416 | 98 |
| ldec_85n_40m | 7584² | 57,517,056 | 36 | 0.418 | 35 |
| ldec_875n_20m | 7584² | 57,517,056 | 13 | 0.532 | 14 |
| ldec_75s_60m | 15248² | 232,501,504 | 159 | 0.322 | 122 |
| ldec_80s_40m | 15200² | 231,040,000 | 76 | 0.358 | 70 |
| ldec_875s_20m | 7584² | 57,517,056 | 28 | 0.322 | 27 |

- Primary samples: 7
- Primary values = bytes: 751,978,048
- Median sample: 57,760,000 values
- Strict v2: OK
  - nearest family: `nist_mds2_4283_aztec_ebsd_detected_band_count_u8`, fdist 0.356, d_bf 0.26, c_top3 0.335
  - best_bf 2.70 (top op `zl.sparse_num`), gap_pct −2.93
  - no redundant series, sibling clones, fill warnings or interleave warnings

### Known redundancy (judge finding)

All maps are centred on the pole, and their pixel grids are aligned. Wherever two maps of the same pole overlap and
their pixel sizes are integer multiples, the coarser map is the exact k×k block sum of the finer one:

- 2×2 sums:
  - 875N_20M → 85N_40M
  - 85N_40M → 80N_80M
  - 875S_20M → 80S_40M
- 3×3 sums:
  - 85N_40M → 75N_120M
  - 875S_20M → 75S_60M

This affects 55,919,360 values (7.4%), which are derivable from another sample. The 1.5× pairs (80/120 m, 40/60 m) are
not derivable pixel by pixel. The overlap is inherent to this product line:

- A selection with no derivable pairs would leave at most 4 samples.
- The remaining 92.6% is unique.
- The README calls the maps "nested binnings" and does not claim they are independent.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh` (run by the judge): verify ok, 7 samples, 751,978,048 bytes.
  - verify.py is independent of ldec.py.
  - It checks IMG/sample byte equality, MD5 against the PDS list, SHA-256 against the index, and recomputed min/max
    against the label.
- build.sh reads only local files: ldec.py's build path makes no network calls. No credentials appear in any script.
- Bytes (stdlib scripts in `/tmp/autocollect/<id>/`):
  - Full histograms from ingest_stats: zero is the mode in every map, and nonzero p99 scales with pixel area.
  - Radial profiles: about 1% zeros at the pole, about 50% in the corners.
  - Row snippets show irregular track counts.
  - Exact block-sum tests over 4–6 row bands per pair gave the redundancy figures above.
- Rights: the judge fetched the NASA SMD policy page and cross-checked the accepted sibling recipe on the same volume.
- Novelty:
  - Run through a `/tmp` shim, because the repository's `novelty.py` crashes with `Invalid IPv6 URL` on a malformed
    URL in some recipe. This tooling bug should be fixed separately.
  - `--url` matches only the RDR sibling.
  - `--type`/`--instrument` return 0.
  - Vocabulary nearest concept: `stereo_dem_observation_count` (ArcticDEM).
  - No downstream hits.
- Volume and population:
  - Probed the cylindrical LDEC directory: 168 products. `ldec_4/16/64/128` are 16-bit; the 144 `ldec_1024` tiles are
    2011-generation and 472 MB each.
  - So the polar u8 set is the coherent population, and 7 samples is limited by the source.
