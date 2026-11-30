# JMA Himawari-9 AHI Band 4 (0.86 um NIR, 1 km) Full-Disk L1b Raw Count Segments (HSD, 11-bit), Native UInt16

- Candidate id: `noaa_himawari9_ahi_b04_fldk_counts_u16`
- Width: uint16
- Quantity: AHI band-4 detector counts (11 valid bits in 16-bit storage; 65535 = outside scan, 65534 = error)
- Source: https://registry.opendata.aws/noaa-himawari/
- Resources: https://noaa-himawari9.s3.amazonaws.com/?list-type=2&prefix=AHI-L1b-FLDK/2024/06/21/0300/, https://noaa-himawari9.s3.amazonaws.com/AHI-L1b-FLDK/2024/06/21/0300/HS_H09_20240621_0300_B04_FLDK_R10_S0510.DAT.bz2
- License: JMA Himawari via NOAA NODD, free and open with attribution
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-himawari.yaml
- License quote: Himawari data is produced and managed by JMA. NOAA has rights to distribute this data freely and openly to the public.
- Natural record: One HSD segment file (FLDK R10, 1 of 10): 11000 x 1100 uint16 = 24.2 MB
- Estimated samples: 20
- Estimated primary values: 242,000,000
- Estimated download bytes: 190,000,000
- Estimated primary bytes: 484,000,000
- Decode path: Decompress the .DAT.bz2 with stdlib bz2 and walk the 11 HSD header blocks (u8 block number, u16 LE length). Block 2 gives 16 bits, 11000 columns, 1100 lines. The header is followed by LE uint16 counts. Verified on a 1.5 MB prefix of a B01 segment (counts 18..1839).
- Novelty kind: new_source
- Measurement type: sat_radiance_raster
- Instrument line: Himawari-9 Advanced Himawari Imager (AHI)
- Archive collection: noaa_nodd_himawari9
- Novelty evidence: novelty.py --url noaa-himawari9 --terms himawari AHI: no matches anywhere. sat_radiance_raster has GOES-18 ABI C13 IR BT codes and ASTER TIR; there are no reflected-solar geostationary counts.
- Homogeneity: One satellite, band, resolution and product. Timeslot 03:00 UTC on 2024-06-21 and 2024-12-21, all 10 segments each.
- Risks: AHI is a near-twin of GOES ABI, so it may be zlsim-close to goes18_abi_cmi_c13_fulldisk_bt_code_u16. Off-disk fill is about 21% overall (use S02-S09 to reduce it). 11-bit range. The user priorities discourage geostationary products of collected classes.
- Probe evidence: B04 R10 for 2024-06-21 03:00: 10 segments, 93.0 MB; 2024-12-21: 95.2 MB. Range GET returned 206. B01 prefix decode: 449,238 counts, 0.18% fill.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_16bit/scout.20261129_212806_172130.jsonl`).
