# IMAP HIT (High-energy Ion Telescope, NASA IMAP at L1; NASA STP mission, IMAP Science Data Center, CC0) Level-2 Standard Intensity: 1-Minute Omnidirectional Differential Proton Intensity h_standard_intensity across 12 Energy Bins, a Zero-Inflated Low-Cardinality Count-to-Intensity Dictionary (about 175-445 distinct full-mantissa values per day, 17-41% exact zeros, 0% of nonzero values float32-exact, zlib about 7-11x), One UTC-Day L2 CDF per Sample (2026-02..2026-10), Native CDF_DOUBLE Float64

- Candidate id: `imap_hit_l2_standard_intensity_proton_f64`
- Width: float64
- Quantity: Differential proton intensity (particles / (cm^2 sr s MeV)) in 12 energy bins, 1-minute cadence; stored [epoch, energy] row-major order
- Source: https://api.imap-mission.com/query?instrument=hit&data_level=l2&descriptor=standard-intensity
- Resources: https://api.imap-mission.com/query?instrument=hit&data_level=l2&descriptor=standard-intensity, https://api.imap-mission.com/download/imap/hit/l2/2026/05/imap_hit_l2_standard-intensity_20260529_v001.0003.cdf, https://science.data.nasa.gov/about/license
- License: CC0-1.0 (NASA Science Data license for NASA-led mission data)
- License evidence: https://science.data.nasa.gov/about/license
- License quote: Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data.
- Natural record: One UTC-day IMAP HIT L2 standard-intensity CDF: the h_standard_intensity variable, 1440 one-minute records x 12 energy bins (some days have fewer records, e.g. 1260)
- Estimated samples: 273
- Estimated primary values: 4,600,000
- Estimated download bytes: 140,000,000
- Estimated primary bytes: 37,000,000
- Decode path: curl the SDC download URL (302 to a presigned S3 GET; HEAD gives 403, ranged or plain GET works). Take the highest minor version per start_date from the query JSON. Parse CDF v3 in pure stdlib: walk records from offset 8 (big-endian RecordSize int64, RecordType int32); find the zVDR named 'h_standard_intensity' (DataType 45 = CDF_DOUBLE, dims (12,)). Follow VXR entries to CVVR records (type 13), gzip-decompress each with stdlib gzip, and unpack the data as LITTLE-endian doubles (the files are IBMPC-encoded; reading them big-endian gives garbage, which I verified). Drop FILLVAL (-1e31) values if any are present (none seen on 3 probe days) and keep stored order.
- Novelty kind: new_source
- Measurement type: energetic_particle_flux
- Instrument line: IMAP HIT solid-state-detector telescope L2 standard intensity (1-min, 12 proton energy bins)
- Archive collection: imap_sdc
- Novelty evidence: No HIT L2 product exists in datasets/, staging/, the registry or the pipeline. The only HIT family is imap_hit_l1a_sectored_proton_counts_u16, which comes from a different product (sectored raw counts, counts-sectored L1A); this candidate uses the non-sectored standard-rates chain converted to intensity at L2. IMAP's accepted 64-bit families are MAG L1B field and CoDICE-Lo L1B singles rates, both from different instruments. novelty.py --url matches the host root only.
- Homogeneity: One quantity (proton differential intensity) from one instrument and one processing version (v001), with one fixed 12-bin energy table, kept in stored row-major [minute, energy] order. Other species (He3/He4/C/N/O/Ne/Na/Mg...) are excluded as statistically sibling series. Uncertainty columns are excluded because they derive from the same counts.
- Risks: Strict v2 may judge it near the accepted count-rate and flux f64 families: imap_codice_l1b_lo_start_a_singles_rate_f64 (a dictionary of about 300 distinct values per day, but no zeros), cdaweb_mms1_feeps_brst_electron_count_rate_f64 (60-95% zeros) and cdaweb_rbspa_rbspice_tofxe_proton_flux_f64. The HIT regime sits between them: 17-41% zeros, 12-bin interleave and very low cardinality. Volume is modest (about 37 MB of primary output, 273 days); quiet solar-wind days dominate, with SEP days adding cardinality. Minor versions differ per day, so pin by the latest version.
- Probe evidence: The query API lists 439 L2 standard-intensity files (273 unique days, 2026-02-01..2026-10-31, all v001). Ranged GET on 20260529 returned 206 (content-range bytes 0-0/520628). I decoded h_standard_intensity in full on 3 days. 2026-05-29: 17,280 values, 0 fill, 2,878 zeros, 445 distinct, zlib 6.9x, xz 10.3x. 2026-02-01: 15,120 values, 41.1% zeros, 175 distinct, nonzero float32-exact 0.0, zlib 11.0x. 2026-10-31: 17,280 values, 41.2% zeros, 230 distinct, nonzero float32-exact 0.0, zlib 10.1x. Files are about 450-520 KB.

Proposed by the autocollect scout on 2026-12-25 (transcript `.data/pipeline/logs/scout_64bit/scout.20261225_203100_729376.jsonl`).
