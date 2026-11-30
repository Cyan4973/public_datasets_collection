# Sentinel-3 SRAL SAR Ku-band waveform uint16 development

## Outcome

Accepted `mpc_sentinel3_sral_sar_ku_waveform_u16` from 24 pinned Sentinel-3A/3B SRAL SR_2_WAT enhanced-measurement NetCDF4 files mirrored by Microsoft Planetary Computer.

This is the first Sentinel-3 recipe in the corpus. Its nearest relative is `ncei_jason3_sgdr_ku_power_waveform_i32`, but the two differ on every axis:

| | This recipe | Jason-3 recipe |
|---|---|---|
| Mission and instrument | Sentinel-3 SRAL | Jason-3 Poseidon-3B |
| Processing | SAR (delay-Doppler) multilooked echoes | conventional LRM Brown echoes |
| Bins per waveform | 256 | 104 gates |
| Encoding | native per-waveform-normalised uint16 | int32 counts x1000 |

Measured zlsim breadth is OK: the nearest family is `tcia_ldct_siemens_ct_projections_u16` at distance 0.0644.

## Source and rights

- Source: STAC collection `sentinel-3-sral-wat-l2-netcdf`, asset `enhanced-measurement`, blob `sentinel3euwest/sentinel-3/SRAL/SR_2_WAT___/2026/...`.
- Access: a fresh anonymous SAS is fetched from `/api/sas/v1/token/sentinel3euwest/sentinel-3` on each run. There is no key, login or embedded secret.
- Pins: 24 exact items, NT timeliness, `s3:sar_mode` = 100, `s3:open_ocean` >= 90, baseline G62. Selection is on the 15th of 2026-01 and 2026-03..09; the catalogue has no items for 2026-02-15. Each date has three passes, alternating 2 S3A + 1 S3B and 1 S3A + 2 S3B.
- Integrity: exact size and MD5 per file. The STAC `file:checksum` equals the Azure Content-MD5.
- Download: 1,013,161,372 bytes.
- License: the Copernicus Sentinel Data legal notice (Regulation (EU) No 377/2014 and Delegated Regulation (EU) No 1159/2013). It grants reproduction, distribution, communication to the public and adaptation.
- Required notice: "Contains modified Copernicus Sentinel data 2026".
- The Planetary Computer STAC license field ("proprietary") is not relied on.

## Shape and conversion

- Natural record: one SR_2_WAT product, i.e. one half-orbit pass.
- Sample: that pass's complete `waveform_20_ku` array, C order `[time_20_ku][256]`, little-endian uint16.
- The source variable is natively NC_USHORT, with identity scale/offset and `_FillValue` 65535.
- Decode is pure stdlib:
  - `h5lite.py` walks the HDF5 metadata.
  - `s3wf.py` inflates the 9 chunks (`[~N/3][86]`), reverses the 2-byte shuffle and crops the padded edge chunks.
- Values are emitted as stored. The per-record `scale_waveform_20_ku` is neither applied nor emitted; its per-pass min/max (2.2e-9 to 0.179) go into the index as documentation only.
- Every record peaks at exactly 65534, which is the ground processor's documented per-waveform scaling.
- Excluded: C-band and PLRM 128-bin waveforms, 1 Hz variables, and other baselines.
- Passes contain along-track gaps where the marine product omits stretches. Records are emitted as held, without filling, and the README documents this.

## Accepted output

| Quantity | Value |
|---|---|
| Primary series | `s3_sral_sar_ku_waveform_20hz_u16` (uint16, little-endian) |
| Samples | 24 (12 Sentinel-3A, 12 Sentinel-3B) |
| Records | 1,017,298 (33,061 to 55,201 per pass) |
| Primary values | 260,428,288 |
| Primary bytes | 520,856,576 |
| Sample size | min 16,927,232 / median 21,191,424 / max 28,262,912 bytes |
| Median sample values | 10,595,712 |
| Fill values | 0 |
| Records peaking at 65534 | 1,017,298 of 1,017,298 |
| SAR-mode records | 1,017,298 of 1,017,298 |
| Distinct values per pass | 65,534 to 65,535 |
| Open-ocean record fraction per pass | 0.917 to 0.995 |
| Processing baseline | SM__WAT.006.02.00 (all files) |

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** re-ran with exit 0 in about 33 s. All 24 samples were byte-identical to the independent second decode (creation-order link index, streaming inflate, element placement). sha256, fill, distinct values, per-record peaks, SAR mode, the platform split and the manifest totals all matched.
- **Local-only build:** build.sh, s3wf.py and verify_wf.py make no network calls.
- **Download log:** 24/24 files validated by size, MD5 and HDF5 structure.
- **Bytes**, inspected with stdlib `array` on 5 samples:
  - The mean waveform is a SAR ocean echo: noise floor about 220-1,400, a leading edge near bins 80-90, a peak of about 37-41k at bin 90, and a trailing edge decaying to about 1.4-1.9k at bin 240.
  - The median peak bin is 87-89.
  - Exactly 1/256 of values equal 65534.
  - The mean waveform is continuous across the column-chunk edges (bins 86 and 172), and there is no jump at the row-chunk edges.
  - No consecutive duplicate rows.
- **Width and fill:** checked on all 24 samples. High-byte entropy is 5.83 bits and low-byte entropy 7.98 bits, so the width is genuinely used. The largest mode share is 1.65%, so no fill dominates.
- **h5lite.py:** identical to the accepted copies except for an added provenance note in its header.
- **Rights:** I fetched the legal-notice PDF myself (200, 115,881 bytes), extracted its text with stdlib zlib, and confirmed the quoted grant and the attribution requirement.
- **Novelty:** `novelty.py --url/--terms` found no prior Sentinel-3 or SRAL material locally, in the registry or downstream. `--type` matched only the 32-bit Jason-3 LRM family; `--instrument` and `--archive` matched nothing.
- **Minor stale text, not blocking:**
  - The README's Novelty section still says zlsim breadth "still needs measuring"; the driver has since measured it as OK.
  - The ledger title carries the card's "128 range bins"; the manifest correctly says 256.
