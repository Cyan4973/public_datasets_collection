# SDO/HMI full-disk VFISV inversion confidence index (hmi.B_720s confid_map) uint8 development

## Outcome

`jsoc_hmi_b720s_fulldisk_disambig_confid_codes_u8` is accepted after one repair cycle. It holds one series, `confid_map_u8`: the native per-pixel confidence index of the HMI full-disk Milne-Eddington (VFISV) inversion, taken from the definitive JSOC series `hmi.B_720s`.

The first build also emitted the `disambig` segment. That segment packs three boolean 180-degree azimuth-flip flags into one word with no magnitude or ordinal meaning, and its middle bit is pseudo-random by design (P(bit1 | bit0≠bit2) ≈ 0.50). The first judge review therefore asked for it to be dropped, and the repair removed it.

The dataset_id still contains "disambig" because the pipeline keys on it. The manifest and README explain this.

Related recipes:
- `nasa_heliocloud_sdo_hmi_vector_br_i32`: the same parent records, but a different file (the HelioCloud regridded Br) and a different quantity.
- `jsoc_hmi_sharp_patch_masks_u8`: a different series (hmi.sharp_720s cutouts) and segment (conf_disambig 0/50/60/90).

## Source and rights

- Source: Stanford JSOC DRMS series `hmi.B_720s`, segment `confid_map`. The SUMS directories are resolved at download time through one public `jsoc_info op=rs_list` query. Files are fetched anonymously from `http://jsoc.stanford.edu/SUMxx/.../confid_map.fits` with no export requests.
- Records: 21 records at 00:00:00 TAI on 1 Jan / 1 Jul, 2016-07-01..2026-07-01. 2017-01 uses 2017-01-02, because the 1 Jan record has QUALITY 0x00010000.
  - All records have QUALITY 0x00000000.
  - All share one processing regime: INVCODEV `vfisvcombine FD10 2013 Apr. 30`, CODEVER5 `disambig_v3.c,v 1.18`, AMBCODEV `disambig_v3 2013 Dec 06`, AMBGMTRY 2, AMBNEROD 1.
  - These keywords are pinned in `sources.tsv` (sha256 `f92a2b47…`) and re-checked against jsoc_info on every download.
- Download: 62,161,920 bytes of RICE_1 tile-compressed FITS, 2.85-3.08 MB per file, with sizes pinned per file.
- License: CC0-1.0. The JSOC CC0 Notice (`JSOC_Data_Policy.html`) waives all rights to data from series named `sdo.X, hmi.X, and aia.X`. Requested credit: "Courtesy of NASA/SDO and the AIA and HMI science teams". Citation: Hoeksema et al. 2014, Sol. Phys. 289, 3483.

## Shape and conversion

- Natural record: one `confid_map.fits` segment file of one 720 s record. That is a whole 4096x4096 CCD image, emitted in FITS storage order with no tiling, cropping or remapping.
- Decode:
  - FITS checks: empty primary HDU, a compressed-image BINTABLE (ZBITPIX 8, BLOCKSIZE 32, BYTEPIX 1, one tile per row), DATASUM and HDU CHECKSUM.
  - Rice: a pure-stdlib RICE_1 decoder recovers the stored bytes.
  - Physical value = stored + BZERO (-128), giving codes 0..6.
- Codes (Hoeksema 2014 Appendix A, JSOC sharp.htm):
  - 0: no issue
  - 1: Q/U weak
  - 2: V weak
  - 3: both weak
  - 4: VFISV not converged
  - 5: aberrant against the LoS magnetogram
  - 6: NaN input Stokes, which is every off-disk pixel
- Missing values: a file with any BLANK pixel would be skipped and verification would then fail (none occur). A code outside 0..6, or a corner that is not 6, is fatal.

## Accepted output

- Series: `confid_map_u8` (uint8, little-endian, `native_numeric`, primary)
- Samples: 21 × 16,777,216 values
- Primary values / bytes: 352,321,536 / 352,321,536
- Pooled code counts:

  | Code | Count |
  |---|---|
  | 0 | 48,765,537 |
  | 1 | 128,560,416 |
  | 2 | 59,203,763 |
  | 3 | 2,433,149 |
  | 4 | 1,134 (14-107 per image) |
  | 5 | 0 |
  | 6 | 113,357,537 |

- Off-disk share: 29.8% (January, near perihelion) to 34.4% (July). The largest dominant-code share in any sample is 39.5%.
- Strict v2: OK.
  - best_bf 4.8718, top op `zl.delta_int`, production gap -7.26%
  - nearest neighbour local `gas_sensor_array_drift_uci:gas_label` at fdist 0.3253
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `bash verify.sh` (run by the judge): exit 0 in 66 s with `verify ok samples=21 primary_bytes=352321536 median_values=16777216`. It uses an independent header walker, checksum and byte-wise Rice decoder, and re-decodes byte for byte.
- Independent decode: my own integer bit-reader Rice decoder in /tmp reproduces `20160701.u8` and `20240701.u8` exactly. Both have 0 stored-0 BLANK pixels, and their headers confirm RICE_1, ZBITPIX 8, BZERO -128, BLANK 0, ZTILE 4096x1.
- Geometry: I estimated the disk from the code-6 mask.
  - 20190101: radius 1936 px. 20240701: radius 1872 px.
  - There are 0 code-6 pixels at r<0.99 R and 0 other codes at r>1.01 R, so code 6 is exactly the off-disk region.
  - The radial code profiles change with solar activity: code 0 rises to 0.29 of on-disk pixels in 2024 against 0.13-0.20 in 2019, and code 2/3 rise towards the limb.
- Structure and duplication:
  - Horizontal neighbour agreement on the disk is 0.50-0.53 against 0.38-0.43 under independence.
  - Cross-epoch same-pixel agreement equals independence (e.g. 0.426 vs 0.424).
  - So there are no near-duplicate samples. The shared structure is only the circular off-disk mask.
- Reproducibility:
  - build.sh and its scripts make no network calls.
  - The latest download.sh run resolved 21/21 paths from fresh jsoc_info and re-validated every cached file by full decode (62,161,920 bytes, matching the pin).
  - No credentials appear in any script.
- Rights: I read the fetched CC0 notice text myself; it covers hmi.X series, which include hmi.B_720s.
- Novelty: novelty.py had to run through a wrapper, because the stock CLI crashes with `Invalid IPv6 URL` on a bracketed manifest URL in the corpus. The JSOC host matches only the two HMI recipes named above, which collect different segments and quantities. There are no downstream term matches, and the type/instrument/archive lookups return 0/0/0.
- Minor issues, not blocking:
  - The header comment of verify.sh still says "21 epochs x 2 series". The code checks exactly one series.
  - `sources.tsv` keeps an unused `disambig_bytes` column so that its pinned sha256 stays valid.
  - The dataset_id keeps "disambig".
  - All three are documented in the README and manifest.
