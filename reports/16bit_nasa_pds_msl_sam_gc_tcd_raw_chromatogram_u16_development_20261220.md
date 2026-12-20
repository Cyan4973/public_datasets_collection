# MSL SAM gas-chromatograph raw TCD chromatogram uint16 development

## Outcome

Accepted `nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16`. It collects the raw thermal-conductivity-detector (TCD) traces of the gas chromatograph in the Sample Analysis at Mars (SAM) suite on the Curiosity rover. Each sample is one complete GC run, one upstream `gc__rawxxxx` Level-0 product: the gain-1 TCD ADC column `GC1` of every record, in file order, as little-endian `uint16`.

This family is distinct from the accepted `nasa_pds_msl_sam_tls_laser_scans_i16` recipe, which reads the `*_tls_*` Tunable Laser Spectrometer products from the same PDS volume. No file is shared. This recipe reads only the `*_gc__rawxxxx` products, which are a different instrument and quantity: a chromatographic detector time trace rather than 1024-point laser absorption sweeps.

## Source and rights

- Source: NASA PDS Geosciences Node, PDS3 data set `MSL-M-SAM-2-RDR-L0-V1.0`, volume `mslsam_1xxx` (bundle `urn:nasa:pds:msl_sam`), `data/eid<NNNNN>/level0/`.
- Discovery: `collection_data_level0_inventory.csv` (pinned SHA-256 `3db3cbc0…24313`). The 65 `gc__rawxxxx` LIDVIDs are pinned in `sources.tsv` (SHA-256 `e9eb78e8…fa4c`) with label SHA-256 and table size = FILE_RECORDS × 46.
- Downloaded: 65 labels plus 56 tables, 460,137,313 bytes.
- Rights: NASA SMD scientific information policy ("information produced from SMD-funded scientific research activities be made publicly available"). SAM is a NASA GSFC instrument, so the data are US Government work. This is the same basis as the accepted `nasa_pds_msl_sam_tls_laser_scans_i16` and other accepted NASA PDS recipes. The data are anonymous public telemetry with no personal content.

## Shape and conversion

Tables are PDS3 fixed-length ASCII: a 46-byte header record (`TIME, GC1, GC2, GC3, "TCD OFFSET"`), then CRLF records of 46 bytes. The label declares `GC1` as `ASCII_INTEGER`, "Raw Gain 1 TCD signal", START_BYTE 15, BYTES 5. Each token is parsed as a decimal integer, required to be within 0..65535, and written unchanged. There is no scaling, offset correction or gain merging. Zeros at the start and end of each run and ADC saturation at 65535 are genuine readings and are kept.

Not emitted:
- `GC2` and `GC3`, the same signal at about ×10 and ×100 gain. They saturate often and would be redundant sibling series.
- `TCD OFFSET`, an offset setting, and `TIME`, the SCLK timestamp.

The sampling cadence follows the same lattice in every run and is kept verbatim: about 1,290 steps of 0.1 s, then 0.01 s (100 Hz), then 59 steps of 1 s.

Scope:
- 9 column-1 products whose label reads "No trap, no TCD" are not fetched.
- Of the 56 fetched runs, 19 are dropped by a fixed rule: the dominant GC1 value covers more than 50% of records, or there are fewer than 64 distinct values. 14 are essentially all zero. 5 are partly live but mostly dead: 25242, 25282, 25708, 25746 and 25811. All drops are listed in `build_summary.json`.
- EIDs 25663 and 25673 each contain two distinct GC segments (SCLK restarts once). Each is one upstream product, so each is kept as one sample.

## Accepted output

| Item | Value |
|---|---|
| Products pinned | 65 |
| Tables fetched | 56 |
| Dropped by the quality rule | 19 |
| Primary samples | 37 |
| By GC column | 5 (MXT-CLP): 29; 2 (MXT5): 5; 4 (ChirasilDex): 3 |
| By mode | spyr 30; sder 6; csol 1 |
| Sols | 88-3766 |
| Primary values | 5,786,290 |
| Primary bytes | 11,572,580 |
| Minimum sample | 10,390 values |
| Median sample | 140,550 values |
| Maximum sample | 429,300 values |
| Value range | 0..65535 |
| Aggregate SHA-256 (samples concatenated in index order) | `459ba51f10d42b9ff5ab811988419109b1fcc3e43979d68dab2c844e120bb089` |

Cadence steps over all kept runs: 5,733,699 × 0.01 s, 50,310 × 0.1 s, 2,242 × 1 s, plus 2 SCLK resets.

Strict v2 (zlsim) verdict is STRONG:
- Own-trained best ratio 5.85, top operation `zl.delta_int`, production gap −1.37%.
- Nearest family is `adsc_q315r_sn914_diffraction_frame_u16`: fdist 0.447, d_bf 0.65.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed. Its parser is independent of the build code, and it compares every value, index row, sha256 and manifest total. `build.sh` uses only local files, and no script contains credentials.
- **Bytes:** I inspected all 37 samples with `struct`.
  - Each run shows a baseline of a few hundred counts with ±1-3 count noise, chromatographic peaks, and a startup plateau near 40k.
  - Delta entropy is 2.5-3.1 bits and zero deltas are 26-31%. Equal-value runs are mostly length 1, so the data is not held or upsampled.
  - Width is honest: 95.7% of values are above 255. Little-endian order is confirmed.
  - 8,000 random values from 4 samples match the raw table bytes [14:19].
  - Hashing a 40 KB window of every sample found no duplicates.
  - The two segments in 25663 and 25673 differ: only the 90 leading zeros coincide.
  - 25639 is a quiet run without peaks (153 distinct values, dominant value 23%). It is genuine material, not fill.
- **Label:** I read the PDS3 label to confirm the GC1 semantics and byte geometry.
- **Rights:** I opened the NASA SMD policy page and confirmed the quoted sentence.
- **Novelty:**
  - The stock `novelty.py --url` crashes on a malformed URL in another manifest, so I grepped the manifests by hand. Only the TLS recipe uses this volume, and it shares no `gc__raw` file.
  - `--terms` finds no gas-chromatograph family locally or downstream. The only related families are Sanger CE dye traces and a GC-MS mass-spectrum abundance family.
  - `--type` and `--instrument` return 0 families.
  - Because a comparable separation-detector trace (Sanger) exists, this is labeled `new_quantity`, not `new_modality`.
