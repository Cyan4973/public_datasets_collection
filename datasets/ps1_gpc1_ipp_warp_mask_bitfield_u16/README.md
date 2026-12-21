# Pan-STARRS1 GPC1 IPP r-band warp mask bitfields (uint16)

This recipe collects the native 16-bit per-pixel data-quality mask words that
the Pan-STARRS1 Image Processing Pipeline (IPP) attaches to single-epoch
"warp" images. A warp is one GPC1 exposure resampled onto one `rings.v3`
skycell (about 6250 x 6250 pixels at 0.25 arcsec). Each sample is one whole
warp-mask FITS file served by MAST at `ps1images.stsci.edu`, decoded to a
row-major little-endian uint16 image.

## Material

The mask word OR-combines the IPP bit flags declared in every file header
(`MSKNAMnn` / `MSKVALnn`, `MSKNUM = 18`):

| bit value | name | | bit value | name |
|---:|---|---|---:|---|
| 1 | DETECTOR | | 512 | SPIKE |
| 2 | FLAT | | 1024 | GHOST |
| 4 | DARK | | 2048 | STREAK |
| 8 | BLANK | | 4096 | STARCORE |
| 16 | CTE | | 8192 | CONV.BAD |
| 32 | SAT | | 16384 | CONV.POOR |
| 64 | LOW | | 32768 | MARK.VALUE |
| 128 | SUSPECT = BURNTOOL | | (8575) | MASK.VALUE (composite) |

0 is a good pixel. 8192 alone mostly marks sky outside the exposure footprint
or in chip and cell gaps after warping. Values combine flags, for example
8200 = CONV.BAD|BLANK and 8226 = CONV.BAD|SAT|FLAT. The same table appears in
every selected file (the card order varies between files, so it is compared
as a name-to-value map).

Homogeneity: one series only. It holds r-band (`FPA.FILTER = r.00000`) warp
masks from one camera (GPC1) and one processing (PS1 DR2 `rings.v3` warps,
IPP `ipp-pv3-20140717`). Stack masks, other filters, image or variance planes,
and DR1 products are excluded. There is one warp per skycell, with 12 distinct
skycells and 12 distinct exposures between MJD 55201 and 56616 (2010-2013).
Eleven are 40 s 3pi exposures. One (`anticenter_090p25`) is a 31 s exposure
whose header comment marks it as from the early "SVS" period, but it went
through the same rings.v3 warp processing and uses the same mask table.

## Selection and scope

`scripts/discover.py` (run once at authoring time, not part of build)
queried `https://ps1images.stsci.edu/cgi-bin/ps1filenames.py?ra=..&dec=..&filters=r&type=warp.mask`
at 16 fixed sky positions. The positions span declination -25 to +70 deg and
range from the Galactic plane (l = 28, 131, anticenter, Cygnus, Monoceros) to
both Galactic poles. At each position up to 6 warps, spread over the MJD
list, were screened. Each was decoded from ~196 evenly spaced rows fetched by
one multi-range GET (on a test file the estimate matched the full decode to
1e-4). The warp kept was the one with the highest good-pixel fraction while
both the 0 and the 8192 fractions stayed below 0.70. Fully covered warps
often have a 0 fraction of 0.76-0.81, so this rule deliberately favours warps
with partial chip coverage. That keeps every sample under the corpus's 80%
single-value fill warning. Of the 16 picks, 12 fit under the 1 GB cap. Dropped
for size: `cosmos_150p02`, `draco_240p60`, `dra_270p66`, `vir_200p10`.

`sources.tsv` pins each URL, Content-Length, file sha256, ZNAXIS1/2,
MJD-OBS, EXPTIME, exact 0 and 8192 fractions, and the sha256 of the decoded
output.

The upstream population is millions of warps (every 3pi exposure x every
overlapped skycell x 5 filters). Only the 1 GB primary cap limits this recipe.
Each natural record is about 78-81 MB decoded, so 12 whole records are taken.
Records are not tiled.

Realized output: 12 samples, 472,722,558 uint16 values, 945,445,116 bytes.
Download is 43,179,840 bytes (12 files, 2.1-5.8 MB each). Per-file fractions
are 0 = 0.30-0.70 and 8192 = 0.09-0.58. Each file has 74-276 distinct codes.
The high byte is in real use (CONV.BAD set on 22-70% of pixels, CONV.POOR on
0.3-1%, STARCORE and GHOST present).

## Decode

The FITS file has an empty primary HDU, then a tile-compressed image BINTABLE:
`ZCMPTYPE = 'GZIP_1'`, `ZBITPIX = 16`, `ZTILE1 = ZNAXIS1`, `ZTILE2 = 1` (one
tile per row), and one `COMPRESSED_DATA` column with `1PB` heap descriptors.
`scripts/ps1mask.py` parses both headers through to `END` and reads image
sizes from each file. It requires the column layout above with no
`ZQUANTIZ`/`ZSCALE`/`ZZERO`/`ZBLANK` and no fallback columns. It gunzips each
tile (wbits=31), checks that the stream ends exactly at the descriptor
length and decodes to exactly ZNAXIS1 values, then applies `BZERO = 32768`
(the standard FITS unsigned-16 convention; equivalently stored word XOR
0x8000). `build.sh` uses a byte-slicing path. `verify.sh` re-decodes with an
independent signed-arithmetic path and byte-compares every sample. The
parser self-test (`python3 scripts/recipe.py selftest`) builds synthetic
GZIP_1 tile tables and checks that both decoders are byte-exact. It also
checks that zlib (non-gzip) tiles, `ZQUANTIZ` and truncated files are
rejected.

## Run

```bash
bash staging/ps1_gpc1_ipp_warp_mask_bitfield_u16/download.sh
bash staging/ps1_gpc1_ipp_warp_mask_bitfield_u16/build.sh
bash staging/ps1_gpc1_ipp_warp_mask_bitfield_u16/verify.sh
```

`download.sh` uses resumable curl (`-C -`, stall-based speed limits) into
`.part` files. It then validates size, sha256, the `SIMPLE` card, and the full
BINTABLE/tile-table/mask-table structure. Logs go under
`${DATA_DIR:-.data}/logs/ps1_gpc1_ipp_warp_mask_bitfield_u16/`.

## Rights

MAST Data Use Policy (<https://archive.stsci.edu/publishing/data-use>):

> Most data hosted at MAST are in the public domain. Per NASA policy, they are
> licensed under CC0 and therefore do not have restrictions on use.

The exceptions the page lists are exclusive-access data, High Level Science
Products (CC BY 4.0), and the GSC/DSS products (CC BY-NC-SA and plate
copyrights). Pan-STARRS1 survey images are not among them. Pan-STARRS appears
on the page only through two HLSP names in the navigation (PS1-STRM,
WISE-PS1-STRM), which are not used here. **No PS1-specific license sentence
exists.** The CC0 status rests on the general MAST statement and on PS1's
absence from the exceptions list. PS1 is a University of Hawaii / IfA-led
consortium survey that MAST hosts, not a NASA-led mission.

MAST Mission Acknowledgements
(<https://archive.stsci.edu/publishing/mission-acknowledgements>) requests
this acknowledgement:

> The Pan-STARRS1 Surveys (PS1) and the PS1 public science archive have been
> made possible through contributions by the Institute for Astronomy, the
> University of Hawaii, the Pan-STARRS Project Office, the Max-Planck Society
> and its participating institutes, the Max Planck Institute for Astronomy,
> Heidelberg and the Max Planck Institute for Extraterrestrial Physics,
> Garching, The Johns Hopkins University, Durham University, the University of
> Edinburgh, the Queen's University Belfast, the Harvard-Smithsonian Center
> for Astrophysics, the Las Cumbres Observatory Global Telescope Network
> Incorporated, the National Central University of Taiwan, the Space Telescope
> Science Institute, the National Aeronautics and Space Administration under
> Grant No. NNX08AR22G issued through the Planetary Science Division of the
> NASA Science Mission Directorate, the National Science Foundation Grant No.
> AST-1238877, the University of Maryland, Eotvos Lorand University (ELTE), the
> Los Alamos National Laboratory, and the Gordon and Betty Moore Foundation.

Requested citations:

- Chambers, K. C., et al. 2016, The Pan-STARRS1 Surveys, arXiv:1612.05560
- Magnier, E. A., et al. 2016, The Pan-STARRS Data Processing System, arXiv:1612.05240
- Waters, C. Z., et al. 2016, Pan-STARRS Pixel Processing: Detrending, Warping, Stacking, arXiv:1612.05245
- Flewelling, H. A., et al. 2016, The Pan-STARRS1 Database and Data Products, arXiv:1612.05243

## Novelty and breadth

The term checks in `novelty.py` (pan-starrs, ps1images, panstarrs, skycell,
warp mask, gpc1) find no recipe, registry, or downstream match. The nearest
existing measurement types are Earth-observation QA bitfields
(`mpc_modis_mod09a1_sur_refl_state_500m_u16`, the Sentinel-3 OLCI flag word)
and segmentation label maps. Neither is an astronomical detector/pipeline
pixel mask. An early Strict v2 gate (`zlsim.py gate`) on 3 decoded files
returned **STRONG**: nearest family `dwd_radolan_rw_precip_words_u16` at
fdist 0.494, no clone; best depth-3 ratio about 110x; production gap +5.5%.

The material is extremely compressible (long runs of 0 and 8192). That is a
property of the material, not a defect, and it is why the per-file fill limit
matters.
