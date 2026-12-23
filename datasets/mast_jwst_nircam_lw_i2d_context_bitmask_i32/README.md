# JWST NIRCam LW Level-3 i2d mosaics: CON drizzle-context input bitmask (int32)

The recipe collects 19 whole **native int32 drizzle-context (CON) planes** of JWST NIRCam
long-wavelength mosaics. Each comes from the `CON` extension of a MAST Level-3 `*_i2d.fits`
product, the resampled mosaic written by the `calwebb_image3` resample step. There is one
observation-level mosaic per program, from 19 different public programs, and at most one per
NIRCam dither template: mosaics taken with the same template have near-identical CON planes.
Only the HDU headers and the CON data unit are range-read from the anonymous MAST bucket. The
0.29-0.35 GB mosaics are never fetched whole.

- Source: `https://stpubdata.s3.amazonaws.com/jwst/public/` (MAST public bucket, AWS Open
  Data, anonymous, not requester-pays). Objects are pinned by S3 `versionId`, ETag, size, HDU
  layout and header SHA-256 in `sources.tsv`. The CON bytes of all 19 rows are also
  SHA-256-pinned (see Pins below).
- License: public domain, NASA mission data at MAST. MAST Data Use Policy
  (<https://archive.stsci.edu/publishing/data-use>): "Most data hosted at MAST are in the
  public domain. Per NASA policy, they are licensed under CC0 and therefore do not have
  restrictions on use." The named exceptions are exclusive-access data, community HLSPs
  (CC BY 4.0) and DSS/GSC. JWST pipeline products from the anonymous `jwst/public/` prefix are
  none of these. This is the same basis as the accepted `mast_jwst_nircam_sw_rate_dq_flag_word_u32`,
  `mast_jwst_nircam_sw_uncal_ramps_u16` and `mast_jwst_nirspec_g395h_tso_x1dints_flux_f64`.
  `download.sh` re-checks the policy page (best effort).
- Output: one series, `nircam_lw_i2d_con_context_bitmask_i32`. It has 19 samples and
  209,340,218 int32 values (837,360,872 bytes); each sample has 10.3-12.5 M values. The
  transfer is 839,155,112 bytes: the CON planes plus 1,794,240 bytes of headers.

## Material

`calwebb_image3` drizzles all calibrated exposures (`*_cal.fits`, one per detector per
exposure) of an observation and filter onto one output grid. Alongside SCI/ERR/WHT it writes
the **context image**. For every output pixel, bit *k* of the 32-bit word is set when input
image *k* contributed flux there. Input *k* is the *k*-th row of the `HDRTAB` table. When there
are more than 32 inputs, further 32-bit planes are added (`NAXIS3 > 1`). This recipe keeps only
mosaics with 17-32 inputs, so the whole record is a single plane.

With both LW detectors (`MODULE = MULTIPLE`: NRCALONG and NRCBLONG), consecutive inputs
alternate between modules. The interior of the mosaic is therefore dominated by words such as
`0x2aaaa`/`0x15555` (18 inputs) or `0xaaaaaa`/`0x555555` (24 inputs). Partial-coverage words
appear along dither edges, the inter-module gap, detector edges and the footprint border. `0`
means no input covers the pixel. The number of meaningful bits equals the input count. Realized
input counts are 18 (5 mosaics), 20 (2), 22 (1), 24 (7), 30 (1) and 32 (3). So the third byte
is always used (max word > 0xFFFF), and four mosaics reach the top byte. In the 32-input
mosaics, bit 31 makes the words negative. They are kept as native signed int32 and never reinterpreted.

This is input-provenance bookkeeping from the resample step. It is not a detector-quality flag
word like the JWST/HST DQ recipes, nor a retrieval quality indicator like GOES PQI. The
quantity is new to the corpus (proposed `measurement_type = drizzle_context_input_bitmask`).
Planes are piecewise constant along rows, with tens of runs per row, so they compress very
strongly. In the discovery centre stripes, 0 covered 0.7-16% of the pixels. Exact per-sample
zero and top-word fractions come from build, in `ingest_stats.json`.

## Selection (discover.sh, re-run 2026-12-22 for repair 1)

1. `Mast.Caom.Filtered` (JWST, `NIRCAM/IMAGE`, PUBLIC, calib_level 3) returned 20,003
   observations. Observation-level LW full-frame imaging products
   (`jwPPPPP-oOOO_tTTT_nircam_<clear|LW pupil>-<LW filter>`) number 4,819, in 473 programs.
2. Programs are walked in a fixed `sha256("jwst-nircam-lw-i2d-con:" + program)` order. Per
   program, at most the 3 deepest observations are probed, and the first passing one is
   accepted.
3. Rules: the primary and CON regime cards, `MODULE = MULTIPLE`, CON `BITPIX 32`, `NAXIS3 1`
   (no BZERO/BSCALE/BLANK), HDRTAB rows 17-32, and a CON plane of at most 50,000,000 bytes
   (larger mosaics are skipped, not tiled). A 16-row centre stripe must reach a word above
   0xFFFF with at most 80% zeros.
4. **Dither-template rule.** The key is (n_inputs, `PATTTYPE`, `PRIDTPTS`, `NUMDTHPT`,
   `SUBPXPAT`, `SUBPXPTS`, `SMGRDPAT`, `EXPRIPAR`), using primary-header card values or "" when
   a card is absent. These cards are stored as columns of `sources.tsv`, and a candidate
   whose key equals an accepted key is rejected. Parallel-coordinated mosaics carry no dither
   cards, so all of them with the same input count share one key. This dropped jw06511 (key of
   jw01208), although its plane differs.
5. **Band near-duplicate pre-check.** The template cards miss some cases. For example, a
   FULLBOX 4×3 mosaic labelled `SMALL-GRID-DITHER` has the same geometry as one labelled
   `STANDARD`. So three 64-row CON bands (the centre and ±600 rows) of each candidate are
   range-read and compared with the bands of the accepted mosaics that have the same input
   count. The comparison is centre-aligned, searches dy/dx within ±16 px and refines by ±2 px,
   and takes the equal-word fraction over positions where either word is nonzero. A score of
   0.97 or more rejects the candidate. On the 20 planes of the first download this band metric
   gave 0.977-0.995 for same-template pairs and at most 0.967 for distinct templates. It runs
   0.01-0.035 above the whole-plane metric that `verify.sh` enforces.
6. HTTP 4xx replies are cached as deterministic rejections. Other curl failures (5xx, timeouts,
   connection errors) are retried, then abort the run, and are never cached. The jw01410 o032
   failure recorded in the first run as "transient" is an HTTP 404 (object absent from the
   bucket).
7. Result: the walk covered **all 473 programs** (1,178 probes) and accepted 19 mosaics. The
   eligible population is exhausted below the 20 target. Rejections:
   - 471 for the input count
   - 399 single-module
   - 160 multi-plane
   - 92 over the size ceiling
   - 32 template duplicates (jw05437, jw02045, jw06777, jw04125, jw05255 and jw06511 among
     them, i.e. the 5 pairs flagged by the judge plus jw06511)
   - 4 band near-duplicates (jw07119-o001 ~ jw02918-o001 at 0.977, jw05014-o004 ×3 ~
     jw01234-o006 at 0.987)
   - 1 HTTP 404

   All 19 mosaics have `CAL_VER 3.0.0`, `SDP_VER 2026_2a` and CRDS context `jwst_1584.pmap`.
   Observation dates run from 2022-05-13 to 2026-06-26. Filters: F277W 6, F356W 4, F250M 3,
   F322W2 3 (2 with the F323N pupil), and F300M, F410M and F430M 1 each.
   - Kept from the first selection (14): 01208, 01283, 01995, 02640, 01939, 03435, 01764,
     01685, 01210, 01180, 12761, 07583, 02918, 01286.
   - Refill (5, from programs walked after the first run stopped): 01234, 01963, 01073,
     02736, 03859.

## Pins

- All 19 rows are pinned by S3 `versionId`, ETag, object size, the HDU layout and one SHA-256
  over all header pieces. Every reply must be an HTTP 206 with the exact Content-Range, the
  pinned ETag and the pinned `x-amz-version-id`.
- **SHA-pinned CON bytes (all 19 rows):** `discover.py` leaves `con_sha256` empty. The column
  is then frozen from the `con.bin` SHA-256 that `download.sh` recorded in `download_plan.tsv`
  after its 206 / Content-Range / ETag / versionId validation:
  - the 14 rows kept from the first selection were frozen after the first download
    (2026-12-22);
  - the 5 refill rows (jw01234-o006, jw01963-o001, jw01073-o007, jw02736-o001,
    jw03859-o001) were frozen after the repair-1 download (2026-12-22).

  `download.sh`, build and verify require byte-identical `con.bin`. As a fallback, verify
  accepts the `download_plan.tsv` SHA-256 for a row whose `con_sha256` is empty, and it fails
  when neither pin exists.
- Because of this freeze step, a fresh `discover.sh` run from its cache reproduces
  `sources.tsv` byte for byte except for the `con_sha256` column. The last column,
  `band_dup_peer`, is `none` when a mosaic had no earlier same-input-count peer.

## Decode

The FITS header blocks are walked by `EXTNAME` from the range pieces: PRIMARY, SCI, ERR, CON,
WHT, VAR_POISSON, VAR_RNOISE, VAR_FLAT, HDRTAB. Each next header offset is computed from the
cards (`|BITPIX|/8 * prod(NAXISi)` padded to 2,880) and checked against the pins.
`con.bin` must contain exactly `NAXIS1*NAXIS2*4` bytes. These big-endian two's-complement int32
words are byte-swapped with `array('i').byteswap()` and written as little-endian int32 in FITS
order, row-major `[NAXIS2][NAXIS1]`.

## Scripts

- `discover.sh` / `scripts/discover.py`: metadata probes only. They write `sources.tsv`; scratch
  goes to `/tmp/autocollect/<id>/discover`.
- `download.sh`: runs the self-test, fetches the evidence page best-effort, and does a liveness
  check. Per file it fetches every pinned header piece (`h_<offset>.bin`) and the CON plane
  (`con.bin`, in 8 MiB resumable sub-ranges). Each reply is validated: HTTP 206, exact
  Content-Range, pinned ETag and versionId. Then `scripts/check_payload.py file` re-walks the
  chain, checks the header SHA-256, the byte count and the CON semantics, and records the
  `con.bin` SHA-256 in `download_plan.tsv`.
- `build.sh` / `scripts/build.py`: local only. Writes the samples, `samples.jsonl` and
  `filtered/.../ingest_stats.json`.
- `verify.sh` / `scripts/verify.py`: an independent card reader, walker and byte-slicing
  decoder. It byte-compares every sample and recomputes min/max, distinct count, zero fraction,
  top-word fraction and bit union against the index. It also checks the scope and the manifest
  totals. It re-reads the template cards from each local primary header, which must equal
  `sources.tsv` and be unique. Its **near-duplicate guard** is fatal: for every pair of
  samples with the same input count it starts at the centre-aligned offset, searches dy/dx
  within ±16 px in 2-px steps on every 40th row and 7th column, and refines by ±2 px. It then
  computes the equal-word fraction over positions where either word is nonzero, on every 5th
  row, and fails at 0.95 or more, printing the worst pair. On the first 20-plane selection it
  measured 0.969-0.993 for same-template pairs and at most 0.944 for distinct templates.
- `scripts/selftest.py`: synthetic walker/decoder checks, the template key, the near-duplicate
  guard on synthetic coverage planes (same template shifted by 3/5 px → 1.000, different
  dither → 0.16) and 21 rejection paths.

## Caveats

- Context words are low-cardinality bookkeeping and extremely compressible: piecewise-constant
  rows, with words repeating across mosaics that share an input count. They are kept as primary
  because they are a published, machine-facing per-pixel product of the pipeline. A judge may
  reasonably weigh that low entropy.
- 15 of 19 mosaics use at most 24 bits, so the top byte is zero there. Every sample exceeds
  0xFFFF, so the series is not hollow under the 16-bit rule.
- Fill: zero or a single module word is not expected to reach 80%. Build prints a
  `FILL_WARNING` and verify a `WARNING` if one does; 95% is fatal.
- MAST reprocesses JWST data. A pinned object version can be deleted, in which case
  `download.sh` fails and `discover.sh` must be re-run, which may change the selection. All
  rows are CON-SHA-pinned (see Pins).
- The template key is coarse for parallel-coordinated mosaics and blind to subpixel-pattern
  labels with equal geometry. The band pre-check covers the second case. The whole-plane guard
  in `verify.sh` is authoritative.
- Same-input-count mosaics still share their dominant interior word (e.g. `0xaaaaaa`), so
  distinct-template pairs reach 0.80-0.94 aligned equality. That is inherent to the quantity.
