# ESO VLTI GRAVITY HIGH-resolution calibrated visibilities: VIS2DATA and T3PHI (float64)

Optical/near-infrared long-baseline interferometry from the four-telescope
VLTI beam combiner GRAVITY. The recipe takes the instrument's science
spectrometer (`INSNAME = GRAVITY_SC`, 1,628 K-band channels, about 1.99 to
2.45 µm) from ESO Phase-3 calibrated products and emits two primary series:

| series | source column | unit | typical range |
| --- | --- | --- | --- |
| `gravity_sc_vis2data_f64` | `OI_VIS2.VIS2DATA` (`1628D`) | dimensionless squared visibility | 0 to 1, flagged edge channels far outside |
| `gravity_sc_t3phi_f64` | `OI_T3.T3PHI` (`1628D`, `deg`) | closure phase, degrees | -180 to +180 |

Both columns are stored natively in the FITS files as big-endian IEEE binary64.
The recipe byte-swaps them to little-endian without any arithmetic.

## Credit and license

All data in the ESO archive "retain ESO's copyright, and are distributed
according to the terms of the Creative Commons Attribution 4.0 International
license (CC BY 4.0)"
([ESO data access policy](https://archive.eso.org/cms/eso-data-access-policy.html)).
Required acknowledgement:

> Based on data obtained from the ESO Science Archive Facility with DOI:
> https://doi.org/10.18727/archive/101 (GRAVITY reduced data obtained by
> standard ESO pipeline processing).

Instrument reference: GRAVITY Collaboration 2017, A&A 602, A94. Only products
whose `obs_release_date` is before the 2026-11-30 pin are listed, so none are
proprietary. ESO asks users to keep to at most five concurrent downloads:
`download.sh` uses 4 parallel workers by default (`PARALLEL`, capped at 5).

## Product selection (one instrument mode)

`products.tsv` (committed, 1,591 rows) pins the products. It was produced by
`discover.sh` with this ESO TAP ObsCore query:

- `instrument_name = 'GRAVITY'`, `dataproduct_type = 'visibility'`,
  `dataproduct_subtype = 'calibrated'`
- `4133 < em_res_power < 4134`: the HIGH-resolution grating epoch from late
  2019 on, with NWAVE = 1628. The earlier epoch (`em_res_power` 4201.1,
  2016-2019) has a different channel grid and is excluded.
- ORIGFILE `GR_SVCS_<obs>_<date>_[AU]1234_SINGLE_HI_COMB.fits`: calibrated
  science visibilities (`ESO PRO CATG = SINGLE_SCI_VIS_CALIBRATED`),
  single-field, HIGH resolution, combined polarization. Split-polarization
  (`_SPL`), dual-field, uncalibrated (`GR_SSVS`, `GR_SCVS`), MEDIUM and LOW
  products are all excluded.
- `obs_release_date < 2026-11-30T00:00:00Z`

The mix is 1,380 auxiliary-telescope products (`ESO-VLTI-A1234`) and 211
unit-telescope products (`ESO-VLTI-U1234`), spread over 453 target names and
162 programmes, with observation dates from 2019-11-28 to 2026-07-14. Science targets
and calibrators run through the same pipeline and produce the same quantity.
All products come from the 2026 IDP reprocessing (pipeline `gravity/1.9.7`).
There is one product per ORIGFILE; no duplicates.

## Download (range requests only)

Each GRAVITY file is about 10 to 85 MB, mostly an `IMAGING_DATA_ACQ` image and
the `OI_VIS` table. `download.sh` fetches only what is needed:

1. It fetches a 384 KiB prefix: the primary header (about 181 KB of ESO
   keywords) and the small leading tables. The total file size is read from
   `Content-Range`.
2. `scripts/gravity_oifits.py plan` walks the HDUs: the header length is the
   first `END` card rounded up to 2880 bytes, and the data length is
   `|BITPIX|/8 * NAXIS1 * NAXIS2 + PCOUNT`, padded to 2880. When the walk needs
   a header it does not have yet, it asks for a 23 KiB range at that offset.
3. The exact `OI_VIS2` and `OI_T3` `GRAVITY_SC` extensions (header plus padded
   data) are fetched as `OI_VIS2_SC.fits` and `OI_T3_SC.fits`.
4. `finalize` checks the primary keywords (`INSTRUME`, `ORIGFILE`, `ARCFILE`,
   `PRODCATG`, `ESO PRO CATG`, `ESO INS SPEC RES = HIGH`,
   `ESO INS POLA MODE = COMBINED`). It also checks that `OI_WAVELENGTH
   GRAVITY_SC` gives NWAVE, that the `VIS2DATA`/`T3PHI` and `FLAG` repeat
   counts equal NWAVE, that the row width equals `NAXIS1`, and that each file
   size equals the header plus the padded data. It then writes `product.json`
   (offsets, HDU list, sha256 of each extension) and deletes the walk segments.

Every HTTP response must be `206` with the exact requested `Content-Range`, and
the total size must stay the same across one product's requests. A completed
product is skipped on rerun after a sha256 check. A failed product is retried 3
times; if any product still fails, the script exits non-zero and a rerun
resumes.

Expected volume, estimated from `access_estsize` and a 12-product probe across
every size class: about 1.53 GB kept on disk and about 2.2 GB transferred. In
the probe, 4 workers fetched 12 products in about 15 s.

## Build and samples

For each product, in `dp_id` order, and each of the two tables, the build:

- parses the header layout, unpacks the column per row as `>1628d`, and checks
  that `FLAG` holds logical bytes
- drops rows whose `FLAG` is True on all 1,628 channels. The pipeline writes
  such rows as 0.0 or NaN fill, or as frames it rejected outright; in the
  probe, 33 of 264 VIS2 rows and 23 of 176 T3 rows were dropped
- keeps every other row whole, flagged channels included, and writes the
  rows row-major as little-endian float64 to
  `samples/<id>/<series>/<dp_id with ':' -> '-'>.f64`

The sample shape is `[rows_kept, 1628]`. VIS2 rows are 6 baselines x frames
and T3 rows are 4 triangles x frames; the frame count (1 to 7, or more for long
products) is fixed by the observation. The index row records the shape,
`dp_id`, ORIGFILE, facility, MJD, min/max computed from the stored values,
sha256, rows dropped, flagged values kept, and non-finite values. Empty or
constant samples are skipped and listed in
`filtered/<id>/ingest_stats.json`. In the full build, 9 T3 tables had every
row flagged and were skipped.

`verify.sh` runs the synthetic self-test. It then re-derives every sample
with a second decoder (a separate header parse, with `array` byteswap instead
of `struct`) and byte-compares the result. It also checks the index metadata,
sha256, stored min/max, nonconstant finite range, file-set equality, and the
manifest sample counts and byte totals.

## Observed value behaviour (12-product probe)

- T3PHI: -179.6 to 179.8 degrees, with no non-finite values in kept rows.
- VIS2DATA: valid channels mostly fall in 0 to 1.3. In some AT products,
  mostly flagged channels hold extreme values, from about -1e20 to 1e23 (see
  the realized scope below for full-build counts). These are real pipeline output, kept as stored and not
  clipped. No non-finite values were left after the fully flagged rows were
  dropped.

## Realized scope (full build, 2026-11-30)

- Download: 1,591/1,591 products fetched, 1,532,798,772 bytes of extensions
  retained, about 33 minutes with 4 workers.
- `gravity_sc_vis2data_f64`: 1,591 samples, 22,992 rows kept (672 fully
  flagged rows dropped), 37,430,976 values, 299,447,808 bytes. Samples hold
  1,628 to 87,912 values (median 19,536). No non-finite values; 5,907 exact
  zeros (0.016%); 414,815 individually flagged values kept. 14,151 values
  (0.04%, in 360 products) have |VIS2| > 10. Of these, 12,128 are flagged and
  2,023 are not (low-SNR calibrated channels); 4,107 fall within 50 channels
  of a band edge. The extremes are -1.71e23 and 7.73e23. Of the 37.0 M
  unflagged values, 86,568 (0.23%) lie outside [-0.5, 1.5]. All values are
  kept as stored.
- `gravity_sc_t3phi_f64`: 1,582 samples, 15,119 rows kept (597 dropped),
  24,613,732 values, 196,909,856 bytes. The range is -180.0 to 180.0 deg, with
  no non-finite values or exact zeros. 9 products have every OI_T3 row fully
  flagged, so they have no T3 sample. They are listed in
  `filtered/<id>/ingest_stats.json` and their VIS2 samples are kept.
- Primary total: 3,173 samples, 496,357,664 bytes.

## Files

- `discover.sh`: TAP ObsCore query that writes `products.tsv` (metadata only).
- `products.tsv`: pinned product list.
- `download.sh`: range-only fetch with header walk.
- `build.sh` / `verify.sh`: decode and independent re-derivation.
- `scripts/gravity_oifits.py`: pure-stdlib FITS/OIFITS walker, decoders, and
  synthetic self-test (`selftest`).
