# NEXRAD Level-II KHGX ZDR uint16 development

## Outcome

Accepted `unidata_nexrad_level2_khgx_beryl_zdr_u16`: native 16-bit dual-polarization differential reflectivity (ZDR) moment codes from the WSR-88D at League City, TX (KHGX). There is one sample per complete VCP 212 volume scan during Hurricane Beryl's landfall and passage on 2024-07-08.

This is the corpus's first Level-II base-data family and its first polarimetric radar moment at any width. Existing NEXRAD-derived families are different products:
- `noaa_nexrad_level3_nids_radials_u8`: Level-III N0Q reflectivity bins
- `sevir_vil_storm_events_u8`: a VIL mosaic

The 8-bit RHOHV attempt from the same archive (`unidata_nexrad_level2_ktbw_milton_rhohv_u8`) was rejected as zlsim-equivalent to SEVIR VIL. This 16-bit ZDR lattice measured OK.

It also fulfils the retry condition of the blocked `noaa_nexrad_level2_moments_i16`, which hit an S3 ListBucket 403 on the deprecated bucket. The Unidata bucket lists anonymously, and the keys are pinned in `volumes.tsv`.

## Source and rights

- Bucket: `https://unidata-nexrad-level2.s3.amazonaws.com/`, the Unidata-managed NOAA NODD Level-II archive with anonymous ListObjectsV2 and GET.
- Selection: prefix `2024/07/08/KHGX/` has 65 VCP 212 V06 volumes between 08:47:42 and 16:01:39 UTC; every second one is taken, so 33 volumes about 14 min apart.
- Download: 682,018,869 bytes. Each key is pinned by exact size and S3 multipart ETag (8 MiB parts, recomputed locally). Each file is also checked for the AR2V0006/KHGX header and VCP 212 in the metadata record.
- License: the AWS Open Data Registry `noaa-nexrad.yaml` lists `arn:aws:s3:::unidata-nexrad-level2` under the statement "NOAA data disseminated through NODD are open to the public and can be used as desired". NOAA requests attribution and forbids implying endorsement.
- Citation: NOAA NWS ROC (1991), NEXRAD Level 2 Base Data, doi:10.7289/V5W9574V.

## Shape and conversion

Each natural record is one Archive-II volume scan. `scripts/build_zdr.py` (pure stdlib) works as follows:
1. Skip the 24-byte volume header and bzip2-decode each LDM record.
2. Walk the messages: Message 31 advances by its halfword size, other messages by the fixed 2432-byte frame.
3. Follow the M31 data block pointers to the `DZDR` generic moment block only.
4. Require word size 16, SCALE 32.0 and OFFSET 418.0 in every radial; the build aborts otherwise.
5. Append the big-endian gate words at each radial's native gate count, in file order, and write them as little-endian uint16.

Radials without ZDR (the Doppler halves of split low cuts) are skipped, not padded. Nothing is rescaled.

Physical value: `ZDR_dB = (code − 418) / 32` for codes ≥ 2. Code 0 means below SNR threshold and code 1 means range folded; both are the radar's native in-band flags and are kept.

Every volume has 12,600 radials, of which 8,280 carry ZDR, in 17 cuts:
- 0.5° split surveillance halves plus three SAILS/MESO-SAILS 0.5° re-scans
- 0.9° and 1.3° split cuts
- single cuts from 1.8° to 19.5°

Gate counts run from 1192 down to 244, at 250 m spacing from 2.125 km, for 8,030,880 gates per volume. In 5 of the 33 volumes (10:36, 10:48, 11:00, 14:26, 15:07) one SAILS re-scan sits earlier in the cut order. The set of cuts, the counts and the coding are unchanged.

## Accepted output

- Primary samples: 33 (one per volume)
- Primary values: 265,019,040 uint16
- Primary bytes: 530,038,080
- Sample size: 8,030,880 values (16,061,760 bytes) for every sample
- Code 0 (below threshold): 43.83% overall; code 1 (range folded): 0.79%
- Per-volume valid share: 0.450 (16:01:39) to 0.603 (11:13:53). The README's 0.583 maximum is a descriptive slip.
- Valid code range: 2..1058 (−13.0..+20.0 dB) in every volume, with 952–1059 distinct codes per volume
- Aggregate decoded SHA-256, samples concatenated in index order: `c062a440f9fb0d02f352db5a1abb07d325dafef768c92f26b24df4e92646e09f`
- zlsim: OK, not redundant. Own compressor ratio is 4.37. The nearest feature neighbor is `openalex_source_h_index_u16` (distance 0.082, loss 0.053). TCIA CT, Gamma Plan RT dose and Sentinel-2 L2A u16 compress it with loss of about 0.005, but they sit at feature distance 0.100–0.124.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** ran `verify.sh` myself (89 s). The independent decoder re-derived all 33 samples byte-exactly, and the index sha256, code 0/1 counts, code range and manifest totals all match. `build.sh` uses only local files.
- **Values:** inspected 5 samples across the day with stdlib `array`/`struct`.
  - Median ZDR is 0.3–0.5 dB and p99 is 2.8–3.8 dB, rising to 10.8 dB as the core leaves. Both fit tropical rain.
  - 99.0–99.9% of valid codes are above 255, so the 16-bit width is native and used.
  - The code-0 share per cut is 35–57% and is spatially explained (no echo beyond the rain shield and above echo top), not padding.
- **Near-duplicates:** consecutive and distant volume pairs share only 1.7–2.8% of identical non-zero gates at the same position, and zlib gains 0.0% from compressing two volumes together.
- **Decoder offsets:** checked against ICD 2620002 (M31 header and generic data moment block). Every LDM record is consumed exactly.
- **Rights:** opened `noaa-nexrad.yaml` myself; it names the exact bucket. No credentials in any script.
- **Novelty:** ran `novelty.py` on the URLs, the terms (nexrad, level2, zdr, differential reflectivity, polarimetric, wsr-88d, archive-ii, dual-pol), `--vocabulary`, and `--type weather_radar_polarimetric --instrument nexrad_wsr88d --archive unidata_nexrad_level2`. There are no Level-II or polarimetric families locally or downstream, and the type and archive have 0 members.
- **Caveat:** single radar, single event day. Diversity comes from 7 hours of an evolving landfalling hurricane, not from multiple sites.
