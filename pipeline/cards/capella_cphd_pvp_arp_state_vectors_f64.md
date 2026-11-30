# Capella Space Open Data X-band Spotlight CPHD 1.0.1 Per-Vector Parameters: Per-Pulse Antenna Phase-Centre Positions and Velocities (TxPos/RcvPos, TxVel/RcvVel, ECEF), Native Float64

- Candidate id: `capella_cphd_pvp_arp_state_vectors_f64`
- Width: float64
- Quantity: Antenna phase-centre (ARP) position for each transmitted and received radar pulse, in ECEF metres (TxPos XYZ and RcvPos XYZ), plus the matching ARP velocity vectors in m/s (TxVel and RcvVel), as a second series in its own unit. These come from the CPHD per-vector-parameter (PVP) table, one 280-byte big-endian record per pulse. Pulses run at kHz rates across a 20-30 s spotlight dwell, about 235k-280k pulses per collect.
- Source: https://registry.opendata.aws/capella_opendata/
- Resources: https://capella-open-data.s3.us-west-2.amazonaws.com/stac/capella-open-data-by-product-type/capella-open-data-cphd/collection.json, https://capella-open-data.s3.amazonaws.com/data/2021/10/19/CAPELLA_C02_SP_CPHD_HH_20211019231458_20211019231521/CAPELLA_C02_SP_CPHD_HH_20211019231458_20211019231521.cphd, https://capella-open-data.s3.amazonaws.com/data/2023/8/24/CAPELLA_C10_SP_CPHD_HH_20230824044141_20230824044208/CAPELLA_C10_SP_CPHD_HH_20230824044141_20230824044208.cphd, https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/capella_opendata.yaml
- License: CC BY 4.0
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/capella_opendata.yaml
- License quote: License: | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) ... ARN: arn:aws:s3:::capella-open-data/data/ ... RequesterPays: False". The STAC CPHD collection.json also carries links rel=license href=https://creativecommons.org/licenses/by/4.0/ title 'CC BY 4.0'.
- Natural record: One Capella spotlight collect, i.e. one .cphd file. Its PVP block gives one sample per series: (a) interleaved TxPos+RcvPos XYZ per pulse; (b) interleaved TxVel+RcvVel XYZ per pulse. Pulse order is kept.
- Estimated samples: 14
- Estimated primary values: 44,000,000
- Estimated download bytes: 1,000,000,000
- Estimated primary bytes: 350,000,000
- Decode path: curl a 0-1023 range of each .cphd to get the KVL header (PVP_BLOCK_BYTE_OFFSET/SIZE, XML offsets). Parse the XML block with xml.etree to read NumBytesPVP (280), NumVectors and the PVP word offsets (TxTime 0, TxPos 1-3, TxVel 4-6, RcvTime 7, RcvPos 8-10, RcvVel 11-13, ...). curl only the PVP byte range, never the multi-GB signal block. Unpack with struct big-endian '>d' at the XML offsets and emit little-endian float64. Verified on 2000 records. Pick files from the STAC CPHD collection: SP, CPHD/1.0.1, HH, 2021-2023 (163 files, PVP blocks of 40-78 MB).
- Novelty kind: new_quantity
- Measurement type: sar_platform_pulse_geometry
- Instrument line: Capella Space X-band SAR smallsat constellation (C02-C10), spotlight mode, CPHD 1.0.1 per-vector parameters
- Archive collection: capella_open_data (AWS Open Data, s3://capella-open-data/data/)
- Novelty evidence: novelty.py --url https://capella-open-data.s3.amazonaws.com/ --terms capella cphd pvp returned no matches anywhere. --type sar_platform_pulse_geometry --archive capella_open_data returned 0 and 0. The only related corpus entry is umbra_spotlight_sicd_complex_slc_f32 (different archive, image-domain pixels, 32-bit). No CPHD or phase-history product exists in the corpus.
- Homogeneity: One regime: Capella spotlight (SP), CPHD 1.0.1 (2021-2023), HH, monostatic X-band, identical PVP layout (verified in 2021 and 2023 files). Positions (m) and velocities (m/s) go in separate series. Exclude SM/SS modes, CPHD 1.1.0 files and the PVP words that are constant within a collect.
- Risks: (1) Smooth ECEF positions might come out zlsim-close to comma2k19 ECEF poses or OLA xyz. The kHz sampling of an orbital track is a different regime, but this is unmeasured; the velocity series is the fallback. (2) Positions are interpolated from the orbit solution (computed per pulse), though native float64 at full mantissa. (3) About 1 GB of range transfer keeps about 350 MB. (4) Full bucket listing is very slow (it timed out); enumerate from the STAC CPHD collection (1175 items).
- Probe evidence: Range GET of the 2021-10-19 C02 CPHD returned 206 with header 'CPHD/1.0.1, PVP_BLOCK_SIZE := 66004120, PVP_BLOCK_BYTE_OFFSET := 12352'. The XML gave NumVectors 235729, NumBytesPVP 280, CI4 signal. 2000 PVP records decoded to physically consistent positions (about 6.6e6 m), velocities (about 7.3 km/s) and times. Header probes of 40 SP files showed CPHD 1.0.1 through 2023 with PVP blocks of 40-78 MB. The STAC CPHD collection lists 1175 items. A one-byte -L range GET of a 2026 file returned 206.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_64bit/scout.20261129_231644_647385.jsonl`).
