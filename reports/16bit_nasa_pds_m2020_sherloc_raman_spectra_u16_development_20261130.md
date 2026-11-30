# Mars 2020 SHERLOC ERA raw Raman/fluorescence spectra uint16 development

## Outcome

Accepted `nasa_pds_m2020_sherloc_raman_spectra_u16`. These are raw deep-UV (248.6 nm) Raman and fluorescence CCD spectra measured on Mars by the SHERLOC spectrometer on the Perseverance rover. They are emitted as native 16-bit counts, one series per CCD readout region.

This is the corpus's first SHERLOC and first Raman/fluorescence material. It is not a new modality: raw CCD spectrometer counts already exist at 16 bits as `nasa_pds_msl_chemcam_libs_edr_spectra_u16` (LIBS) and the OOI ACS spectral counts. The novelty kind is therefore `new_source`. The zlsim breadth gate rated it OK; ChemCam is not the nearest family for any series.

## Source and rights

- Bundle: `urn:nasa:pds:mars2020_sherloc`, collection `data_raw`, PDS Geosciences Node (<https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_sherloc/data_raw/>)
- Citation: Beegle, L. (2021), Mars 2020 SHERLOC Bundle, NASA PDS, doi:10.17189/1522643
- Selection basis: bundle MD5 manifest `urn-nasa-pds-mars2020_sherloc.md5` (2026-08-11, 8,524,971 bytes). It lists 696 data_raw ERA products over 155 sols.
- Pinned plan: `sources.tsv`, sha256 `a0311d54249ec52f1f715db70d57718b2f069c0c95553fa1d4802be4bb262c6b`. Each entry pins URL, size and bundle MD5 for the CSV and its label, plus each region's record count and byte offset.
- Download: 351,879,597 CSV bytes + 23,616,627 label bytes = 375,496,224 bytes, all checked against size and MD5.
- Rights: NASA SMD science information policy ("information produced from SMD-funded scientific research activities be made publicly available"). The bundle is public and anonymous, with no stated restriction and no explicit CC or PD text. This is the same basis as the accepted ChemCam, PIXL, SuperCam and Mastcam-Z PDS recipes. The data contain no personal information.

## Shape and conversion

Product type: the bundle User's Guide defines **ERA** as "Full resolution active spectra in science mode" and **ERB** as the background (dark) frame. ERP is processed onboard, and ECA/ECB are the calibration-mode pair. Only ERA is used. ERB, ERP, ECA/ECB, the six ERA2 variants and all state-of-health and engineering products are excluded.

An ERA product is a multi-section CRLF CSV. State-of-health tables come first, then `ACTIVE_SPECTRA_REGION_1/2/3:`. Each region table is a channel-header line followed by one line of 2148 ASCII integers per laser point. The detached PDS4 label declares each region as a `Table_Delimited` with `records` and a 2148-repetition `ASCII_Integer` group; four early labels list the 2148 fields explicitly instead.

Each region table of each product is one sample: a row-major little-endian uint16 `[laser_point, 2148]` matrix. The stored integers are kept unchanged, with no dark subtraction, calibration, cropping, or merging across products. The few leading masked channels that read 0 are kept. Regions are separate series because their row binning differs: region 1 sums 24 (or 15) rows, while regions 2 and 3 sum 212 (or 214).

Selection: products above 10,000,000 CSV bytes are excluded. These are 103 detail maps of 10-38 MB, mostly 1296 points, and would dominate the family and exceed the size budget. From each of the 153 sols that still have a candidate, the middle product in file-name order is taken.

## Accepted output

- Products: 153, one per sol, sols 11-1855
- Series: `sherloc_era_region1_counts_u16`, `sherloc_era_region2_counts_u16`, `sherloc_era_region3_counts_u16`
- Samples: 3 x 153 = 459, none dropped by the quality policy (zero records or fewer than 64 distinct values)
- Laser points per region: 10,305. Points per product: 1 (10 products), 6 (3), 25 (18), 33-36 (8), 50 (41), 100 (72), 300 (1)
- Primary values: 66,405,420 (22,135,140 per series)
- Primary bytes: 132,810,840 (44,270,280 per series)
- Median sample: 107,400 values (50 points); minimum 2,148 values; maximum 644,400 values
- Value ranges: R1 0-64,245, R2 0-64,299, R3 0-64,303. No value reaches 65535.
- Zero fraction: R1 0.108%, R2 0.492%, R3 0.465%, almost entirely from 2-7 leading masked channels
- Acquisition settings in the selection: shots per spectrum from 10 to 900 (900 in 74 products, 500 in 49); two region configurations (67/24/212/212 in 120 products, 72/15/214/214 in 33)

## Judge checks

- `python3 tools/autocollect/gate.py staging/nasa_pds_m2020_sherloc_raman_spectra_u16`: PASS, no warnings.
- `bash staging/.../verify.sh`: `verify_ok samples=459 bytes=132810840`. The verifier is independent of the build code: it walks every line, cross-checks the label by regex, and byte-compares every sample. `build.sh` and `verify.sh` make no network calls, and `sources.tsv` matches its pinned sha256.
- Independent decode: with `struct.unpack('<…H')`, I decoded 6 random samples across all three regions and compared them with my own split of the CSV text on CRLF. All matched exactly, and each table is followed by the next section header or EOF.
- Byte character: each spectrum is a fixed per-channel CCD pattern (dark current and hot pixels, e.g. ch1022 at about 60k in ordinal 100 R2, stable across points) plus the laser Raman/fluorescence signal. That signal varies point to point within a raster and differs in spectral envelope between R2 and R3. R2 and R3 are not duplicates: under 2% of values are equal and their difference has a large spread. 0.8% of values are at or above 60,000 and none are at 65535. Distinct values per sample: median 6k (R1) to 18k (R2/R3).
- Product semantics: I extracted text from `document/sherloc_user_guide.pdf` and confirmed the ERA/ERB/ERP definitions quoted above.
- Rights: I fetched the NASA SMD policy page. It carries the same basis and no restrictions, matching the accepted NASA PDS precedent.
- Novelty: `novelty.py --url` found only same-host matches with other instruments. The SHERLOC, Raman and deep-UV terms matched nothing in recipes, the registry or downstream, and `--type/--instrument/--archive` returned 0. zlsim (driver): OK; nearest distances 0.0706 (R1 to circor PCG), 0.093 (R2 to smithsonian gltf indices), 0.0907 (R3 to susy axial MET).
- Minor note, not blocking: `representation_notes` says values were "observed up to ~61,500", but the realized maximum is 64,303. The selection is biased toward smaller scans because maps above 10 MB are excluded; this is a documented sampling choice, and neighbouring laser points within a raster are strongly correlated, as raw raster spectra are.
