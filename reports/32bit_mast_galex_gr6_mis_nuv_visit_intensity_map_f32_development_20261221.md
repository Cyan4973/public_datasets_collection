# GALEX GR6 MIS NUV single-visit intensity map float32 development

## Outcome

`mast_galex_gr6_mis_nuv_visit_intensity_map_f32` is accepted: 16 complete GALEX near-UV single-visit intensity maps, one per Medium Imaging Survey (MIS) tile, from the GR6 pipeline tree on the anonymous MAST `stpubdata` S3 bucket.

GALEX is a new source for the corpus, with no local, registry or downstream hits. The only other 32-bit calibrated sky image family is `irsa_spherex_qr3_l2_spectral_image_f32`, which holds dense HgCdTe MJy/sr floats. This recipe holds microchannel-plate photon-counting count rates, a different regime: each pixel is an integer photon count divided by a per-pixel effective exposure. The result is a sparse rational lattice with a structured circular zero mask. Strict v2 measured the family as STRONG; the nearest family is at fdist 0.791.

## Source and rights

- Source: `https://stpubdata.s3.amazonaws.com/galex/GR6/pipe/01-vsn/<dir>/d/00-visits/0001-img/07-try/<tile>_0001-nd-int.fits.gz`
- Access: anonymous HTTPS, not requester-pays. Each object is pinned by key, size and multipart ETag (sent as `If-Match`) and by the SHA-256 of its decompressed header. The SHA-256 of each whole `.gz` is recorded at download time.
- Download: 16 objects, 255,582,680 bytes (14.4-17.8 MB each)
- Pipeline: GALEX GR6, GRELEASE `ops-v7_0_1` / `ops-v7_0_2`. The GR7 tree is never touched.
- License: CC0 1.0. The MAST Data Use Policy states: "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use." Its exceptions are exclusive-access embargoes, HLSPs (CC BY 4.0) and DSS/GSC. GALEX pipeline products observed in 2003-2010 fall under none of them. The GALEX/MAST acknowledgement is carried as the citation.

## Shape and conversion

Each natural record is one MIS tile's first-visit NUV intensity image: the primary HDU of `-nd-int.fits.gz`, 3840 x 3840, BITPIX -32, at 1.5 arcsec per pixel on a gnomonic projection.

The build gunzips the object, walks the 2,880-byte header blocks to `END` (20,160 bytes in every file), and checks the regime:

- BITPIX -32, NAXIS 3840 x 3840
- BSCALE 1, BZERO 0, no BLANK
- BAND 1 (NUV), DIRECT 1, GRISM 0
- MPSTYPE MIS, VISIT 1
- 1300 s <= EXPTIME <= 1800 s

It then byte-swaps the 58,982,400-byte big-endian data unit to little-endian without changing any bit pattern. Nothing is cropped, tiled, masked or rescaled.

Selection spreads 16 slots evenly through the 3,479 sorted MIS tile directories. A pick must be at least 1.5 deg from all earlier picks, which is more than the 1.2 deg field of view, so no sky is shared between samples.

Excluded: FUV, count, rrhr, background, AIS, DIS and coadd products, and short MIS visits.

## Accepted output

- Primary samples: 16, one per distinct tile, from 13 MIS programmes
- Primary values: 235,929,600 (14,745,600 per sample, so the median is 14,745,600)
- Primary bytes: 943,718,400 (58,982,400 per sample; under the 1 GB cap)
- Observations:
  - EXPTIME 1308.05-1705.0 s
  - Galactic latitude -64.1 to +60.2 deg, including two low-latitude tiles at +9.9 and -14.8
  - Observed 2003-2010
- Zero fraction per sample: 0.5514-0.5894 (aggregate 0.5652). These are native pipeline zeros, almost all outside the circular field.
- Distinct float32 bit patterns per sample: 51,819-127,957
- Maximum per sample: 6.597-26.360 counts/s
- Mean of nonzero pixels: 0.00282-0.00856 counts/s
- No NaN, Inf or negative values.
- All 16 sample SHA-256 values are distinct.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** `verify.sh`, re-run by the judge, passed in 21.5 s. It independently decodes all 16 samples (zlib, its own regex card walker, slice-interleave byte swap) and byte-compares them to the output. It also re-checks the index statistics, tile distinctness, that both hemispheres are present, and the manifest totals.
- **build.sh:** confirmed to read only `sources.tsv`, `download_plan.tsv` and the local `.gz` files.
- **Bytes**, checked with standard-library Python on five samples:
  - Nonzero values sit mainly at float32 exponents 116-119, about 0.0005-0.004 counts/s.
  - Only 0.4-0.7% of nonzero values have the low 8 mantissa bits zero, so the width is honest.
  - Lattice test: 19,995 of 20,000 and 19,916 of 20,000 random in-field nonzero pixels equal k/rrhr with integer k (mostly 1-15) and rrhr on a 0.25 s grid. The chance rate for random floats of the same magnitude is 19-21%.
  - The zero mask is a clean circle of radius about 1,455 px: no nonzero pixel beyond r = 1500 px, and 2-8% zeros inside r < 1300 px.
  - The largest values are bright sources inside the field, not edge-of-field divisor artifacts.
- **Rights:** I read the downloaded MAST data-use page myself and confirmed the CC0 sentence and its exceptions. The recipe contains no credentials.
- **Novelty:**
  - `novelty.py --terms galex ...` matches only this candidate.
  - The URL check had to go through a wrapper, because `novelty.py` crashes with "Invalid IPv6 URL" on a malformed URL in some other recipe. That is a tool bug, not a problem with this candidate. Through the wrapper, the GR6 path matches nothing else, and the shared host belongs only to unrelated JWST, TESS, Kepler, HST, FUSE and IUE recipes.
  - Breadth-key search: `--type calibrated_sky_image` finds only SPHEREx; the instrument line and archive collection have no matches.
- **Strict v2:** STRONG. Nearest is `cern_opendata_atlas_fastcalo_photon_voxel_energy_f32` (fdist 0.791, d_bf 4.4%, c_top3 23.8%). No redundant series, sibling clones, fill warnings or interleave warnings.
- **Volume:** 16 samples, slightly under the soft ~20. The 1 GB cap is the binding limit, because samples are complete 59 MB images and tiling is forbidden. It does not mean the source is thin.
