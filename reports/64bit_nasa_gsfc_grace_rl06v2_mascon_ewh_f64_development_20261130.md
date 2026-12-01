# NASA GSFC GRACE/GRACE-FO RL06 v2.0 mascon EWH float64 development

## Outcome

Accepted `nasa_gsfc_grace_rl06v2_mascon_ewh_f64`. It holds every monthly global solution of the NASA GSFC RL06 v2.0 GRACE/GRACE-FO mascon product, OBP-ICE6GD variant. Each sample is one month: the surface-mass anomalies of all 41,168 one-arc-degree equal-area mascons, in cm of equivalent water height, as native little-endian IEEE float64.

This is the first gravimetric mass-anomaly (terrestrial water storage, ice and ocean-bottom-pressure) family in the corpus. The existing GRACE-named families are a different quantity: Level-1B accelerometer (`gracefo_l1b_ach1b_transplant_accelerometer_f64`) and platform magnetometer (`gfz_gracefo_fgm_acal_bnec_f64`). The only gravity-field family, `nasa_pds_gravity_harmonics_f64`, holds GRAIL planetary spherical-harmonic coefficients. Novelty kind: `new_quantity`.

## Source and rights

- Source: NASA GSFC Geodesy and Geophysics Laboratory, https://earth.gsfc.nasa.gov/geo/data/grace-mascons
- File: `GSFC.glb_.200204_202606_RL06v2.0_OBP-ICE6GD.h5`
- Bytes: 174,165,410
- SHA-256: `2078d0ac3bce7bd0d6a04ed3160c54399e9148b4332bbfac568e52f198bca3e7`
- Last-Modified: 2026-10-27, ETag `a618da2-65ed57dcc6497`
- Format doc: `gsfc_mascons_hdf5_format_rl06v2.pdf`
- License: CC0-1.0 (NASA-led mission default; U.S. Government work)
- Citation: Loomis, Luthcke & Sabaka (2019), J Geod 93, 1381-1398

NASA Earthdata data-use guidance states: "Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0)." It also states: "NASA material is not protected by copyright within the United States, unless noted."

GRACE (NASA/DLR) and GRACE-FO (NASA/GFZ) are NASA-led missions. NASA GSFC authors and hosts the product. The GSFC page carries no restriction and asks only for the citation. The accepted `gracefo_l1b_ach1b_transplant_accelerometer_f64` family was approved on the same basis. Download is anonymous HTTPS.

## Shape and conversion

`/solution/cmwe` is a contiguous, unfiltered float64 LE HDF5 dataset with dims [41,168 mascons, 258 months], stored mascon-major at offset 1928.

The file is MATLAB-written HDF5 that older repo walkers rejected. It has a v0 superblock, v1 object headers with scattered continuation blocks, and compact link-message groups. A pure-stdlib reader, `scripts/gsfc_h5.py`, handles it and runs a synthetic self-test before every build and verify.

Build writes column j, the month, as one contiguous 41,168-value file in source mascon order. Values are copied bit-exactly.

Excluded material:
- `/uncertainty/noise_2sigma`: exactly rank-1, so its months are scaled copies of each other.
- Leakage arrays: per-mascon constants.
- `/mascon/*` coordinates, areas and basin codes.
- `/time` and `/size` bookkeeping. Time tags appear only as index fields.

Missing months, including the July 2017 to May 2018 mission gap, are absent from the source rather than filled, so there is no sentinel. NaN or Inf, a constant month, low distinctness, or a repeated month is fatal in both build and verify.

## Accepted output

- Primary samples: 258 (all solutions in the file; 2002.293 to 2026.455 decimal year)
- Values per sample: 41,168 (329,344 bytes)
- Primary values: 10,621,344
- Primary bytes: 84,970,752
- Value range: [-1022.14, 276.42] cm EWH
- Per-month sd: about 6 to 36 cm, widening over time
- Distinct values: 41,168 in every month
- Aggregate SHA-256 of the samples in index order: `9087112477d8925c10509462456558b93b5e5fe245b443fcfa94d9a1bd3e15d8`
- Breadth (zlsim): OK. Nearest family is `grail_lgrs_kbr1c_ka_band_ranging_f64` at distance 0.0463 with a 4.2% loss, above the 3% threshold.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it and it succeeded. The self-test passed and all 258 months matched the strided re-derivation byte for byte.
- **Independent decode:** a /tmp stdlib script read the raw file without the recipe's reader. It located the cmwe layout message (offset 1704 → address 1928, 84,970,752 bytes) and dims (41168, 258) at offset 1616, transposed the block, and matched months 0, 1, 100, 179 and 257 byte for byte.
- **Orientation:** the per-mascon mean over the 72 months in 2004.0-2010.0 is at most 3.2e-15, matching the documented baseline.
- **Which block is cmwe:** the other 85 MB block, at 88,479,986, is all-positive (0.32-52.86) and exactly rank-1, with row0/row5000 = 3.80287 for every month. That confirms it is noise_2sigma and that excluding it is correct.
- **Width honesty:** values use the full mantissa. About 3.6% of values, confined to mascons 0-13017, carry 20-30 trailing zero bits. This looks like arithmetic cancellation in the source: only about 10 values per month are exactly representable in float32, so the data is not widened.
- **Duplicates:** consecutive months share no identical values, and their mean |diff| is about 2 cm. The 258 sample hashes are unique.
- **Rights:** I opened the Earthdata guidance and the GSFC page myself; the wording quoted above is from those pages. Scripts contain no credentials, and build and verify use local files only.
- **Novelty:** `novelty.py` URL, term, vocabulary and type/instrument/archive queries returned no mascon, terrestrial-water-storage or EWH family. Direct greps of the downstream `numeric_datasets` and `transformer/source_data` agree.
