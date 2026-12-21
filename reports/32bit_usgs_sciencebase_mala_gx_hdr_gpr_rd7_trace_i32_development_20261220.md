# USGS MALA GX450 HDR raw 32-bit GPR (.rd7) int32 development

## Outcome

Accepted `usgs_sciencebase_mala_gx_hdr_gpr_rd7_trace_i32`. It collects every raw
MALA GX450 HDR ground-penetrating-radar profile in the USGS Los Planes (Baja
California Sur) depth-to-bedrock data release, as native little-endian int32.

The nearest families are `zenodo_gpr_rd3_i16` (16-bit MALA ProEx rd3 transects
over Svalbard snow) and `nasa_pds_sharad_radargram_f32` (orbital sounder,
processed PC_REAL float). This recipe is the first ground GPR at 32 bits. It
comes from a different controller generation (GX with 32-bit high-dynamic-range
sampling), a different antenna (450 MHz shielded), a different archive and a
different terrain (arid arroyo subsurface). Novelty kind:
`new_content_same_modality`.

## Source and rights

- Release: White, E.A., Sorenson, J.R., Mack, T.J., Cassassuce, F., Lim, C.,
  and Lane, J.W. Jr., 2025, *Ground-Penetrating Radar for Depth to Bedrock in
  Select Watersheds near Los Planes in Southern Baja California Sur, Mexico*,
  USGS data release, doi:10.5066/P15NWH3K (ScienceBase item
  `68264839d4be024c53ba49a7`)
- Archive: `raw_450-MHz_GPR_near_LosPlanes_BCS_MX.zip`, 118,009,894 bytes,
  MD5 `be1cf7803eab3c11aa11d351e91b694c` (size and MD5 from the item JSON,
  re-checked by `download.sh` and `verify.sh`)
- License: CC0 1.0. The item JSON `rights` field reads "This work is marked
  with the Creative Commons Zero v1.0 Universal (CC0-1.0) public domain
  dedication". The pinned FGDC XML (17,474 B, MD5 `46c8724b...`) `useconst`
  reads "These data are marked with a Creative Common CC0 1.0 Universal
  License. These data are in the public domain and do not have any use
  constraints."
- No personal data. The OPERATOR/CUSTOMER/SITE header fields are `_`, and the
  GNSS `.cor` files are not emitted.

## Shape and conversion

Each natural record is one survey profile: a `DAT_NNNN.rd7` member with its
`.rad` text header. The rd7 file is headerless, trace-major little-endian
int32. Its size equals 4 × SAMPLES × LAST TRACE for every profile, and it is
emitted byte-identical as one sample. No dewow, gain, time-zero correction or
filtering is applied.

The excluded members are the `.rd3` 16-bit copies (verified to equal rd7 >> 16
on 100% of values), `.rad`, `.cor`, `.mrk`, `.srd` and the zip framing. The
companion GX160 HDR Quashnet River release is left out because its wavelet
period, trace length and time window form a different regime.

All 32 headers agree on every acquisition field except LAST TRACE and STOP
POSITION:
- one controller (ID 227603071, firmware 15.2.269)
- one antenna (GX450 HDR, ID 15137005)
- 482 samples per trace at 5120 MHz (94.140625 ns window)
- STACKS 1, 0.0998 m wheel-triggered trace spacing

## Accepted output

- Series: `gx450_hdr_gpr_raw_trace_i32` (primary, int32, little-endian)
- Samples: 32 profiles (WS1: 4, WS2: 13, WS3: 5, WS4: 10)
- Traces: 55,251 in total, 179 to 7,133 per profile
- Primary values: 26,630,982
- Primary bytes: 106,523,928
- Median sample: 423,919 values (gate) / 426,570 (upper middle, verify)
- Value range: -2,147,483,648 to 2,147,483,647. There are 15,926 INT32_MIN
  saturation values (0.06%), and three profiles touch INT32_MAX.
- Aggregate SHA-256:
  `0fb915d10e795af444b8a1df17730896d826d7eaf0b5c6d838a70fb228fbf5d7`
- Strict v2: OK. Nearest family is `yearpredictionmsd_uci:msd_feat_011` at
  fdist 0.1564 (d_bf 8.2%, c_top3 22.8%, not a clone). best_bf 1.483, top op
  `zl.delta_int`, gap_pct -3.56.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh`: passed (zip MD5, byte equality with every zip
  member, recomputed min/max and sha256, no duplicates, manifest totals).
  build/verify scripts contain no network calls and no credentials.
- Bytes, checked with stdlib `array('i')` on 5 profiles from all 4 watersheds:
  - Each trace starts at about -1e6, reaches the direct-wave lobe at ±1.5–2.0e9
    around samples 40–50, and decays to about 5e4–2e5 by sample 480.
  - Magnitudes peak at 17–19 bits with a tail up to 31 bits.
  - The low bits are uniform: all 256 low-byte values appear, about 50% of
    values are even, and trailing zeros follow a geometric distribution.
    Nothing is widened.
  - INT32_MIN values occur only at samples 43–50, with smooth neighbours toward
    -2.1e9. This is genuine clipping of the negative direct-wave lobe.
  - All traces are distinct, and distinct values are 70–88% of the values in
    each profile.
- rd3 vs rd7: rd3 equals rd7 >> 16 exactly (DAT_0753, DAT_0640), so rd7 is the
  native high-dynamic-range record.
- Rights: I read item.json `rights` and the FGDC `useconst`/`accconst` myself.
  Both state CC0 / public domain with no access constraints, for the same item
  that hosts the raw zip.
- Novelty:
  - `novelty.py --url` has no matches.
  - The term search (rd7, GX450, MALA, GPR, radargram, P15NWH3K) finds only the
    16-bit MALA rd3, SHARAD f32 and RIMFAX i16 families, plus their downstream
    mirrors.
  - `--type radargram` returns the same two radargram families; no recipe
    shares the instrument line or archive.
- Homogeneity: the RAD header fields were compared across all 32 profiles, as
  listed above.
