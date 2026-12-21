# TWINS-2 L1 ENA imager: `twins_image` flux image cubes (float64)

Native float64 energetic-neutral-atom (ENA) flux images of Earth's magnetosphere
from the TWINS-2 neutral-atom spectrometer (NASA SMEX Mission of Opportunity,
PI D. McComas, SwRI), Level-1 product `twins2_l1_imager` archived at NASA
SPDF/CDAWeb. Each record is one ~15-minute sweep image cube
`[9 energy steps][90][22]` of differential H-ENA flux. The nominal energy steps
are 1, 4, 8, 12, 16, 20, 25, 30 and 50 keV.

Units: the files carry two strings. The ISTP `UNITS` attribute of
`twins_image` reads `Flux (cm^2 sr s)^-1`. The per-record `units_of_twins_image`
variable reads `(cm^2 sr s eV)^-1` for each energy step. The recipe adopts the
per-record string: the SwRI processing writes it next to every record, and it
names the per-energy differential quantity. The `UNITS` attribute leaves out
the energy term. Both strings are checked on every file. Nothing is rescaled, so
the stored values are the same under either reading. I did not check the
absolute normalisation independently.

Each record integrates typically 10–13 spin sweeps. The per-record `title`
variable reads, for example, `13 Sweeps: 08/31/2009 03:30:20 - 08/31/2009 03:45:42`,
and 12–13-sweep images span about 850–920 s. Partial images of 1–9 sweeps at
day or imaging-pass edges are kept as published.

One sample is all `twins_image` records of one UTC day file, in stored order.
The source is CDF_DOUBLE in big-endian (NETWORK) encoding; the recipe converts
it to little-endian float64 and keeps the bit patterns. The days are 50 pinned
files spread evenly over the whole TWINS-2 archive (2,897 daily files,
2008-05-02 to 2016-10-26).

## Source and access

- Bucket: `https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/twins/twins2/imager/YYYY/`
  is the NASA GSFC HelioCloud public mirror of CDAWeb. Access is anonymous
  and the bucket is not requester-pays.
- `sources.tsv` pins the 50 keys with their size, single-part S3 ETag (MD5)
  and LastModified. `discover.sh` and `scripts/discover.py` regenerate it from
  the year listings. Selection: all keys sorted by date, list positions
  `floor((2k+1)*2897/100)` for k = 0..49.
- The whole files are 4–44 MB each, 1.68 GB for the 50 days. TWINS writes each
  variable's VDR immediately before that variable's contiguous data records. So
  `download.sh` range-fetches only the 16 KiB blocks the CDF walk needs:
  - CDR, GDR, attributes and the zVDR chain;
  - the `energy_kev` and `units_of_twins_image` records, read for checks;
  - the `twins_image` VXR tree and its GZIP CVVRs.

  That is about 13–28% of each file, roughly 1.2–5.6 MB per day. The realized
  download (blocks + control file + license page) was 217,433,318 bytes.
- Every range response must carry `Content-Range .../<pinned size>` and the
  pinned ETag (`scripts/fetch_range.sh`).
- One small day (2009-05-07, 4.2 MB) is also downloaded whole as a control.
  Its range decode must equal its whole-file decode, and its cached blocks must
  equal the whole file.

## Decode

The pure-stdlib reader is `scripts/cdfrange.py`, adapted from the accepted
`rbsp_ect_rept_l3_pitch_angle_electron_flux_f64` recipe and extended for
NETWORK encoding, pad values and plain-VVR leaves. The steps are:

1. Walk CDR → GDR → zVDR chain to `twins_image` (CDF_DOUBLE, dims
   [9,90,22], GZIP CPR, pad −1e30).
2. Walk the nested VXR tree (three levels in the probes) to the CVVR leaves.
3. Gzip-inflate each leaf to exactly 17,820 doubles per record.
4. Byte-swap to little-endian.

The checks applied per file are the identity attributes (TWINS2, L1, IMAGER,
`Logical_file_id` = key stem) and the NASA SMEX / public-availability TEXT.
FILLVAL must be −1e31, VALIDMIN 0 and VALIDMAX 10000. The `UNITS` attribute
must be `Flux (cm^2 sr s)^-1` and `units_of_twins_image` must be
`(cm^2 sr s eV)^-1`. Every `energy_kev` record must equal the nominal steps.
`sw_version` must hold a single value per day, either `Version 3.6` or
`Version 3.7`, and it is recorded per sample in the index.

## Missing values and skip rule

- FILLVAL −1e31 and pad −1e30: a record containing either is dropped whole and
  counted in the index (`dropped_fill_records`, `fill_values_dropped`). Neither
  occurs in the 50 pinned days.
- VALIDMAX: each file declares `VALIDMAX = 10000` for `twins_image`. A record
  holding any value above 1e4 is dropped whole and counted separately
  (`dropped_validmax_records`, `validmax_values_dropped`). verify.sh reads
  VALIDMAX through its own attribute walk and applies the rule independently.
  Exactly 4 of the 2,685 records are dropped, each for one out-of-range pixel:

  | Day | Record | Out-of-range value |
  |---|---|---|
  | 2010-03-11 | 9 | 14,790.34 |
  | 2012-06-06 | 56 | 26,065.98 |
  | 2015-04-19 | 46 | 987,110.24 |
  | 2015-06-17 | 31 | 128,219.63 |

  The other 2,681 records are all at or below 7,639.6.
- NaN, inf or negative non-fill values abort the run (none seen).
- Exact 0.0 is kept. It is the published value for pixels outside the field
  of view or for pixels without counts. The number of the 17,820 pixel
  positions that are 0 in every kept record of a day (`always_zero_pixels` in
  the index) is 4,886–9,559. On the 39 full days of at least 55 records it is
  4,886–6,121. The median is 5,160.
- A day with no kept record, or with every kept value 0, is skipped and
  logged in `filtered/<id>/ingest_stats.json`. The only empty file seen while
  probing is the 1-record commissioning day 2008-05-02, which is not pinned.

## Realized output

- 50 samples (all 50 pinned days, none skipped), 2,681 sweep records,
  47,775,420 float64 values, 382,203,360 bytes. Every year 2008–2016 is
  present.
- Records kept per day: 7–62. The short days are partial-coverage days, kept
  as published. VALIDMAX dropped 4 records; FILLVAL/pad dropped none.
- Zero fraction per day is 0.37–0.81 (0.544 overall). After the VALIDMAX rule,
  the daily maximum is 120.2–7,639.6 on all 50 days.
- Processing version: `sw_version` is `Version 3.6` on the pinned days
  2008-06-08..2013-05-27 (31 days) and `Version 3.7` on 2013-08-06..2016-09-28
  (19 days). I found no visible discontinuity between them:

  | Measure (median per day) | Version 3.6 | Version 3.7 |
  |---|---|---|
  | Zero fraction | 0.535 | 0.530 |
  | Daily maximum | 726 | 763 |
  | Always-zero pixels | 5,131 | 5,255 |

## Excluded on purpose

- `twins_image_e1..e9` are the same cube split by energy, so emitting them
  would duplicate the data.
- `smooth_image*` and `smooth_error_image*` are a smoothed product;
  `error_image*` is an uncertainty product.
- `pixel_sweep_count`, ephemeris, attitude, quality and support variables.
- All of TWINS-1, so two instrument histories are not blended.

## Novelty and breadth

The corpus has no energetic-neutral-atom imaging family. The nearest CDAWeb
families are in-situ particle fluxes (`cdaweb_mms1_hpca_brst_hplus_flux_f64`,
`cdaweb_rbspa_rbspice_tofxe_proton_flux_f64`, `rbsp_ect_rept_...`).

The driver measured Strict v2 on the full 50-day build before this repair,
which dropped 4 of 2,685 records. It returned verdict **OK**:

| Measure | Value |
|---|---|
| Nearest family | `cdaweb_mms1_hpca_brst_hplus_flux_f64` |
| fdist | 0.1673 |
| d_bf | 23.8% |
| c_top3 | 35.2% |
| best_bf | 3.32 (`zl.sparse_num`) |
| gap | −0.21% |

The driver measured no fill warning (`mode_share` 0.72).

## Rights

NASA Science Data license: "Unless the data file is marked with a restrictive
notice or license, data that is provided from a NASA-led mission ... are
licensed as Creative Commons Zero." `download.sh` fetches and checks this page.

The files' TEXT attribute calls TWINS "a Mission of Opportunity under NASA's
Small Explorer (SMEX) program" with "NASA-funded science instruments" whose
data "are publicly available to the scientific research community". The files
carry no Rules_of_use, copyright or license attribute, and the build fails if
one appears.

Caveat: the instruments fly on unspecified non-NASA U.S. government host
spacecraft. The mission, the instruments and the data release are NASA's.

## Scripts

| Script | Role |
|---|---|
| `download.sh` | self-test, license, liveness, block-range plan loop (`twins.py plan` + `fetch_range.sh`, 8 parallel), control file, `twins.py inventory` |
| `build.sh` | self-test, `twins.py build` (local files only) |
| `verify.sh` | self-test, `verify_samples.py`: independent CDF walk and byte compare; index, skip list, years 2008–2016, manifest totals, control file |
| `discover.sh` | author-time listing and selection, not run by the pipeline |
