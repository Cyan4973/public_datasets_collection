# SDO/HMI SHARP disambiguation-confidence mask uint8 development

## Outcome

Accepted `jsoc_hmi_sharp_patch_masks_u8`, with one primary series, `conf_disambig_u8`, from the Stanford JSOC definitive SHARP series `hmi.sharp_720s`.

Each sample is the `conf_disambig` segment of one HMI Active Region Patch (HARP) at one T_REC. This is the per-pixel confidence of the 180-degree azimuth disambiguation of the HMI vector field:
- 90: annealed minimum-energy solution, strong field above the noise mask.
- 60: smoothing applied.
- 50: weak-field method (random, radial or potential).
- 0: not disambiguated, i.e. off-disk pixels of limb-crossing cutouts.

The scout also proposed the `bitmap` segment. It was dropped: 18 of its 565 files carry codes 17, 18 and/or 32, which sharp.htm does not document, and it is spatially correlated with `conf_disambig`.

This is the first solar magnetogram classification or confidence product in the corpus. The only existing solar families are continuous intensity, Doppler or Stokes images (e.g. `nasa_heliocloud_sdo_hmi_dopplergram_i16`).

## Source and rights

- Source: JSOC DRMS series `hmi.sharp_720s`. Records are resolved by one public `jsoc_info op=rs_list` query; segment files are fetched directly from their SUMS directories (`http://jsoc.stanford.edu/SUMxx/.../conf_disambig.fits`, which redirects with a 302 to jsoc1).
- Pinned inventory: `sources.tsv`, sha256 `c7352a0acb11b42ff34c0f2521bca9df682672fa021f2530f10e223807eda300`. It lists 565 (T_REC, HARPNUM) records, with dims, file sizes, QUALITY, NPIX and the SUMS directory seen at discovery.
- Download: 565 RICE_1 FITS files, 20,787,840 bytes. Each file's size is pinned; each is fully decoded and its DATASUM and HDU CHECKSUM are checked at download time.
- License: CC0-1.0. The JSOC CC0 notice (`JSOC_Data_Policy.html`, saved as evidence) waives all copyright "to data stored and distributed from JSOC data series names sdo.X, hmi.X, and aia.X where X is any specific data identifier". `hmi.sharp_720s` is an hmi.X series.
- Citation requested: courtesy of NASA/SDO and the HMI science team; Bobra et al. 2014, Solar Physics 289, 3549.

## Shape and conversion

- Natural record: one `conf_disambig` segment file, i.e. the whole HARP cutout in CCD coordinates at one T_REC. One sample per record. HARPs are never merged and cutouts are never tiled.
- Population: every HARP present at 00:00:00 TAI on 1 Jan/Apr/Jul/Oct, from 2010-07-01 to 2025-10-01. That is 62 epochs queried and 61 populated; at 2018-07-01, at solar minimum, there was no HARP.
- File format: an empty primary HDU, then a compressed-image BINTABLE with these keywords: `ZCMPTYPE='RICE_1'`, `ZBITPIX=8`, `BLOCKSIZE=32`, `BYTEPIX=1`, `ZTILE1=ZNAXIS1`, `ZTILE2=1`, 1PB heap descriptors, `BZERO=-128`, `BSCALE=1`, `BLANK=0`.
- Decode: each row tile is Rice-decoded, then the physical value is computed as stored − 128 and written as uint8, row-major in FITS storage order. Dims are recorded in the index.
- `verify.py` re-decodes every file with its own header walker, checksum routine and byte-wise port of CFITSIO `fits_rdecomp_byte`.
- Missing values:
  - A BLANK pixel causes the whole file to be skipped; none occurred.
  - Code 0 is documented in sharp.htm ("0 : not disambiguated") and is kept.
  - Any other code is fatal.
  - More than 5% skipped files is fatal.

## Accepted output

- Primary samples: 565 (0 skipped)
- Primary values / bytes: 94,770,505
- Minimum sample: 90 values (5x18)
- Median sample: 65,514 values
- Maximum sample: 4,924,395 values (3645x1351, 2024-10-01 HARP 11930)
- Epochs realized: 61. Records per year follow the solar cycle: 4 in 2018 and 2020, 7 in 2019, 58–63 in 2014 and 2023–2025.
- Value shares:

  | Code | Share |
  |---|---|
  | 50 | 76.11% |
  | 60 | 15.14% |
  | 90 | 4.83% |
  | 0 | 3.92% |

- Constant samples: 1 (2014-07-01 HARP 4318, 48x74, all 50)
- Aggregate decoded SHA-256 (samples concatenated in index order): `9b7ba8ca520a4e7ad1cd50a0a3fb3fd4e2b032915cdc979bc5790a0760d3bff2`

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself: it passes in 12.8 s with 565 samples, 61 epochs and 0 skipped.
- **Build and download use local and public sources only:** build/verify scripts contain no network code. The current `download.sh` resolved all 565 paths through jsoc_info and re-validated every cached file by size, full decode and checksums.
- **Independent decode:** a separate generic bit-reader Rice decoder I wrote reproduces 5 samples byte for byte: 326x228, 43x206 (limb), 270x191, 1996x892 and 58x40.
- **Header:** I read one header myself and confirmed BZERO −128, BLANK 0 and one tile per row.
- **Spatial structure:** ASCII renders show strong-field cores (90) ringed by smoothing halos (60) on a weak-field background (50), and a clean curved limb with 0 off-disk. There is no row shear.
- **Scope:** a fresh jsoc_info response lists exactly the pinned 565 records over 61 epochs, with no hidden drops.
- **Duplicates:** all 565 HARPNUMs are distinct, and there are no duplicate sample hashes.
- **Homogeneity:**
  - Code shares are stable in every year from 2010 to 2025 (code 50 between 0.71 and 0.87), so I see no pipeline-regime change.
  - The 26 records with nonzero QUALITY flags (3.9% of bytes) have the same code system and similar shares.
  - 120 records with NPIX=MISSING were kept. This differs from the scout card, but NPIX is a keyword (pixel count) and does not mark the segment as invalid; those masks decode to valid codes.
- **Rights:** I read the fetched `JSOC_Data_Policy.html`; its CC0 notice names hmi.X series. There are no credentials and no personal data.
- **Novelty:** `novelty.py` (URLs, terms, type/instrument/archive, vocabulary) finds no SHARP, HARP or solar-mask family locally, in the registry, in the ledger or downstream. The only hits are the same host, for unrelated quantities.
- **Strict v2 (driver):** verdict STRONG.
  - Nearest family: `esa_worldcover_landcover_tiles_u8` with fdist 0.2612, d_bf 0.024, c_top3 0.1508.
  - Production gap: −47.53% here vs +28.88% for that family, so the two are not gap-compatible.
- **Fill warning:** the measured mode share is 0.825. It is justified: code 50 is the documented weak-field disambiguation confidence over quiet-Sun pixels inside HARP bounding boxes. It is real content, not padding or a missing value.
- **Cosmetic note:** the `build.sh` header comment and the `build.py` docstring still mention the dropped `bitmap` segment. This does not affect the output.
