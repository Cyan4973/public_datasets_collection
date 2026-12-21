# SDO/HMI full-disk VFISV inversion confidence index (hmi.B_720s confid_map), uint8

One native per-pixel enumerated map that ships with every record of the
definitive SDO/HMI full-disk vector magnetogram series `hmi.B_720s` at the
Stanford JSOC: the `confid_map` segment, the confidence index (codes 0..6) of
the Milne-Eddington (VFISV) inversion. It is collected as the single series
`confid_map_u8`.

One sample is the `confid_map` file of one 720 s record: a whole 4096 x 4096
CCD image in FITS storage order. Images are never tiled, cropped or remapped.

The dataset_id (`..._disambig_confid_codes_u8`) predates the drop of the
disambig series at judge review and is kept unchanged because the pipeline
keys on it.

## Code definitions

Primary source: Hoeksema et al. 2014, *Sol. Phys.* 289, 3483 (arXiv:1404.1881),
Appendix A ("Data segment confid_map"). Secondary
source: the JSOC segment documentation
<http://jsoc.stanford.edu/doc/data/hmi/sharp/sharp.htm>, which repeats the same
segment descriptions for the SHARP series.

### confid_map (inversion confidence index)

The value is the highest item number whose condition holds:

| code | Hoeksema 2014 table | sharp.htm wording |
|---|---|---|
| 0 | pixel with no known problems | no issue in the input Stokes |
| 1 | one of Stokes Q/U/V or LoS field below noise threshold | transverse (Q, U) signal weak |
| 2 | two of them below threshold | LoS (V) signal weak |
| 3 | all of them below threshold | both weak |
| 4 | VFISV did not converge properly (see conv_flag) | same |
| 5 | bad pixel, aberrant compared to adjacent pixels | \|B cos(incl)\| differs from the magnetogram LoS field by > 500 G |
| 6 | missing data in at least one input Stokes image | same |

Every off-disk pixel has NaN input Stokes, so it carries code **6**.
download.sh, build.sh and verify.sh require the four image corners to be 6.
On disk, the code is 0 in active regions and plage, 1-2 over most of the quiet
Sun, and rises towards the limb. Probe rows: on the 2015-01-01 record, row
2048 holds 0:933, 1:2116, 2:780, 3:41, 6:226; on the 2024-07-01 record, row
300 holds 0:222, 1:635, 2:424, 3:36, 6:2779. Codes 4 and 5 are documented but
rare, so verify.sh accepts them without requiring them.

**Expected fill warning:** off-disk code 6 covers about 32 % of every image
(1 - pi x 1905^2 / 4096^2: the disc of radius ~1,905 px inside the 4096 x 4096
frame; the card's 21 % estimate was too low). The most common on-disk level
(1) covers roughly 30-40 % of the frame (about half of the on-disk pixels on a
central row). Realized pooled shares over the 21 images: 0 = 13.8 %,
1 = 36.5 %, 2 = 16.8 %, 3 = 0.7 %, 4 about 50-100 pixels per image, 5 never,
6 = 32.2 % (about 29.8 % in January, 34.3 % in July, because the disc looks
larger near perihelion). Both are properties of the native product, not of
the recipe. verify.sh rejects any sample whose dominant code
reaches 80 %.

### disambig: dropped at judge review

The recipe first also collected the `disambig` segment as a second series.
It was dropped at judge review. It is a packed word of three boolean
180-degree azimuth-flip flags (bit 0 potential-field acute angle, bit 1
random assignment, bit 2 radial-field acute angle), with no magnitude or
ordinal meaning, and its middle bit is a pseudo-random assignment by design.
The judge measured P(bit1=1 | bit0 != bit2) = 0.499 to 0.500, and codes 1/3
and 4/6 are equally frequent in every sample. Only `confid_map` is fetched
and built now.

## Scope and homogeneity

- **Epochs:** 21 semiannual epochs at 00:00:00 TAI on 1 Jan / 1 Jul, from
  2016-07-01 to 2026-07-01. Each target month takes the first day 1..7 whose
  record passes the filters. For 20 months that is day 1. For 2017-01 it is
  2017-01-02, because 2017.01.01_00:00 has QUALITY 0x00010000. The epochs
  cover the cycle-24 decline, the 2019-2020 minimum, and the rise, maximum
  (2024-2025) and early decline of cycle 25.
- **Record filter:** QUALITY == 0x00000000 only.
- **One processing regime.** Every pinned record has:
  - INVCODEV `vfisvcombine FD10 2013 Apr. 30; uses time-dependent HMI filter phase maps`
  - CODEVER5 `disambig_v3.c,v 1.18 2015/04/23`
  - AMBCODEV `disambig_v3 2013 Dec 06`
  - AMBGMTRY 2
  - AMBNEROD 1

  A monthly survey of first-of-month records (2026-12-21) found these
  regimes in earlier records:
  - 2010-05 .. 2016-04: plain `vfisv FD10` inversion builds dated
    2012 Apr. 13, 2012 Jun. 23, 2013 Mar. 13 and 2013 Apr. 30
  - disambig_v3 revisions 1.15 and 1.17

  The `vfisvcombine` + rev 1.18 regime starts with the 2016-05 records. The
  earlier years are therefore excluded on purpose, rather than mixing
  inversion builds within a series. sources.tsv pins the version keywords
  for each record. At download time, resolve_plan.py re-checks them, along
  with QUALITY and the processing DATE, against a fresh jsoc_info answer. Any
  change is fatal and calls for a re-pin.
- **Volume:**
  - samples: 21 (one series), each 16,777,216 values (bytes)
  - primary output: 352,321,536 bytes
  - download: 62,161,920 bytes of RICE_1 FITS (21 confid_map files, 2.85-3.08 MB each)
- **sources.tsv** still has a `disambig_bytes` column from authoring. It is
  unused and kept byte-identical so the pinned sha256 stays valid.
- **Sample naming:** `samples/<id>/confid_map_u8/<YYYYMMDD>.u8`. The index rows
  carry t_rec, target month, QUALITY, processing DATE, the version keywords,
  min/max, the full histogram and the sha256.

## Relation to other recipes

- `nasa_heliocloud_sdo_hmi_vector_br_i32` uses `hmi.B_720s` as its parent
  record too. But it collects the NASA HelioCloud re-gridded radial field Br
  (int32, from the S3 bucket). It never fetches the `confid_map` segment
  (nor `disambig`). Those are different files and different quantities
  (inversion processing state, not field values).
- `jsoc_hmi_sharp_patch_masks_u8` collects `conf_disambig` (codes
  0/50/60/90) of `hmi.sharp_720s` HARP cutouts. That is a different series,
  a different segment and a different quantity (confidence class of the
  disambiguation, not the inversion confidence). This recipe
  reuses that recipe's tested RICE_1 decoders, adapted.

## Pipeline

- `discover.sh` (author time only) runs one `jsoc_info op=rs_list` query
  covering days 1..7 of the 21 target months. It applies the epoch and regime
  rule, then sends a paced `curl -I -L` per segment file to get its size
  (it still pins disambig sizes from the original two-series design).
  It writes `sources.tsv` and sends no export requests.
- `download.sh`:
  1. Checks `sources.tsv`: sha256, 21 records, aggregate size, one regime,
     QUALITY 0.
  2. Fetches evidence, warn-only: the JSOC CC0 notice, sharp.htm and the
     arXiv abstract page.
  3. Runs one `jsoc_info` query to resolve the *current* SUMS directory of
     each record (SUMS units are re-staged and move) and to confirm that the
     pinned keywords are unchanged. If the query fails, it falls back to the
     directory pinned at discovery.
  4. Fetches each file with resumable `curl -fL -C - --retry 10
     --speed-limit 1024 --speed-time 120` into `.part` files, without
     `--max-time`. Then it checks the pinned size and runs
     `scripts/check_payload.py`: full decode, header regime, DATASUM, HDU
     CHECKSUM, 4096x4096, documented code set, off-disk corner code. All 21
     files are required. Any cached disambig FITS left in this recipe's own
     download directory by earlier runs is removed as unplanned. A failure exits non-zero, and a re-run resumes.
     SHA-256 receipts go to `downloads/<id>/fetch_status.tsv`.
- `build.sh` runs `scripts/selftest.py` first. The self-test uses a CFITSIO
  `fits_rcomp_byte` port to encode synthetic rows that exercise every block
  code (-1..6), wraparound and short final blocks, plus synthetic
  full-disk-like FITS images. Both decoders must reproduce them exactly, and
  six header/checksum corruptions must be rejected. It then runs
  `scripts/build.py`, which decodes each file with `scripts/hmi_fits.py`.
- `verify.sh` runs `scripts/verify.py`, which re-derives everything with its
  own header walker, checksum and byte-wise Rice decoder (a port of CFITSIO
  `fits_rdecomp_byte`). It compares every sample byte for byte and re-checks
  the index, the manifest totals (exactly one series, 21 samples,
  352,321,536 bytes), the code set (0..6, with 0/1/2/3/6 present), the
  corners (6), per-sample non-degeneracy (>= 4 codes, dominant < 80 %),
  scope (21 epochs), the floor and the cap.

Decoder validation on real data (author phase, range requests under 1 MB):

- Rows 100/1024/2048/3000 of the 2015-01-01 record reproduce the scout's
  histograms exactly.
- 201 equatorial rows of the 2026-01-01 record decode identically through
  both decoders.

Expected decode time is about 4 s per file per decoder.

## License

CC0-1.0, per the JSOC CC0 notice (<http://jsoc.stanford.edu/JSOC_Data_Policy.html>),
which covers the `hmi.X` series. Credit "Courtesy of NASA/SDO and the HMI
science team" and cite Hoeksema et al. 2014.
