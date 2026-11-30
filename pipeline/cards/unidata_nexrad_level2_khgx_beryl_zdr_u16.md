# NOAA NEXRAD WSR-88D Level-II Dual-Pol Differential Reflectivity (ZDR) 16-bit Moment Codes, KHGX During Hurricane Beryl (2024-07-08), Native UInt16

- Candidate id: `unidata_nexrad_level2_khgx_beryl_zdr_u16`
- Width: uint16
- Quantity: ZDR moment codes from Message 31 ZDR data blocks (word size 16; codes 2..1058, 0 = below threshold, 1 = range folded) per gate along each radial of the dual-pol cuts
- Source: https://registry.opendata.aws/noaa-nexrad/
- Resources: https://unidata-nexrad-level2.s3.amazonaws.com/?list-type=2&prefix=2024/07/08/KHGX/, https://unidata-nexrad-level2.s3.amazonaws.com/2024/07/08/KHGX/KHGX20240708_090125_V06
- License: NOAA NODD open data
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-nexrad.yaml
- License quote: NOAA data disseminated through NODD are open to the public and can be used as desired.
- Natural record: One KHGX Archive-II V06 volume: the ZDR gate arrays of all radials in file order, about 8.03 M gates (16 MB)
- Estimated samples: 24
- Estimated primary values: 192,000,000
- Estimated download bytes: 470,000,000
- Estimated primary bytes: 385,000,000
- Decode path: curl the V06 object (~19.5 MB). Skip the 24-byte header, then loop over LDM records (BE int32 size, bzip2) and decompress with stdlib bz2. In message type 31 read the block pointers and take the ZDR block: gate count at offset 8, word size at offset 19 (must be 16), then BE uint16 gates. Verified on KTLX 2024-05-20 and KHGX 2024-07-08.
- Novelty kind: new_quantity
- Measurement type: weather_radar_polarimetric
- Instrument line: NEXRAD WSR-88D S-band dual-pol radar (KHGX)
- Archive collection: unidata_nexrad_level2
- Novelty evidence: No URL matches. Existing NEXRAD material: Level-III N0Q u8, SEVIR VIL u8 and a rejected RHOHV u8 candidate; no ZDR at any width. Staging noaa_nexrad_level2_moments_i16 is blocked with retry_condition 'use NCEI HTTP listing or keys file'. The unidata bucket now lists anonymously, which meets it. Type weather_radar_polarimetric has 0 members.
- Homogeneity: One radar, one event day, one moment and one 16-bit code lattice. Drop any volume whose ZDR word size is not 16. Do not mix in PHI or the 8-bit moments.
- Risks: About 46% of gates are code 0/1 in the hurricane volume (74% in a non-hurricane one), so the sample is dominated by one value; justify it as native below-threshold coding. The 8-bit RHOHV codes from this archive were rejected as zlsim-equivalent to SEVIR VIL, and ZDR could likewise sit near dwd_radolan_rw_precip_words_u16. About 20% of decompressed bytes are kept.
- Probe evidence: Listing: V06 volumes of 19.4-19.9 MB every ~7 min. KHGX 09:01 volume: 12,600 radials; ZDR word size 16, 8,030,880 gates, 4,369,610 valid, codes 2..1058, 99.9% of valid codes above 255. PHI 16-bit (max 1022); other moments 8-bit.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_16bit/scout.20261129_212806_172130.jsonl`).
