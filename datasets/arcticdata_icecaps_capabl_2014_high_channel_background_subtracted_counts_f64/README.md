# ICECAPS CAPABL 2014 high-channel background-subtracted counts (HBSR, float64)

Source: NSF Arctic Data Center package
[doi:10.18739/A2QB9V62J](https://arcticdata.io/catalog/view/doi:10.18739/A2QB9V62J),
"Cloud and Aerosol Polarization and Backscatter LiDAR measurements taken at
Summit Station, Greenland, 2014" (ICECAPS; CU Boulder CAPABL 532 nm
polarization lidar). License: CC BY 4.0 (EML `intellectualRights`, pinned by
SHA-256 and re-checked by `download.sh`).

## What is collected

- One primary series, `capabl_2014_high_channel_hbsr_counts_f64`: the
  complete `HBSR` variable (`Long_Name` "High Relative Backscatter", `Unit`
  "Counts") of each of the 63 c1 daily files (2014-06-03..2014-08-04).
- HBSR is the integrated photon count of each range bin minus that
  profile's mean background. Every profile is therefore integer + c, where c
  is one multiple of 1/75 shared by all 1024 bins of the profile. The
  publisher stores it as netCDF `NC_DOUBLE`. The values are not
  float32-representable, so float64 is the native stored width. Values are
  not rounded.
- One sample per daily file: a `[Time x 1024]` array (Time = 1007..1036
  profiles of ~83 s) in stored C order (time-major), little-endian float64.
  Total: 63 samples, 66,762,752 values, 534,102,016 bytes.

Not collected: the sibling variables in the same files (BS, HD, HsigDiat, Hd,
HsigD, Hdelta, HsigDelta), and the other CAPABL years. 2010-2013, 2015 and
2016-2021 store float32 at different gate counts (Alt 1536/1166/666) and are
a different regime.

## Pipeline

- `discover.sh` (authoring only) lists the package through Solr, range-GETs
  every header and regenerates `files.tsv`: file name, DataONE object id,
  size, SHA-1, Time length, HBSR begin offset and byte count.
- `download.sh` fetches the EML (license), the Solr listing (validated
  against `files.tsv`), and then for each file two HTTP range requests: the
  16 KB header prefix and the exact HBSR span. Both must return 206 with a
  matching Content-Range. Each header is re-parsed (`scripts/cdf3.py`, stdlib
  CDF-1/CDF-2 parser with 64-bit offsets). It must reproduce the pinned
  layout: nc_type 6, dims (Time, Alt=1024), vsize = Time*1024*8, a layout
  ending at the object size. Each span is decoded and value-checked, and its
  SHA-256 is recorded in `download_manifest.tsv`. Download size is about
  535 MB, out of the 4.27 GB of whole objects.
- `build.sh` byte-swaps each span bit-exactly into
  `samples/<id>/<series>/<file>.HBSR.f64le.bin` and writes
  `index/<id>/samples.jsonl` with per-sample stats.
- `verify.sh` independently re-derives each sample element by element and
  recomputes the stats with a separate struct-based implementation. It
  enforces the missing-value policy and structural checks: float32-exact
  fraction <= 5%, and >= 90% of profiles with a single k/75 offset. It also
  checks the manifest totals.

## Missing values

Kept bit-exactly in place and counted per sample (`nan_count`, `fill_count`):
NaN (the declared placeholder) and the int32-fill-minus-background sentinel
(< -1e9, about -2147483647.43). Fatal: infinities, NaN+fill above 50% of a
sample, non-fill values outside -1e9..2.2e9 (int32-count envelope), constant
or low-distinct samples. Stored detector-glitch counts (non-fill |v| > 1e6,
e.g. 67 values near 2.29e8 in 20140605 profile 627, altitude bins 957..1023,
still on that profile's k/75 lattice) are genuine publisher values: kept
bit-exactly, counted per sample as `outlier_count`, fatal above 1% of a sample.

Realized (build of 2026-12-29): NaN 0; fill 20,322 values (0.03%, at most
988 per sample); outliers 2,151 values in 4 of the 63 samples: 20140605 (67),
20140625 (36), and one whole glitched 1024-bin profile each in 20140623 and
20140627 (values from about -7.7e8 to 1.49e9). Every profile, glitched ones
included, carries a single k/75 fraction (65,198/65,198 profiles). 1.18% of
values are float32-exact (787,715 of 66,762,752). Because 75 is odd, k/75 is
binary-exact only for k = 0, so these are essentially profiles whose background
happened to be integral (about 1/75 of profiles, close to 1.33%).

## Citation

Shupe, M., Neely, R., Walden, V., Turner, D., Bennartz, R., et al. (2014).
Cloud and Aerosol Polarization and Backscatter LiDAR measurements taken at
Summit Station, Greenland, 2014. Arctic Data Center. doi:10.18739/A2QB9V62J
