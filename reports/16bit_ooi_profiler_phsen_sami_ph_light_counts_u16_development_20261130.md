# OOI Cabled Array SAMI-pH (PHSEN-A) light-count uint16 development

## Outcome

Accepted `ooi_profiler_phsen_sami_ph_light_counts_u16`: native 12-bit photodiode light-intensity counts from the Sunburst Sensors SAMI-pH spectrophotometric seawater pH sensor (OOI PHSEN-A), stored as uint16.

The family is distinct from the accepted `ooi_ce04osps_optaa_acs_spectral_counts_u16`, which comes from the same archive. That recipe holds WET Labs AC-S hyperspectral absorption/attenuation counts over 84 wavelengths, with values in the thousands to tens of thousands. This recipe holds two fixed-wavelength (434/578 nm) reference and signal photodiode counts recorded across a meta-cresol-purple indicator injection and mixing time course: 4 blank cycles followed by 23 mixing cycles per measurement. zlsim measured breadth as OK. The nearest family is `ncei_itrdb_tree_ring_width_um_u16` at distance 0.1054, not the AC-S family.

Novelty kind: `new_quantity` (the card said `new_modality`, which overclaims). The modality of in-situ optical reference/signal detector counts at 16 bits already exists through AC-S; indicator-dye pH photometry is a new quantity.

## Source and rights

- Source: OOI Raw Data Archive, `https://rawdata.oceanobservatories.org/files/`, anonymous HTTPS.
- Instruments (every PHSEN-A on the Cabled Array shallow profilers and 200 m platforms): PHSENA101 (RS01SBPS/SF01A), PHSENA102 (RS01SBPS/PC01A), PHSENA106 (CE04OSPS/PC01B), PHSENA108 (CE04OSPS/SF01B), PHSENA301 (RS03AXPS/SF03A), PHSENA302 (RS03AXPS/PC03A).
- Files: 18,370 daily port-agent files (524,294,074 bytes), dated 2014-10-03..2026-10-31.
  - Each file is pinned in `sources.tsv` by size, ETag and Last-Modified.
  - download.sh requires the pinned ETag on every response, checks container integrity, and hashes every file (SHA-256) into `download_plan.tsv`.
  - build and verify re-check those hashes.
- License: OOI Data Use Policy 1102-00010 v2-00, section 4.1, plus User Terms 1102-00020 (NSF/OOI attribution).
  - Section 4.1 grants use "for any legal and non-prohibited purpose whatsoever ... to access, link to and use, create derivative works, publish, distribute, disseminate, transfer, or copy."
  - Policy PDF sha256: `52dc5db1709f3a264eec678fa8e71a107d3209b83f5ee7999ea1bf11d8b990d2` (155,027 bytes).
  - These are the same terms as the three accepted OOI recipes.

## Shape and conversion

- Natural record: one UTC-day port-agent file. This is the archive's file unit and the same convention as the accepted OOI AC-S, VEL3D and BOTPT recipes. No files are concatenated.
- Containers are handled in all three forms:
  - port-agent binary frames, with the XOR checksum checked on every frame and records reassembled across frames;
  - 2014-2017 `<OOI-TS>` text wrappers;
  - plain text with `<OOI-CMD>` echoes, including echoes logged in the middle of records.
- Records: '*' ID, LEN=E7, TYPE=0A, checksum = sum(bytes LEN..END_THERM) mod 256, following the OOI mi-instrument `PHSEN_SAMPLE_REGEX` and Sunburst `calc_crc`.
- Kept per record: the 16 reference (blank) words and 92 measurement words (big-endian, byte offsets 8..223), written little-endian in native order. Sample shape is [records, 27, 4] with channel order ref_434, sig_434, ref_578, sig_578.
- Dropped: start/end thermistor, reserved, battery and checksum words, and all non-0A records.
- Day eligibility (whole days only, never single records):
  - at least 12 valid records;
  - no word above 4095 (failed channels wrap to 65532-65535);
  - median indicator dip of at least 0.30 on both signal channels;
  - no constant channel.
  - Files whose container fails identically on two downloads are archive defects and are excluded (39 files, 0.2%).

## Accepted output

- Files pinned: 18,370
- Excluded: 3,748 no_indicator_response, 1,448 above_12bit, 113 thin_day, 39 container_error
- Primary samples: 13,022
  - per instrument: PHSENA101 1,653; PHSENA102 3,787; PHSENA106 1,504; PHSENA108 1,718; PHSENA301 1,806; PHSENA302 2,554
- Primary values: 36,692,244
- Primary bytes: 73,384,488
- Records per sample: min 12, p10 24, median 24, p90 33, max 44
- Sample size: min 1,296 values, median 2,592 values, max 4,752 values
- Value range: 0..4027; 3,979 distinct values; mode share 0.238%
- Aggregate decoded SHA-256 (samples concatenated in index order): `42d740c048a9f4a11a8b50baee9d82089df699b9b24fd97bd144e95d3fc67311`

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Reproducibility:** I ran `verify.sh` myself and got `verify_ok`. It is an independent deframer, scanner and eligibility implementation, and its byte equality and exclusion counts are identical to the build's. `build.sh` reads only local hashed downloads. No credentials appear in any script.
- **Third parser:** I wrote my own parser from the mi-instrument regex layout, with a simple deframer and OOI-TS/OOI-CMD stripping.
  - It matched 40/40 random samples and 60/60 random non-framed samples byte for byte.
  - My one initial mismatch was my own bug. That file has OOI-CMD echoes inside records; the build removes them correctly and the record checksum validates the reassembly.
- **Bytes:**
  - Reference channels are flat within about ±10 counts, as expected from LED output.
  - Signal channels are flat over the 4 blanks, dip to about 100-600 around mixing cycles 6-10, then recover, which is the expected indicator absorption curve.
  - The maximum is 4027, so there is no saturation and the 12-bit/uint16 width is honest.
  - Across all 339,743 records there are 0 duplicate records and 0 duplicate samples.
  - 164 samples (1.3%) are dim-LED days (PHSENA101 2015-07/08 and 2016). They keep the dip structure and are the same process at lower intensity.
  - 0.38% of records inside kept days lack a dip.
- **Threshold:** In the full-population histogram of the minimum signal-channel dip, 3,634 days sit at 0.00-0.05, about 120 days sit between 0.05 and 0.45, and the bulk sits at 0.5-0.9. The 0.30 cut falls in the trough.
- **Population and size window:** Listing probes show the low-coverage periods are real archive gaps. PHSENA108 has only 2020/08; PHSENA301 2022/09 holds 660-byte empty files. The 8K-100K window therefore drops only empty or flood files, and the recipe takes the whole population.
- **Rights:** I re-fetched the policy PDF (hash unchanged), extracted its text with stdlib zlib, and confirmed the section 4.1 grant word for word. The policy's definition of OOI data covers Core instruments such as PHSEN.
- **Novelty:** `novelty.py` over the 6 resource URLs plus the terms phsen/sami/spectrophotometric/meta-cresol/sunburst, then `--type`, `--instrument` and `--archive`. There are no matches in recipes, registry, downstream or downstream_registry. Only the AC-S, VEL3D and BOTPT recipes share the archive.
- **Minor note, not blocking:** the manifest's `representation_notes` quote the probe range (65..3706, explicitly scoped to probe days). The realized full range, 0..4027, is recorded in the README.
