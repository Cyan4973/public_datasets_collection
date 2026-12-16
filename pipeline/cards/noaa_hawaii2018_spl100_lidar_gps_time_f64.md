# 2018-2020 NOAA/USGS Big Island Hawaii Lidar (Digital Coast 9635), Leica SPL100 Single-Photon Airborne Lidar: Native Per-Point Adjusted-Standard GPS Time, LAS 1.4 PDRF 6 COPC, Float64

- Candidate id: `noaa_hawaii2018_spl100_lidar_gps_time_f64`
- Width: float64
- Quantity: Per-point adjusted-standard GPS time (s) of single-photon lidar returns. The SPL100 fires 100 beamlets per 50 kHz laser pulse, so many points share one bit-identical timestamp and pulses sit on a ~20 us lattice. That gives heavy runs of repeated f64 values with 1-2 returns per point, unlike linear-mode or bathymetric lidar time streams.
- Source: https://www.fisheries.noaa.gov/inport/item/68082
- Resources: https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/laz/geoid12b/9635/, https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/laz/geoid12b/9635/20180130_5QJB830830.copc.laz, https://www.fisheries.noaa.gov/inportserve/waf/noaa/nos/ocm/dublin/xml/68082.xml, https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-coastal-lidar.yaml
- License: NOAA NODD open data / US Government work (Access Constraints: None); attribution requested
- License evidence: https://www.fisheries.noaa.gov/inport/item/68082
- License quote: InPort 68082: 'Access Constraints: None'. The use constraints are only no-warranty and temporal-change disclaimers. AWS registry noaa-coastal-lidar (the same basis the accepted noaa_shoals1000t_bluehillbay_topobathy_gps_time_f64 recipe cites): 'NOAA data disseminated through NODD are open to the public and can be used as desired ... NOAA requests attribution'.
- Natural record: One whole Digital Coast COPC tile (.copc.laz). All points' GPS time in stored COPC node order, as in the accepted SHOALS recipe. No sharding.
- Estimated samples: 20
- Estimated primary values: 44,000,000
- Estimated download bytes: 330,000,000
- Estimated primary bytes: 352,000,000
- Decode path: curl the pinned tiles from the public NOAA S3 bucket. Decode with tools/laz/laszip.py (COPC = compressor 3, variable chunks, PDRF 6 POINT14 v3, 30-byte records). Take f64 at record offset 22. Probe: patched the header's EVLR count to 0 on a 4 MB prefix, and laszip.decode_points then decoded 300,000 points from the first chunk cleanly.
- Novelty kind: new_content_same_modality
- Measurement type: laser_range
- Instrument line: Leica SPL100 single-photon airborne lidar (532 nm, 100 beamlets, 50 kHz), NOAA/USGS Hawaii Island 2018-2020, LAS 1.4 PDRF 6 COPC
- Archive collection: NOAA NODD noaa-nos-coastal-lidar-pds (Digital Coast), laz/geoid12b/9635
- Novelty evidence: novelty.py --url .../laz/geoid12b/9635/ only matches the same host (3 recipes on other Digital Coast projects: 8526 SHOALS, 10423, Potomac). There are no 9635, Hawaii, SPL100 or single-photon matches in recipes, registry, ledger or downstream. The 64-bit lidar GPS-time families are dc_lidar_2015_gps_time_f64 (linear-mode multi-return) and noaa_shoals1000t (2.5 kHz bathymetric). The SHOALS card was accepted as a distinct pulse regime, and usgs_3dep_lubbock2011 was screened out because it was only an epoch change. SPL is a genuinely different sensor physics: single-photon, 100-beamlet, 532 nm. Its byte statistics differ too: in the probe 93.5% of values equal the previous one and multiplicities are 12-19 per timestamp.
- Homogeneity: One project, one sensor (InPort lidar block: 'SPL 100', pulse rate 50.0 kHz, wavelength 532 nm, flown by Leica Geosystems 2018-01-30 to 2020-01-06), one field, one unit (adjusted-standard GPS seconds, ~2.0e8). The builder should take every tile from one acquisition-month prefix (e.g. 201803*). It should skip the stray 20110913_* tile (9 KB, a different epoch) and check that each tile shows the SPL signature: a ~2e-5 s pulse lattice and multiplicity >5.
- Risks: Tiles are big (mostly 60-120 MB, ~10M points). Pick about 20 whole tiles in the 10-30 MB compressed range, or fewer full tiles, so the output stays a few hundred MB. Coastal partial tiles may be water-heavy and sparser. The tile header says NOAA OCM 'datum_shift' reprocessing, which only shifts Z; GPS time is untouched. GPS time can still look like a sorted timestamp stream, but here it is the per-pulse firing time of the instrument, on the same footing as the two accepted lidar GPS-time families. Strict v2 could rate it close to dc_lidar if the run structure is diluted in deeper COPC nodes. The root node already shows strong runs.
- Probe evidence: S3 ListObjectsV2 on laz/geoid12b/9635/: about 8,630 .copc.laz tiles in the first 12 pages, ~803 GB total, size histogram dominated by 60-120 MB. Range GET of bytes 0-3999999 of 20180130_5QJB830830.copc.laz (70,656,235 B) returned 200. Header: LAS 1.4, PDRF 6, 9,928,047 points, record length 30, VLRs copc/laszip/projection. First 300k decoded GPS times: 201473278.62164426, ...6216643, ...6216843, ...6217041 x3, ...; equal-to-previous 0.935; 17,380 distinct; minimum positive step 1.979e-5 s; return numbers 1 (298,865) / 2 (1,135). InPort full record has the lidar block 'SPL 100', ldrpulsr 50.0, ldrwavel 532.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_64bit/scout.20261216_004226_809224.jsonl`).
