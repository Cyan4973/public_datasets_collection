# FAO WaPOR v3 L1 monthly NPP int32 development

## Outcome

Accepted `fao_wapor3_l1_monthly_npp_codes_i32`. It is the first net primary production (NPP) family in the corpus, and the first FAO WaPOR family.

The recipe has one primary series, `npp_m_ov6_i32`. It holds FAO WaPOR v3 Level-1 monthly Net Primary Production (mapset `L1-NPP-M`) as native Int32 codes:
- the physical value is code x 0.001 gC/m²/month;
- -9999 is nodata and is kept in place.

There is one sample per month, a whole-globe 1920x960 raster, for every mature month from 2018-01 to 2026-09.

The nearest local families measure different quantities:
- evapotranspiration (MODIS MOD16 u16);
- aboveground biomass (ESA CCI u16);
- the geo_product_raster indices.

There is no NPP, GPP or WaPOR material locally, in the registry, or downstream.

## Source and rights

- **Source:** official FAO WaPOR v3 BigTIFF COGs in FAO's public GCS bucket `fao-gismgr-wapor-3-data`.
  - Months are resolved through the GISMGR catalog API (workspace `WAPOR-3`, mapset `L1-NPP-M`).
  - There are 107 listed rasters; the 105 whose catalog `created` date is at least 60 days before 2026-12-20 are pinned.
  - 2026-10 and 2026-11 are excluded because FAO is still revising them.
- **Pins per object:** Content-Length, the GCS `x-goog-hash` md5, the generation, the IFD-6 offset (2459632 in every file), the sha256 of the IFD-6 tile table, and the prefix length.
- **Download:** HTTP range GETs of `[0, prefix_bytes)` only, 3,700,055 to 4,397,974 bytes per month.
  - Total 427,548,608 bytes, against about 457 GB of full objects.
  - This works because the GDAL COG layout (`IFDS_BEFORE_DATA`, smallest overview first) puts the IFD chain, the tile tables and the tiles of IFDs 9 to 6 at the head of each file.
- **Licence:** CC BY 4.0.
  - FAO Data Catalog (CKAN) record `bf0ced30-742b-43a6-8756-6b21f6f78788`: `license_id` CC-BY-4.0, `license_url` https://creativecommons.org/licenses/by/4.0/. The ISO constraint text reads "This work is made available under the Creative Commons Attribution 4.0 International licence (CC-BY-4.0)".
  - A stray `resourceConstraints.license_id` "CC BY-SA 4.0" inside the embedded ISO body is documented. Either licence is permissive.
  - FAO's database terms of use add prohibited-use clauses: no misrepresentation, no implied endorsement, no use for promoting a commercial enterprise, no de-anonymization. These are documented in the manifest and README.
- **Safety:** anonymous public access, no credentials, no personal data.

## Shape and conversion

- Each upstream month is a 122880x61440 Int32 BigTIFF (300 m, 3.4 to 5.9 GB compressed, about 30 GB raw). That is far beyond the cap.
- Each sample is therefore the file's own reduced-resolution overview IFD 6:
  - 1920x960, about 0.1875°, NewSubfileType 1;
  - LZW, predictor 1, SampleFormat 2, 32-bit, 256x256 tiles, GDAL_NODATA -9999.
- The recipe LZW-decodes the 32 tiles and crops the right and bottom edge padding. It writes row-major little-endian int32, north row first.
- There is no rescaling, no resampling by the recipe, no masking and no nodata remap.
- **Overview provenance:** the overview is FAO/GDAL's **AVERAGE** pyramid of the 300 m codes, as stated by the mapset's `overviewsResamplingAlgorithm` and confirmed on the bytes (see Judge checks).
  - It is a publisher-made data object in the same unit and type. It is not the 300 m product.
  - This matches the corpus convention that publisher-side regridding stays `native_numeric` (for example the cmip6_gfdl_cm4 gr2 grid). The representation notes state the AVERAGE provenance explicitly.

## Accepted output

- One primary series: `npp_m_ov6_i32`, int, 32-bit, little-endian.
- 105 samples, each 960x1920 = 1,843,200 values (7,372,800 bytes).
- Total: 193,536,000 values, 774,144,000 bytes.
- Valid codes run from 0 to 286,396; the per-month maximum is 181,083 to 286,396.
  - 14.3% to 42.3% of valid pixels exceed 65535.
  - 8.5% to 36.2% of valid pixels are exactly 0 (deserts, ice, boreal winter).
  - Each month has 89,566 to 157,439 distinct valid codes.
- Nodata is 1,386,929 to 1,387,018 of 1,843,200 pixels (75.246% to 75.251%), in 6 mask variants. 1,386,971 pixels is the count in 67 months. This is below the 80% one-value guard.
- Strict v2 verdict is **STRONG**.
  - Nearest family: `noaa_psl_cpc_conus_unified_daily_precip_f32`, fdist 0.906, d_bf 0.153, c_top3 0.260.
  - best_bf 7.63 (top operation `zl.tokenize_numeric_sorted`); transformer gap -4.89%; sampled mode share 0.663.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` gives PASS with no warnings: 193,536,000 values, 774,144,000 bytes, 105 samples, median 1,843,200 values.
- **verify.sh:** I ran it myself and it passed (`verify_ok samples=105 total_bytes=774144000`).
  - It re-checks the rights JSON offline and the sha256 receipts of every prefix.
  - Its independent BigTIFF walker and prefix/suffix-table LZW decoder, which does not import the build module, re-derive all 105 samples byte-identically.
- **build.sh** reads only local prefixes.
- **Download log:** the current `download.sh` ran in full (fetched 105, cached 0; rights_ok; listing_ok 107 listed / 105 pinned).
- **Bytes (struct/array over 5 months, plus the global mean of all 105):**
  - No negative values other than -9999.
  - Byte 3 of every valid value is 0 and byte 2 runs 0 to 3. The values need about 18 bits, so native Int32 is honest, not hollow.
  - Latitude bands show the correct seasonal swing by hemisphere. The 67.5-90N band averages 0 gC/m² in January and 15 in July, and the southern mid-latitudes peak in January.
  - The global mean seasonal cycle repeats every year (about 20 in February, 54-60 in July). There is no step at the 2023-08/2023-09 upload-batch boundary: 2023-09 is 30.1 against 31.4 for 2020-09.
  - 2025-10 to 2026-09 runs about 8-12% higher than earlier years for the same months, in the same unit and scale.
  - No near-duplicates: 0.11-1.37% of non-zero valid pixels match the previous month exactly, and 0.16-1.00% match the same month a year earlier.
- **AVERAGE confirmed:** I decoded IFD 7 (960x480) of 2020-07. It is within 1 of the 2x2 mean of IFD 6 in 110,040 of 110,040 fully valid blocks, and only 9% of pixels equal one of the four source pixels. So these are spatial means, not a decimation.
- **Rights:** a live CKAN `package_show` gives CC-BY-4.0 and the CC BY 4.0 URL for this exact record. I read the FAO database terms page myself. Its 'other purposes' clause is scoped by the grant to access, copy, adapt and re-disseminate under CC BY 4.0, consistent with the accepted `dataverse_fao_glw4_2015_livestock_heads_f32`.
- **Novelty:** `novelty.py` crashed with "Invalid IPv6 URL" on a malformed URL in some other recipe (a tooling bug worth fixing). I ran an equivalent copy from /tmp that tolerates the error.
  - It found self-matches only, with no registry or downstream hits.
  - `--type`, `--instrument` and `--archive` return 0.
  - There are no NPP or GPP manifests in `datasets/` and no NPP/GPP/FAO entries in the downstream 32-bit or le-u32 lists.

## Caveats

- **Overview, not full resolution:** each sample is smoother than the 300 m product.
- **Fragile pins:** FAO re-uploads (2018-01 to 2023-08 on 2026-12-11; NRT months revised for months afterwards) will break the md5 pins. `discover.sh` must then be re-run, and the output will change.
- **Licence summary:** the README's summary of the FAO terms omits the boilerplate de-anonymization and 'expressly provided herein' clause. This does not change the rights conclusion.
