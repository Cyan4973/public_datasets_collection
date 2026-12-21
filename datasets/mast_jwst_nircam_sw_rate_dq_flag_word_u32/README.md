# JWST NIRCam SW full-frame rate products: per-pixel DQ flag word (uint32)

The recipe collects 48 whole 2048 x 2048 **native uint32 data-quality (DQ) flag-word images**
of JWST NIRCam short-wavelength detectors. Each comes from the `DQ` extension of a MAST
Level-2a `*_rate.fits` product (the output of calwebb_detector1). There is one FULL-frame
`NRC_IMAGE` exposure per program, from 48 different public programs. Only the bytes needed
for the DQ extension are range-read from the anonymous MAST bucket. The full files are
never fetched.

- Source: `https://stpubdata.s3.amazonaws.com/jwst/public/` (MAST public bucket, AWS Open
  Data, anonymous, not requester-pays). Objects are pinned by S3 `versionId`, ETag and size
  in `sources.tsv`.
- License: public domain, NASA mission data at MAST. MAST Data Use Policy
  (<https://archive.stsci.edu/publishing/data-use>): "Most data hosted at MAST are in the
  public domain. Per NASA policy, they are licensed under CC0 and therefore do not have
  restrictions on use." (wording as fetched 2026-12-21; the page was restructured, and
  `check_payload.py evidence` accepts the new "GSC & DSS ... not in the public domain"
  layout as well as the older "Copyrighted Data" one). JWST
  pipeline products from `jwst/public/` are not among the named exceptions (exclusive-access
  data, HLSPs, DSS/GSC). This is the same basis as the accepted
  `mast_jwst_nircam_sw_uncal_ramps_u16` and `mast_jwst_nirspec_g395h_tso_x1dints_flux_f64`.
- Output: one series, `nircam_sw_full_rate_dq_flag_word_u32`. It has 48 samples x
  4,194,304 values = 201,326,592 uint32 = 805,306,368 bytes. The transfer is about
  807 MB (806,971,008 bytes of ranges).

## Material

The DQ word ORs together two kinds of flags:

- the static bad-pixel reference mask: DEAD, HOT, WARM, LOW_QE, RC, TELEGRAPH, NONLINEAR,
  NO_GAIN_VALUE / NO_LIN_CORR / NO_SAT_CHECK, UNRELIABLE_*, and REFERENCE_PIXEL (bit 31) on
  the 4-pixel border;
- the per-exposure dynamic flags from ramp fitting: JUMP_DET (bit 2, cosmic rays and
  snowballs with neighbour expansion), SATURATED and DO_NOT_USE.

Typical words are `0` (good pixel), `4` (jump) and `2151153665 = 0x80380001` (reference
pixel: bits 0, 19, 20, 21, 31). Bits 16-24 and 31 are used, so the upper bytes carry
information. This is a sparse detector-defect and cosmic-ray regime. It differs from the
dense land/cloud classification words of `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32` and
from the 16-bit `ps1_gpc1_ipp_warp_mask_bitfield_u16`.

**Zero is the native good-pixel word, not fill.** Over the full frame (build, 2026-12-21)
it is 36.3-91.7% of pixels (median 86.4%; 33 of 48 samples are >= 80%). It falls with
exposure time as JUMP_DET flags build up (JUMP_DET pixel share 5.9-62.7%).
For most samples a Strict v2 "one value >= 80%" fill warning should therefore be read in
this context. Samples above 92% zeros over the full frame are rejected; these are very short
exposures, which are mostly static mask.

## Selection (discover.sh, run 2026-12-21)

1. The MAST `Mast.Caom.Filtered` query (JWST, `NIRCAM/IMAGE`, PUBLIC, calib_level 3)
   returned 19,991 observations. Those with a short-wave filter cover 558 programs.
   Per program, keep the observation with the deepest SW total exposure, and drop programs
   whose total is under 300 s. That leaves 497 programs.
2. Walk the programs in a fixed `sha256("jwst-nircam-sw-rate-dq:" + program)` order. For
   each, take the first visit directory of the observation and try at most its first 3
   exposures. The SW detector cycles A1..A4, B1..B4 by accepted-sample index.
3. A file is accepted when the header walk passes (EXP_TYPE=NRC_IMAGE, SUBARRAY=FULL,
   CHANNEL=SHORT, a direct-imaging pupil, the DQ card regime), EFFEXPTM >= 300 s, and a
   16-row DQ stripe has <= 91.5% zeros.
4. Result: 48 programs; detectors A1 6, A2 5, A3 5, A4 6, B1 8, B2 6, B3 6, B4 6.
   Filters: F090W 11, F200W 12, F115W 9, F150W 6, F150W2 4, F140M 3, F070W 2, F187N 1.
   EFFEXPTM 558-9448 s. Observation dates 2022-02-05 to 2026-10-09. Pipeline versions:
   CAL_VER 3.0.0 (45), 1.10.1 (2), 1.9.6 (1).

Each program contributes one exposure, and the same detector recurs only across different
programs and epochs. The static mask part therefore repeats only partially, while the
JUMP/SATURATED part is unique to each exposure. Verify rejects identical samples.

## Decode

The FITS header blocks are walked from range pieces: PRIMARY -> SCI -> ERR -> DQ, with
offsets computed from the cards and checked against the pins. The DQ header offset is
33,589,440 or 33,592,320 depending on the file. The DQ card regime is `BITPIX=32`,
`BZERO=2147483648`, `BSCALE=1`, 2048 x 2048, with no BLANK. Each big-endian int32 has 2^31
added (XOR 0x80000000) and is written as little-endian uint32 in FITS order. The decode is
self-tested on 0, 4, 2151153665, 2^31 and 2^32-1.

## Scripts

- `discover.sh` / `scripts/discover.py`: metadata probes only. They write `sources.tsv`
  (scratch goes to `/tmp/autocollect/<id>/discover`).
- `download.sh`: runs the selftest, fetches the evidence page best-effort, and does a
  liveness check. Per file it fetches three validated 206 ranges: `a.bin` (primary + SCI
  header), `b.bin` (ERR header) and `dq.bin` (DQ header + data, in 4 MiB resumable
  sub-ranges). `scripts/check_payload.py` then runs the walk, the header-SHA pins and the
  DQ semantics. Results go to `download_plan.tsv`, which records the DQ SHA-256 (enforced
  against the frozen `sources.tsv` pin).
- `build.sh` / `scripts/build.py`: local only. Writes the samples, `samples.jsonl` and
  `filtered/.../ingest_stats.json`.
- `verify.sh` / `scripts/verify.py`: an independent parser and decoder. It byte-compares
  every sample, recomputes the index statistics and checks the scope and manifest totals.

## Caveats

- Flag words are low-cardinality and highly compressible. They are kept as primary
  following the PS1 mask and S3 LQSF precedent, because they are the pipeline's published
  per-pixel quality product.
- MAST reprocesses JWST data. A pinned object version can be deleted, in which case
  `download.sh` fails and `discover.sh` must be re-run. The selection may then change.
- Zero-fraction figures are full-frame values from build (`ingest_stats.json`). The
  discovery stripe cut (<= 91.5%) and the full-frame cut (<= 92%) differ slightly; the
  maximum realized full-frame zero fraction is 0.9174.
- The DQ-piece SHA-256 values from the 2026-12-21 download are frozen in the
  `dq_sha256` column of `sources.tsv`.
