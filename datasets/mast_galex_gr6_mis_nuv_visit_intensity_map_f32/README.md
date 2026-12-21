# GALEX GR6 MIS NUV single-visit intensity maps (float32)

Sixteen complete GALEX near-UV intensity maps, one per Medium Imaging Survey (MIS)
tile. Each sample is the full 3840 x 3840 float32 primary image of
`<tile>_0001-nd-int.fits.gz`, the first-visit NUV intensity product of the GR6 pipeline,
taken from the anonymous MAST `stpubdata` S3 bucket.

## Material

GALEX's NUV detector is a microchannel-plate photon counter. The pipeline bins the
photon events of one visit (about 1,300-1,700 s) onto a 1.5 arcsec/pixel tangent-plane
grid. The `-nd-int` map holds `cnt / rrhr` per pixel: the integer photon count divided
by the high-resolution relative response, an effective-exposure surface in seconds
quantized to 0.25 s. Authoring probe on `MISDR1_24278_0266_0001` (one visit; the matching
`-nd-cnt` and `-nd-rrhr` files were fetched only for this check and are not part of the
recipe):

- `int * rrhr` equals the `-nd-cnt` integer within 1e-3 on 200,000 random pixels, with
  no exceptions. Counts are 0-14 for nearly all pixels, and rrhr inside the field is
  roughly 900-1,480 s.
- Whole image: 56.0% exact zeros, 49,149 distinct float32 bit patterns, min 0, max 9.57,
  no NaN or negative values. Nearly all the zeros lie outside the 1.2 deg circular field,
  where rrhr <= 0. Inside the field only about 1.7% of pixels are zero.

So the field is a sparse rational lattice (small integers over a smooth exposure
surface), not dense CCD-like noise.

## Scope and selection

- GR6 tree only (`galex/GR6/pipe/01-vsn/`). Keys are pinned with size and ETag. The
  `galex/GR7/` tree is never touched.
- MIS-family tiles only (3,479 of 5,777 `01-vsn` directories), first visit (`0001-img`)
  only, NUV only (`-nd-`). No coadds, FUV, AIS (that is `02-vsn`), DIS, GI or NGA.
- Exposure window 1300 s <= EXPTIME <= 1800 s. Discovery saw many short MIS visits
  (88-1296 s, mostly MISWZN09 and some early MISDR1) and skipped them.
- `discover.sh` spreads 16 picks evenly through the sorted MIS tile list and requires
  every pick to be at least 1.5 deg from the earlier ones. Realized: 13 MIS programmes,
  galactic latitude -64.1 to +60.2 deg (including +9.9 and -14.8), observed 2003-2010,
  GRELEASE ops-v7_0_1 / ops-v7_0_2. See `sources.tsv`.
- Volume: 16 x 58,982,400 = 943,718,400 bytes of primary output. The 1 GB cap is what
  holds the sample count below the soft ~20 guidance, even though the source has
  thousands of visits. Images are not cropped or tiled; a sample is one natural visit
  image. Download is 255,582,680 bytes (16 gzip objects).

## Conversion

`build.sh` runs `scripts/selftest.py` (synthetic FITS: both header walkers, both
decoders, the gzip-prefix header path, regime rejections, bit statistics), then
`scripts/build.py`. For each pinned `.gz`, `build.py`:

1. checks the SHA-256 against `download_plan.tsv`;
2. gunzips the file and walks the 2,880-byte header blocks to `END` (20,160 bytes);
3. re-checks the header regime and the header SHA-256 pinned at discovery;
4. byte-swaps the 58,982,400-byte BITPIX -32 data unit to little-endian, bit-exact;
5. writes the sample to
   `samples/<id>/galex_gr6_mis_nuv_visit_intensity_f32/<tile>_0001-nd-int.f32`.

Statistics in `index/<id>/samples.jsonl` are computed from the stored float32 bit
patterns: zero count, distinct patterns, non-finite and negative counts, min, max and mean.

`verify.sh` re-derives everything with separate code: zlib decompression, a regex card
parser and slice-interleave byte swapping. It byte-compares every sample, recomputes the
statistics, and checks the index fields, tile distinctness, that both galactic
hemispheres are present, and the manifest totals.

## Missing values

Zeros are native data and are kept. NaN, Inf and negative values would be kept
bit-exact and counted. An image fails the recipe instead of being skipped if it has any
of: more than 1% non-finite values, more than 1% negative values, more than 80% zeros,
fewer than 10,000 distinct bit patterns, a constant value, a duplicate of another image,
or a failed size, ETag, SHA-256 or header-regime check.

## Rights

The MAST Data Use Policy (<https://archive.stsci.edu/publishing/data-use>) says: "Most
data hosted at MAST are in the public domain. Per NASA policy, they are licensed under
CC0 and therefore do not have restrictions on use." Its exceptions are HLSPs and DSS/GSC;
neither covers GALEX pipeline products. Please acknowledge GALEX and MAST (see the
manifest citation). `download.sh` re-fetches the page and fails if the CC0 sentence is
gone.

## Novelty and risks

- `novelty.py --terms galex` finds nothing in local recipes, staging, the registry, the
  ledger or downstream. The nearest families are `irsa_spherex_qr3_l2_spectral_image_f32`
  (dense calibrated CCD-like floats) and `empiar_10428_k2_gain_normalized_counting_frames_f32`
  (integer counts times a gain map, about 50% zeros). The second is also an "integer
  over per-pixel factor" field with a similar zero share, so Strict v2 decides on the
  bytes.
- The zeros outside the circular field form a constant region, about 55% of each square
  image. That is below the 80% fill warning, and it is the native product geometry.

## Files

- `discover.sh` resolves `sources.tsv` (S3 listings plus 64 KiB gzip-prefix header
  reads), with helpers in `scripts/discover.py`.
- `download.sh` downloads with If-Match, `curl -C -` and stall bounds, and validates with
  `scripts/check_payload.py`.
- `build.sh` and `verify.sh` call `scripts/build.py`, `scripts/verify.py` and
  `scripts/selftest.py`. Shared helpers live in `scripts/galex_fits.py`; `verify.py`
  does not import them.
