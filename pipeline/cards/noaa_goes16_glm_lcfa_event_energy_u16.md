# NOAA GOES-16 Geostationary Lightning Mapper (GLM) L2 LCFA Per-Event Optical Energy Packed Codes, Native UInt16

- Candidate id: `noaa_goes16_glm_lcfa_event_energy_u16`
- Width: uint16
- Quantity: GLM per-event radiant optical energy as packed unsigned 16-bit codes (event_energy, _Unsigned short with scale/offset), in file order
- Source: https://registry.opendata.aws/noaa-goes/
- Resources: https://noaa-goes16.s3.amazonaws.com/?list-type=2&prefix=GLM-L2-LCFA/2024/140/22/, https://noaa-goes16.s3.amazonaws.com/GLM-L2-LCFA/2024/140/22/OR_GLM-L2-LCFA_G16_s20241402200000_e20241402200200_c20241402200216.nc
- License: NOAA NODD open data
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-goes.yaml
- License quote: NOAA data disseminated through NODD are open to the public and can be used as desired.
- Natural record: One 20-second LCFA NetCDF4 file: its full event_energy vector (12,468 events in the probed file)
- Estimated samples: 1,440
- Estimated primary values: 17,000,000
- Estimated download bytes: 650,000,000
- Estimated primary bytes: 34,000,000
- Decode path: Read the HDF5 file with the accepted pure-stdlib reader datasets/noaa_cdr_oisst_v21_sst_i16/scripts/h5lite.py (links, dataset, chunk_index). event_energy is unfiltered 2-byte fixed-point; trim to the dataspace length and emit u16. Verified on the probed file.
- Novelty kind: new_quantity
- Measurement type: lightning_optical_events
- Instrument line: GOES-16 Geostationary Lightning Mapper
- Archive collection: noaa_nodd_goes16_glm
- Novelty evidence: No URL, registry, ledger or downstream matches for GLM/lightning; 'lightning' only matches unrelated plasma-wave u8 recipes. Type lightning_optical_events has 0 members.
- Homogeneity: One instrument, product and field with fixed packing. Take one contiguous active window (2024 DOY 140, 16-24 UTC). Exclude group/flash energies, lat/lon and other satellites.
- Risks: Poor extraction ratio: about 35 MB primary for about 650 MB downloaded, so the judge may call it thin. Small per-file samples (above the 1,000-value floor). Packing attributes must stay constant over the window.
- Probe evidence: Probed file 476 KB. event_energy: 12,468 u16 values, range 31..21630, 42% above 255, 1588 distinct.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_16bit/scout.20261129_212806_172130.jsonl`).
