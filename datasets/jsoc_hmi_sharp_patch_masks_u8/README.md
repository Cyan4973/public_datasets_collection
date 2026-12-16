# SDO/HMI SHARP active-region disambiguation-confidence masks (hmi.sharp_720s), uint8

One per-pixel classification mask shipped with every SDO/HMI Space-weather HMI
Active Region Patch (SHARP) record, in the definitive CCD-coordinate series
`hmi.sharp_720s` of the Stanford JSOC:

| series | segment | codes (physical) | meaning |
|---|---|---|---|
| `conf_disambig_u8` | `conf_disambig` | 50 / 60 / 90 / 0 | confidence of the 180-degree azimuth disambiguation: 50 weak-field method (random/radial/potential), 60 smoothing applied, 90 annealed (strong field), 0 not disambiguated |

Code definitions: <http://jsoc.stanford.edu/doc/data/hmi/sharp/sharp.htm>
(CONF_DISAMBIG section). Code 0 shows up as off-disk pixels of
limb-crossing cutouts. It is kept verbatim.

### Why the `bitmap` segment was dropped

The recipe was written for two series, `conf_disambig` and `bitmap`
(HARP membership x field strength, documented as 1/2/33/34). The full download
showed that 18 of the 565 `bitmap` files (2011-2025) contain codes 17, 18
and/or 32. sharp.htm does not document these codes (they look like extra
membership bits, e.g. pixels shared with another HARP), so `download.sh`
rejected those files. Keeping `bitmap` would have meant either an undocumented
code set or excluding records because of their content. `bitmap` is also
spatially correlated with `conf_disambig`, since both follow the weak/strong
field threshold. Following the screener's instruction, only
`conf_disambig_u8` is kept. `sources.tsv` still pins the `bitmap` file sizes,
for provenance only. `download.sh` does not fetch them.

## Scope

- Epochs: 62 quarterly snapshots, `T_REC` = 00:00:00 TAI on 1 Jan/Apr/Jul/Oct,
  2010-07-01 .. 2025-10-01 (HMI vector pipeline start to the latest complete
  quarter). 61 epochs have HARPs. At 2018-07-01 (solar minimum) there was
  none. Records per year follow the solar cycle: 4 in 2018 and 2020, 7 in
  2019, 58-63 in 2014 and 2023-2025.
- Records: every HARP present in `hmi.sharp_720s` at each epoch. That is
  565 (T_REC, HARPNUM) records, pinned in `sources.tsv` with dims, file sizes,
  QUALITY, NPIX and the SUMS directory seen at discovery. All 565 are realized
  (0 skipped).
- Natural record: one `conf_disambig` segment file, the whole HARP cutout at
  one T_REC (median 65,514 px, range 90 .. 4,924,395 px). One sample per
  record. HARPs are never merged and cutouts are never tiled.
- Volume: 94,770,505 pixels, i.e. 94,770,505 bytes of uint8 output.
  Download: 20,787,840 bytes of RICE-compressed FITS (565 files). That is close
  to the screener's ~100 MB threshold for moving to monthly epochs, so the
  recipe stays quarterly.
- Realized value shares: 50 = 76.1 %, 60 = 15.1 %, 90 = 4.8 %, 0 = 3.9 %.
  The dominant weak-field code 50 is a large fill share, but it is natural for
  this mask. One sample (2014-07-01 HARP 4318, 48 x 74) is entirely code 50.
  It is kept as a natural record, and the series as a whole is non-constant.
  The shares are printed by build.sh/verify.sh and stored in
  `index/<id>/build_report.json`.

Not included: `hmi.sharp_cea_720s` (CEA-remapped geometry), the full-disk
`hmi.B_720s` masks, the near-real-time `hmi.sharp_720s_nrt`, and all other SHARP
segments.

## Pipeline

- `discover.sh` (author time only): one `jsoc_info op=rs_list` query for the
  62 epochs, then a paced `curl -I -L` per segment file (`bitmap` and
  `conf_disambig`) for its size. Writes
  `sources.tsv`. It sends no export requests.
- `download.sh`:
  1. Checks `sources.tsv` against its pinned sha256, record count, epoch count
     and aggregate size.
  2. Fetches the JSOC CC0 notice and sharp.htm as evidence (warn-only).
  3. Runs one `jsoc_info` query to resolve the *current* SUMS directory of each
     record, because SUMS directories move when units are re-staged. If the
     query fails, it falls back to the directory pinned at discovery.
  4. Fetches each `conf_disambig` file with a paced (0.2 s) plain GET from
     `http://jsoc.stanford.edu/SUMxx/...`, which answers 302 to `jsoc1`.
     Each file must match its pinned size and pass `scripts/check_payload.py`:
     full decode, header regime, DATASUM, HDU CHECKSUM, dims, code set.
  Non-200, wrong-size, non-FITS or undecodable responses (e.g. offline SUMS
  units) are skipped and logged in `downloads/<id>/fetch_status.tsv`. The run
  fails if more than 5 % of the files are missing.
- `build.sh`: runs `scripts/selftest.py`, then `scripts/build.py`, which
  decodes each file with `scripts/sharp_fits.py`.
- `verify.sh`: `scripts/verify.py` re-derives everything with its own header
  walker, checksum routine and a byte-wise port of CFITSIO
  `fits_rdecomp_byte`. It does not import `sharp_fits.py`.

### Decode

Each file has an empty primary HDU, then a `BINTABLE` with `ZIMAGE=T`,
`ZBITPIX=8`, `ZCMPTYPE='RICE_1'`, `BLOCKSIZE=32`, `BYTEPIX=1`,
`ZTILE1=ZNAXIS1` and `ZTILE2=1` (one tile per image row, `NAXIS2=ZNAXIS2`),
`1PB(n)` heap descriptors, `BZERO=-128`, `BSCALE=1` and `BLANK=0`.

Rice decoding: the first stored byte is verbatim. Each block of 32 pixels (the
last block of a row may be shorter) then carries a 3-bit `fs+1` code:
- `fs=-1`: constant block;
- `fs=6`: verbatim 8-bit zigzag differences;
- otherwise: Rice codes.
Differences accumulate modulo 256 onto the previous stored byte.

The physical code is `stored + BZERO = stored - 128`, written as uint8 in FITS
storage order: axis 1 (x, CCD columns) fastest, first FITS row first. The
index records `width`, `height` and `shape=[height,width]` for every sample.
Note: `jsoc_info` reports `bzeros=0`; the FITS header (BZERO=-128) is
authoritative and is what the decoders apply.

The self-test encodes synthetic rows with a port of CFITSIO `fits_rcomp_byte`
and checks both decoders. It covers every block code -1..6, mod-256
wraparound, final blocks shorter than 32 (nx = 1, 31, 33, 1001), truncated or
over-long tiles, and synthetic FITS files with valid and corrupted
DATASUM/CHECKSUM, ZBITPIX, BZERO and tile-grid violations.

### Missing values

- `BLANK` (stored 0, physical -128) marks missing pixels. Any BLANK pixel makes
  build and verify skip that whole segment file and log it. None was seen in
  the probes.
- Code 0 is a native code and is kept verbatim (see above).
- Any other code outside `{0,50,60,90}` is fatal.
- Files that download.sh could not fetch are skipped and logged.
- verify.sh requires all 61 pinned epochs to be realized, exactly the
  documented code set, and at most 5 % skipped files (realized: 0 skipped).

## License

CC0-1.0. The JSOC data policy (<http://jsoc.stanford.edu/JSOC_Data_Policy.html>)
carries a CC0 notice: the Stanford JSOC SDP team "have waived all copyright and
related neighboring rights to data stored and distributed from JSOC data series
names sdo.X, hmi.X, and aia.X". Requested credit: courtesy of NASA/SDO and the
HMI science team. SHARP reference: Bobra et al. 2014, Solar Physics 289, 3549.

## Caveats

- Low cardinality (4 codes) and long constant runs make the series very
  compressible. Its regime may be close to other 8-bit label rasters, e.g.
  `modis_active_fire_mask_u8`, `mpc_usda_cdl_confidence_u8`,
  `esa_worldcover_landcover_tiles_u8` and `bbbc038_nuclei_masks_u8`.
- Cutout size spans roughly 4 orders of magnitude (tiny short-lived HARPs to
  large complexes).
