# ESA CCI Soil Moisture v09.2 COMBINED daily float32 development

## Outcome

Accepted `esacci_sm_combined_daily_soil_moisture_f32`. Each of its 366 samples is one day of 2020 from the ESA Climate Change Initiative Soil Moisture COMBINED product, version v09.2. The samples hold native float32 volumetric surface soil moisture (m3 m-3) from the merged active scatterometer and passive radiometer retrievals on the regular global 0.25° grid. Only valid land cells are kept.

This is the corpus's first soil-moisture family. Gridded float32 geophysical fields already exist (`weatherbench2_era5_pressure_level_fields_f32`, `cmip6_cesm2_historical_daily_precip_f32`, `gwa_v4_country_wind_speed_100m_f32`). This recipe differs from them in three ways:
- it is a merged satellite microwave retrieval rather than reanalysis or model output;
- it is bounded in [0, 1];
- each sample is a sparse, land-only, valid-cell vector.

zlsim measured it as novel (OK). The nearest family is downstream `h1_ddm_d`, at distance 0.0606.

## Source and rights

- Source: CEDA archive (NERC EDS, the CCI Open Data Portal host), `https://dap.ceda.ac.uk/neodc/esacci/soil_moisture/data/daily_files/COMBINED/v09.2/2020/`.
- Catalogue record and DOI: 10.5285/d4e66299f5054129b8076fb7502949e1.
- Files: 366 NetCDF4 daily files, 724,454,063 bytes. The size and CEDA MD5 of every file are pinned in `scripts/inventory.tsv`, and the inventory's own SHA-256 `18951a90…5fb05` is pinned in the code.
- License: ESA CCI Soil Moisture terms and conditions v2 PDF (433,642 bytes, SHA-256 `19ebf6868149c09701fba29466d54b7dcafa8cb51d6140b7bdfd69b6b5576c46`). It says: "The CCI datasets held on the CCI Open Data Portal may be used by any user for any purpose". The conditions are:
  1. acknowledge ESA CCI, the Soil Moisture CCI project and the data providers, and cite the DOIs;
  2. users are encouraged to interact with the programme;
  3. IPR stays with the producers;
  4. no warranty.

  No clause restricts commercial use, redistribution or derived works.
- The 00README (SHA-256 `2e3d5487…004b`) points to this PDF and states "Public data: access to these data is available to both registered and non-registered users". Every file carries `license = "ESA CCI Data Policy: free and open access."`.
- `download.sh` refetches both artefacts on every run and fails if either changes. Manifest SPDX: `LicenseRef-ESA-CCI-Soil-Moisture-Terms`.

## Shape and conversion

Each natural record is one daily global file. Decoding of its `sm` variable:
- A pure-stdlib HDF5 reader decodes `sm` (float32 LE, shape (1, 720, 1440), one shuffle(4)+deflate chunk). The reader is copied from the accepted `noaa_cdr_oisst_v21_sst_i16` and verifies the lookup3 checksum of every metadata block.
- The chunk is inflated to exactly 4,147,200 bytes and the shuffle is undone.
- The grid is scanned row-major: latitude from 89.875 southward, longitude from -179.875 eastward.
- Cells equal to `_FillValue` -9999, and any NaN cells, are dropped. The remaining values are written bit-for-bit as little-endian float32.
- The code requires `scale_factor`, `add_offset` and `missing_value` to be absent, so the stored floats are the physical values.

Fill covers ocean, ice sheets, frozen, snow-covered or densely vegetated land, and days without a retrieval: 82–93% of the grid, with a mask that changes daily. Keeping it would make every sample mostly a constant sentinel. Dropping NODATA in row-major order follows the accepted `hydrosheds_v1_flow_accumulation_30s_u32`.

Excluded:
- the ACTIVE product (percent-saturation units) and the PASSIVE product;
- other versions and years;
- the `sm_uncertainty`, flag, sensor, time and coordinate variables.

## Accepted output

- Primary samples: 366, every day from 2020-01-01 to 2020-12-31
- Primary values: 47,329,546
- Primary bytes: 189,318,184
- Valid cells per day: min 77,632 (2020-01-01), median 114,947, max 187,579
- Overall valid fraction: 12.47%; NaN cells: 0
- Value range: [0.0, 1.0] m3 m-3; daily means 0.191–0.209
- Distinct values per day: min 77,435, median 114,583
- Median fraction of values with all 12 low mantissa bits zero: 0.03%
- Aggregate decoded SHA-256: `1079881a6e357ea0c7ad5f6aed8f9c6f077f6e7a79a18a64df61db5e645d43cd`

The build and the independent byte-for-byte verify both completed against the pinned local files.

## Judge checks

- **Gate:** `gate.py` passed with no warnings (366 samples, median 114,947 values, width 32).
- **verify.sh:** my own run exited 0 in 80 s and reproduced the aggregate SHA-256 above. It re-decodes every file by an independent route (creation-order link index, zip unshuffle, bit-pattern fill and NaN classification) and checks the samples, index, stats and manifest totals.
- **build.sh:** reads only `.data/downloads`. The Python scripts make no network calls and contain no credentials.
- **Bytes:** I struct-decoded 6 dates spread over the year.
  - Values are non-negative, with quantiles 0.02–0.40.
  - Exponents fall in 120–125, all 256 low-byte values occur, and the largest low-byte share is 0.6%. So the floats are full precision, with no lattice and no widening.
  - The median absolute difference between neighbouring values is about 0.012. Only 1.2–2.2% of steps jump by more than 0.1 at dropped-fill gaps.
  - Consecutive days share 0.4–1.3% of exact values, so they are not near-duplicates.
- **Independent decode:** for 20200101 and 20200815 I found the zlib streams in the raw files without h5lite, inflated and unshuffled them, and dropped fill. The `sm` grid (median 0.19) matches the emitted samples byte for byte. The `sm_uncertainty` grid (median 0.01) does not.
- **Rights:** I decoded the terms PDF text myself through its ToUnicode CMaps and confirmed the "any user for any purpose" grant and its four conditions. The pinned SHA-256 values of the PDF and the 00README match the downloaded files.
- **Novelty:** `novelty.py` with the URL and terms (soil moisture, esacci, smap, smos, ascat, volumetric water), and with type, instrument and archive, found no prior soil-moisture or ESA CCI family locally, in the registry, in the ledger or downstream. The few hits were a same-host unrelated CEDA recipe and substring false positives. The downstream 32-bit directory has no soil-moisture entry. Labelled `new_quantity`.
- **Homogeneity:** one product, version, production run and writer (366/366), one grid, one unit and one 2020 sensor constellation. Seasonal coverage changes the sample length (monthly median 82k to 186k cells), not the value regime.
- **Volume:** 366 natural records totalling 189 MB from a 724 MB download (26%). This is a coherent one-year subset of the ~25 GB 1978–2024 record, above the downstream ~100 MB need and below the 1 GB cap.
