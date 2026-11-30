# LRO CRaTER Level-0 pulse-height event uint16 development

## Outcome

Accepted `nasa_pds_lro_crater_pha_events_u16`. Each sample holds per-event pulse-height analyser amplitudes from the six silicon detectors D1..D6 of the Lunar Reconnaissance Orbiter Cosmic Ray Telescope for the Effects of Radiation (CRaTER, flight unit serial 2), in lunar orbit.

The corpus already has detector pulse-height event families, but they are single-channel photon PHA streams: ROSAT PSPC-B and FUSE at 8 bits, and NICER PI at 16 bits. This recipe is a different kind of record, a six-channel charged-particle coincidence record from a silicon/tissue-equivalent-plastic telescope, and it comes from a new archive (NASA PDS PPI). Novelty is labelled `new_source`; the card's `new_modality` claim was an overclaim. zlsim gives the breadth verdict OK, with nearest family `downstream:ghcn_prcp` at distance 0.0916.

## Source and rights

- Collection: `LRO-L-CRAT-2-EDR-RAWDATA-V1.0`, NASA PDS PPI node (UCLA), <https://pds-ppi.igpp.ucla.edu/data/LRO-L-CRAT-2-EDR-RAWDATA-V1.0/>. Access is anonymous HTTPS with Range support.
- Products: `DATA/<YYYY>/<YYYYDDD>/CRAT_L0_PRI_<YYYYDDD>_V01.DAT`. There is one per UTC day, 18-54 MB each, and the 48 selected days total 1,861,142,076 bytes.
- Pins:
  - `days.tsv` pins each file's full size and MD5, taken from the volume `CHECKSUMS.TXT`.
  - `download.sh` requires HTTP 206 and a Content-Range total equal to the pinned size.
  - SHA256SUMS of the 48 prefixes: `54cc542dec920fa56f958c3c819a0ad566ff11034dae491726770b748c243d9c`.
- Format documents: `LABEL/CRAT_L0_PRI.FMT`, `CRAT_L0_HDR.FMT`, `LROHDR.FMT`, `DOCUMENT/MODE_CHANGES.TAB` (sha256 recorded in the manifest).
- Rights: NASA SMD Science Information Policy. SMD-funded information is to be made publicly available, and mission data are released unrestricted. The volume `AAREADME.TXT`, labels and FMT files contain no restriction. This is the same basis as the accepted `nasa_pds_lola_rdr_spot_radius_range_i32` (same spacecraft) and the NICER, ROSAT and FUSE NASA recipes.

## Shape and conversion

- **Day selection.** `select_days.py` takes the 6,273 labeled V01 day products and drops every UTC day touched by a non-nominal state in `MODE_CHANGES.TAB`:
  - power off/on, POST, LLD sweep, pulser sweep;
  - the 2010 HV-off anomaly;
  - elevated or extreme rate modes;
  - the 2012 LLD-72 periods.

  That leaves 6,019 eligible days. 48 of them are chosen evenly spaced by index, from 2009-242 to 2026-209.
- **Bounded subset.** Each sample is the first 5,000,000 bytes of its day product. That is one gap-free acquisition window starting 00:00:00 UTC, lasting 7,861-24,340 s depending on the solar-cycle-modulated event rate. Full days at this sample count would be about 2.5 GB of output, above the 1 GB cap. `bam_read_mapq_u8` sets the byte-range prefix precedent.
- **Decode.**
  - Skip the 64-byte LRO header (FILEID 200, FILENAME checked).
  - Walk the CCSDS packets; packet length is 7 + PACKETLENGTH.
  - Every complete packet must have APID 120, nominal flags, TESTFLAG 0, serial 2, zero reserved bits, length 12..444, a body that is a multiple of 9, and non-decreasing time.
  - Each 9-byte event is read as a 72-bit big-endian integer and split MSB-first into six 12-bit fields EVENTAMP1..6. The FMT gives START_BIT 1,13,…,61 with no padding bits.
  - Fields are widened losslessly to uint16 with no scaling, then written event-major `[N_events × 6]` little-endian.
  - Only the one packet cut by the range end is dropped.
- **Value distribution.** Zeros are genuine below-threshold readings in detectors that did not register a deposit; there is no fill value. Thick detectors D2/D4/D6 show the minimum-ionizing peak around 12-16 ADC and reach 4095 on every day. Thin detectors D1/D3/D5 sit near threshold, with means of about 1-2.
- **Outlier day.** 2024-286 (D2 mean 100, 3.3% of values > 255) follows the logged elevated-rate SEP episode of 2024-10-09/10. It was recorded in nominal mode and is kept as natural flux variation.

## Accepted output

- Primary series: `lro_crater_pha_d1_d6_u16` (uint16, little-endian, native_numeric)
- Samples: 48 (one per selected day)
- Events: 25,600,131 in 798,848 packets
- Primary values: 153,600,786
- Primary bytes: 307,201,572
- Minimum sample: 3,138,462 values
- Median sample: 3,201,642 values
- Maximum sample: 3,215,862 values
- Overall zero fraction: 0.567 (0.48-0.64 per day)
- Fraction of values > 255: 0.974%
- Download: 240,000,000 prefix bytes plus about 86 KB of documentation

## Judge checks

- `gate.py` PASS with no warnings.
- `verify.sh` run by the judge: VERIFY OK. verify.py has its own packet walker and nibble decoder and compares every sample byte for byte.
- The SHA256SUMS.prefixes digest recomputed locally equals the pinned value.
- Build and verify scripts make no network calls, and no credentials appear anywhere in the recipe.
- Format: decoder bit positions checked against `CRAT_L0_PRI.FMT` and `CRAT_L0_HDR.FMT`.
- Independent decode: a bit-string decoder written by the judge matches the first three packets of five samples (2009-242, 2013-123, 2017-357, 2024-151, 2026-209).
- Per-detector histograms on those five samples: MIP peak in the thick detectors, near-threshold thin detectors, no all-zero events, 2,400-2,600 distinct values per sample.
- Time continuity, all 48 prefixes: the first packet is at file start (00:00 UTC), and no gap between packets exceeds 1 s. No sample is stitched.
- Mode log: the 2024-286 outlier was cross-checked against `MODE_CHANGES.TAB`; it follows the ELEV episode of 2024-10-09/10.
- Novelty (`novelty.py` URL/terms/type/instrument/archive/vocabulary): no prior PDS PPI or CRaTER material, locally or downstream. The closest families are single-channel photon PHA.
- Rights: opened the NASA SMD policy page and the volume `AAREADME.TXT` (no restriction text).
- Minor, non-blocking: verify does not repeat the build's check that packet times never decrease. The byte-exact re-decode covers every emitted value.
