# AIM SOFIE Level-2 temperature and 3.064 um ice-extinction float64 development

## Outcome

I accepted `nasa_aim_sofie_l2_mesospheric_temperature_ice_extinction_f64`. It holds two native float64 primary series decoded from AIM SOFIE (Solar Occultation For Ice Experiment) Level-2 v1.3 daily netCDF-3 files:

- **Temperature:** tangent-point atmospheric temperature, in K.
- **Extinction_3064:** the 3.064 um polar-mesospheric-cloud water-ice extinction coefficient, in 1/km.

This is the corpus's first satellite limb or solar-occultation retrieval family at any width. The nearest relatives are radiosonde temperature profiles (i16/i32), Argo CTD profiles (f32), GNSS-RO excess phase and Cassini ring occultation; none of them is a retrieved mesospheric temperature or ice-extinction profile. Strict v2 measures STRONG for both series. The nearest family is `tr_ood:morphodunes_piv_uv_f64`, at fdist 0.49 for Temperature and 0.55 for Extinction. Production gap is -8.3% for Temperature and -20.7% for Extinction.

## Source and rights

- **Source:** NASA SPDF CDAWeb AIM SOFIE holdings on NASA GSFC's public HelioCloud bucket `gov-nasa-hdrl-data1`. Access is anonymous HTTPS and the bucket is not requester-pays.
- **Population:** 4,993 unique daily `SOFIE_Level2_YYYYDDD_01.3.nc` files, 27.8 GB in total. Of these, 4,945 are eligible (at least 1,000,000 bytes, which excludes near-empty days with fewer than 4 events).
- **Selection:** 340 pinned days at indexes floor((2k+1)N/680), about every 14.5th eligible day, from 2007-145 to 2023-053.
- **Pinning:** `sources.tsv` records each key, its size and its single-part S3 ETag (MD5). The file's own SHA-256 is `f1245ee95baac7e1a638b29a75734b0e595360b8fe1610d31c6f80284cca0ad5`.
- **Download:** 1,931,749,872 bytes.
- **License:** CC0 1.0, under the NASA Science Data license: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission ... are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
  - AIM is a NASA SMEX mission, and no file carries a restrictive notice.
  - `download.sh` fetches the license page and checks this sentence.
  - The accepted `icon_ivm_a_l27_ion_drift_velocity_f64` rests on the same basis.

## Shape and conversion

- **Sample:** one netCDF variable of one daily file, as the full (event × 736 altitude) array.
  - Event-major, in file record order (sunrise and sunset occultations).
  - Altitude runs from 150.0 km down to 3.0 km in 0.2 km steps; the grid is pinned byte-for-byte.
  - The daily file is the archive's distribution granule. A single 736-value profile is below the 1,000-value median floor.
- **Decoder:** `scripts/nc3.py`, a pure-stdlib netCDF-3 reader (classic and 64-bit offset, STREAMING, single-record-variable special case). It is self-tested on synthetic files.
  - It reads each record slab at begin + r × recsize. The record size is 223,812 bytes for the 50-variable layout and 229,700 bytes for the 51-variable layout.
  - Big-endian NC_DOUBLE values are byte-swapped to little-endian with no arithmetic.
- **Missing values:**
  - The native -1e24 fill is kept in place. It is 37.5% of Temperature values (fixed valid window 102-10 km) and 46.7% of Extinction values.
  - The exact 1e-14 Extinction retrieval floor is kept: 574,689 values, 17% of non-fill.
  - Index min/max are taken over the stored values, including fill.
- **Width:** every non-fill value is a publisher-rounded 6-significant-digit decimal stored as NC_DOUBLE. Only 0.8% of Temperature values and 0% of Extinction values are float32-exact, so float64 is the native, non-widened width.
- **Excluded:** the other 13 extinction channels, the gas mixing ratios, the precision fields, Pressure, and the WACCM-extended Temperature_ext. These would be sibling or derived series.

## Accepted output

| series | samples | events | values | bytes | fill share | aggregate SHA-256 |
|---|---|---|---|---|---|---|
| `sofie_temperature_f64` | 340 | 8,518 | 6,269,248 | 50,153,984 | 0.375 | `902a30768d80e0701cc5d94d36cae4bca7a5f4bb1569dae0b27cc92c11f839ca` |
| `sofie_extinction_3064_f64` | 340 | 8,518 | 6,269,248 | 50,153,984 | 0.467 | `c6a637ed0d8c1d4385963b4f469b377fded436c0b1bc29deadc5050ab5cbe8e5` |

- **Totals:** 680 samples, 12,538,496 values, 100,307,968 bytes.
- **Sample size:** minimum 5,888 values, median 20,608, maximum 22,816.
- **Events per day:** 8 to 31.
- **Days per year:**

| 2007 | 2008 | 2009 | 2010 | 2011-2014 | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021-2022 | 2023 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 16 | 22 | 23 | 24 | 25 each | 21 | 19 | 6 | 8 | 24 | 25 | 24 each | 4 |

  2017 and 2018 are thin because the archive is thin there.
- **Skipped by the 80% fill rule:** none.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings. `verify.sh` succeeds when I run it myself: self-test, full byte re-derivation of 680 samples, index recompute, all 17 years, and manifest totals.
- **Independent parse:** my own netCDF-3 header parser on 8 days (first, middle, last and 5 random; both layouts) reproduces every Temperature and Extinction_3064 sample byte for byte.
- **Full scan:** 8,518 profiles, no exact duplicate profiles, no all-fill profiles.
  - Temperature non-fill is mostly 125-295 K. There are 14 native retrieval outliers above 350 K (11 in one 2015220 profile top) and 21 exact 110.0 values; both are negligible publisher content.
  - Extinction spans 1e-14 to 9.1e-3.
  - High bytes fit IEEE-754 doubles.
- **Rights:** I read the downloaded NASA license page. A header byte-scan of all 340 files finds no license or restriction text. DataCite has no SPDF DOI for SOFIE, and CDAWeb NotesA.html timed out for me as well.
- **Novelty:** term searches found no SOFIE, limb-sounder or solar-occultation material locally or downstream. `novelty.py --url` crashes on an existing entry, so I grepped manifests for URLs instead: no `aim/sofie`. The type, instrument and archive queries each return 0.
- **Strict v2 (driver):** STRONG, with no redundant series, sibling clones, fill warnings or interleave warnings.
- **Hygiene:** `scripts/__pycache__` is regenerated because `python3 -I` ignores PYTHONDONTWRITEBYTECODE. It is covered by `.gitignore`.
