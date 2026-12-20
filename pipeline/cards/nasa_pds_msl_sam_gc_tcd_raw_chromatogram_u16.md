# MSL Curiosity SAM (Sample Analysis at Mars) Gas Chromatograph Raw Level-0 Thermal-Conductivity-Detector Chromatograms (PDS MSL-M-SAM-2-RDR-L0-V1.0, gc__rawxxxx products): Low-Gain TCD Channel GC1 at 100 Hz, One GC Run (SAM Experiment) per Sample, Native 16-bit ADC Counts as UInt16

- Candidate id: `nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16`
- Width: uint16
- Quantity: Raw thermal-conductivity-detector (TCD) ADC output of the SAM gas chromatograph during each GC run on Mars: column 'GC1' (lowest-gain stage; GC2 and GC3 are the same signal at ~x10 and ~x100 gain and saturate at 65535, so they are redundant siblings and should be omitted). TIME and 'TCD OFFSET' are auxiliary.
- Source: https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/
- Resources: https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/collection_data_level0_inventory.csv, https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/eid25033/level0/sm25033f0088rdr0__spyr_gc__rawxxxx_2.tab, https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/eid25033/level0/sm25033f0088rdr0__spyr_gc__rawxxxx_2.lbl, https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/eid25622/level0/sm25622f2918rdr0__spyr_gc__rawxxxx_2.tab
- License: NASA PDS public data (LicenseRef-NASA-PDS; US Government work, no use restrictions)
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: It is Science Mission Directorate (SMD) policy, consistent with NASA and Federal policies, that information produced from SMD-funded scientific research activities be made publicly available. (Same basis as the accepted nasa_pds_msl_sam_tls_laser_scans_i16 recipe from this bundle.)
- Natural record: One SAM gc__rawxxxx Level-0 product = one complete GC run of one SAM experiment (EID), e.g. EID 25033 'Solid sample pyrolysis with GCMS', GC column 5 (MXT-CLP): 139,650 records, mostly 0.01 s cadence with some 0.1 s / 1 s segments; EID 25622 column 2 (MXT5): 178,251 records
- Estimated samples: 65
- Estimated primary values: 10,000,000
- Estimated download bytes: 460,000,000
- Estimated primary bytes: 20,000,000
- Decode path: Discover the 65 gc__rawxxxx products from collection_data_level0_inventory.csv (LIDs to eidNNNNN/level0/<product>_<ver>.tab; version suffix from the directory listing). Each .tab is fixed-length ASCII (RECORD_BYTES 46): header line 'TIME, GC1, GC2, GC3, "TCD OFFSET"' then CSV rows; parse GC1 as int and emit little-endian uint16 (range 0-40,910 in probe, never 65535). Pure stdlib (csv/split + struct).
- Novelty kind: new_modality
- Measurement type: gas_chromatograph_detector_signal
- Instrument line: MSL Curiosity SAM gas chromatograph (6 columns incl. MXT-CLP, MXT5) with thermal-conductivity detectors, 3-stage gain ADC
- Archive collection: nasa_pds_geosciences
- Novelty evidence: novelty.py (URL check via a wrapper that skips one malformed manifest URL; the stock --url crashes with 'Invalid IPv6 URL') and --terms msl_sam chromatograph tcd: the only same-path recipe is nasa_pds_msl_sam_tls_laser_scans_i16, which downloads the tls_* products (TLS laser absorption scans), not the gc__rawxxxx files. No chromatogram measurement type exists in the --vocabulary (closest are mass-spectrum types); --type gas_chromatograph_detector_signal: 0 families. No registry or ledger entries.
- Homogeneity: One instrument (SAM GC, TCD detectors), one unit (raw ADC counts), one gain stage (GC1 only). Runs differ by GC column (MXT-CLP, MXT5, etc.) and experiment type (pyrolysis spyr, derivatization sder, combustion csol). All are the same TCD measurement process, so they cohere as one GC-run family. Probe GC1: baseline ~270-470 counts with chromatographic and temperature-program excursions up to ~41k, zlib 2.88x, delta entropy 2.69 bits, 27% zero deltas.
- Risks: (1) Strict v2: the smooth, low-noise baseline might sit near other smooth 16-bit sensor series; chromatographic peaks and mixed cadence help but are untested. (2) Only 65 samples (the whole archived population), each ~140-180k values, about 10M values total. (3) Same PDS bundle and directory as the accepted SAM TLS recipe; different product files and quantity, but the judge may raise source overlap. (4) Mixed sampling cadence inside a run (0.01/0.1/1 s); keep record order verbatim and document it. (5) ASCII download (~6-8 MB per run, ~0.45 GB total) for ~20 MB kept; no leaner product exists (L1A gc__tcdoffx is the offset only).
- Probe evidence: 2026-12-20: L0 collection inventory lists 65 gc__rawxxxx products (EIDs 25033 to 25830, sols 88 to 4802). HEAD of eid25033 .tab: 200, 6,423,946 bytes; label read (SAM_GC_COLUMN_NUMBER 5, FILE_RECORDS 139651). Fetched that whole 6.4 MB file and computed GC1/GC2/GC3 stats: GC2/GC1 ~10.5, GC3/GC2 ~9.9, GC3 saturates 9,801 times, GC2 1,499 times, GC1 never. eid25622 .tab: 200, 8,199,546 bytes, column 2 MXT5, 178,251 records, same 5-column layout (range read).

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_005453_406340.jsonl`).
