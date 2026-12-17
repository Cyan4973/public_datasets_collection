# MESSENGER EPPS/FIPS PHA ion time-of-flight uint16 development

## Outcome

Accepted `nasa_pds_messenger_fips_pha_ion_tof_u16`. It holds the raw time-of-flight (TOF) channel code of every ion event that the MESSENGER Fast Imaging Plasma Spectrometer (FIPS, part of EPPS) put through pulse-height analysis in Mercury orbit. One sample is one daily PDS3 EDR table.

This is the first space-plasma ion TOF family in the corpus at any width. MESSENGER is already covered by the NS event pulse heights, GRS HPGe spectra, MASCS VIRS spectra and MAG EDR counts recipes. FIPS is a different instrument and data set, and it measures a different quantity: ion flight time between the carbon-foil start signal and the MCP stop signal after E/q selection, not deposited energy or field. The modality (per-event detector code streams) already exists through CRaTER PHA and the NS pulse heights, so the novelty is `new_quantity`.

## Source and rights

- Source: NASA PDS PPI Node, data set `MESS-E/V/H/SW-EPPS-2-FIPS-RAWDATA-V2.0`, files `DATA/FIPS_PHA/<year>/<ddd_ddd_MON>/FIPP_PyyyydddEDR_V1.DAT` plus their detached `.LBL` labels, and the row structure `LABEL/FIPS_PHA.FMT` (MD5 `ff97b204eb2e716ba93438ec38954104`).
- Pinning: `sources.tsv` (sha256 `abe3b0fb511562d5c4081c633e2c89993aaead32ff91c2964e58372813f6de7e`) records URL, byte size (ROWS×38), the `CHECKSUM.TXT` MD5, row count and mission phase for every file.
- Download: 124 DAT and 124 LBL files plus the FMT, 1,668,952,520 bytes, anonymous HTTPS, resumable curl.
- Rights: NASA SMD Science Information Policy ("information produced from SMD-funded scientific research activities be made publicly available"; "Mission data are released as soon as possible"). There is no explicit CC/PD text. This is the same basis as the accepted `nasa_pds_messenger_ns_event_pulse_heights_u16`, `nasa_pds_messenger_grs_hpge_gamma_spectra_u16` and `nasa_pds_lro_crater_pha_events_u16`.

## Shape and conversion

- Population: every daily FIPS PHA product from 2011 DOY 084 (first product after orbit insertion) to 2015 DOY 120, which is 1,484 products.
- Stubs listed below 100 KiB are dropped (3), leaving 1,481. Every 12th is kept, starting with the first: 124 days, all labelled MERCURY ORBIT through MERCURY ORBIT YEAR 5.
- Row format: fixed 38-byte big-endian rows with 10 MSB-unsigned columns. TIME_OF_FLIGHT is column 7 (START_BYTE 23, 4 bytes).
- Conversion: read TOF as `>I` at offset 22 and assert it is ≤2047 (any larger value, including the 9999 NA sentinel used by other columns, is fatal). Write little-endian uint16 in file order. Nothing is filtered or remapped.
- Excluded columns: STEP_NUM, FIPS_SCANTYPE, PRIORITY_DECIMATION, X/Y, the WEDGE/STRIP/ZIGZAG anode columns (mostly 9999) and MET. Scan-type counts, the MET range and the share above 255 go to the index as per-sample metadata only.
- Event classes: the stream holds both PHA classes. Proton PHAs (scan types 8–15) sit at TOF 46–95 and heavy-ion PHAs (scan types 0–7) at 114–2047, on one channel scale, grouped per accumulation as the instrument telemetered them.

## Accepted output

- Primary series: `fips_pha_time_of_flight_u16` (native_numeric, uint16 LE)
- Samples: 124 (one per daily EDR)
- Values: 43,913,518
- Bytes: 87,827,036
- Sample size: minimum 47,882, median 289,437, maximum 1,995,565 values
- Range 46..2047, 1,986 distinct codes. Quantiles p1/p10/p50/p90/p99 = 50/65/75/223/1682.
- Share above 255: 8.98% overall, 1.3%..69.8% per sample (median 3.7%)
- Event classes: proton 34,989,109; heavy ion 8,924,409 (20.3%)
- Scan-type totals: 0: 2,163,142; 2: 6,454,135; 6: 101,381; 7: 205,751; 8: 11,597,477; 10: 22,001,244; 14: 406,264; 15: 984,124
- Strict v2: OK. Nearest is `local:google_hdrplus_pixel_raw_bayer_cfa_u16` (fdist 0.1774, d_bf 14.7%, c_top3 14.8%). best_bf 2.84 (top op `zl.range_pack`), gap_pct -0.5.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself: verify=ok, with byte-exact independent strided re-derivation and MD5, label, FMT, index, totals, degeneracy and duplicate checks.
- **Local-only build:** `build.sh` reads only `.data/downloads`. The sources.tsv sha256 matches the pin. The download log shows 249 files fetched and the post-download check passed.
- **Bytes match the source:** I decoded the raw rows of 7 samples (2011–2015) with my own `struct` layout. The emitted samples equal the raw TIME_OF_FLIGHT column exactly.
- **Whole-corpus histograms:**
  - The class gap at 96–113 holds 2 events.
  - Mode is 75 at 9%; the largest per-sample top-value fraction is 0.194.
  - Per-sample distinct values are at least 1,479.
  - MET never steps backwards.
  - 2047 is reached (1,277 events).
- **Physical coherence:** median proton TOF rises smoothly from 50 to 77 with E/q step. Median heavy-ion TOF is about 180–240 at mid steps and about 1,000–1,200 at high steps, on the same channel scale. One quantity, unit and generation process, so the classes stay together.
  - Splitting would break the native stream and leave a ~7-bit proton half in u16.
  - The heavy-ion-only first day (2011-03-26) is a natural composition difference, not a different regime.
- **Width:** a genuine 11-bit code in a 4-byte source field, narrowed losslessly to u16. Not hollow, not widened.
- **Novelty:**
  - `novelty.py --url` crashes on any URL (tool bug: 'Invalid IPv6 URL'), so I matched URLs by grep. No manifest references the EPPS/FIPS data set.
  - The term search hits only unrelated TOF families (atom-probe f32, SLR f64, LOLA i32, staging MLA f64).
  - The type, instrument and archive queries each return 0, and no downstream family matches.
- **Rights:** I opened the NASA SMD policy page and confirmed the quoted text. Scripts contain no credentials, and the data holds no personal information.
- **Volume:** 124 natural samples and 88 MB, near the ~100 MB downstream draw. The full population would reach about 1 GB, so the 12-day stride is a sensible bound. The 19:1 download-to-kept ratio is acceptable given the large absolute signal and the lack of a leaner per-event source.
