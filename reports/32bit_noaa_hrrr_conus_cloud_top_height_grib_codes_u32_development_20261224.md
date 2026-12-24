# NOAA HRRR v4 CONUS analysis cloud-top height GRIB2 codes uint32 development

## Outcome

Accepted `noaa_hrrr_conus_cloud_top_height_grib_codes_u32`. It holds 144 NOAA HRRR v4 analysis fields of cloud-top geopotential height (`HGT:cloud top:anl`), kept as the exact integer codes the GRIB2 message stores.

This family is distinct from the accepted HRRR recipes:
- `noaa_hrrr_conus_sfc_cape_grib_codes_u16`: CAPE, t21z.
- `noaa_hrrr_conus_tcdc_entire_atmosphere_pct_u8`: total cloud cover, t18z.
- `mesowest_hrrrzarr_sfc_anl_2m_temperature_f16`: hrrrzarr bucket, 12z.

Those recipes use other fields, cycles or buckets, so no source file is shared. It is also distinct from the satellite cloud-top retrievals (GOES-18 ACHA u16, ISCCP u8): those are a different generation process at different widths. This is the first model-diagnosed cloud-top height field in the corpus.

## Source and rights

- Source: NOAA NODD bucket `s3://noaa-hrrr-bdp-pds` (anonymous HTTPS, us-east-1, not requester-pays).
- Files: `hrrr.<yyyymmdd>/conus/hrrr.t00z.wrfsfcf00.grib2`. Only message 121 of 170 is fetched, by an HTTP range GET derived from the `.idx` sidecar.
- Messages: 144, totalling 134,926,309 bytes (510,859 to 1,720,821 each). Every message's sha256 is pinned in `scripts/plan.tsv`.
- License: NOAA NODD open data. The AWS Open Data Registry `noaa-hrrr-pds.yaml` says the data "are open to the public and can be used as desired". Attribution is requested and implying NOAA endorsement is not allowed.

## Shape and conversion

Each natural record is one GRIB2 message: one CONUS 1799 x 1059 (1,905,141-point) analysis field.

- **Layout check:** section 0 to 8 is walked and every layout element is asserted: grid template 3.30, product 4.0 parameter 3/5 on surface 3 at f00, data template 5.3 with order-2 spatial differencing, E = -3, D = 0, and bitmap indicator 0.
- **Bitmap:** the section-6 bitmap popcount must equal the section-5 npts and the decoded count.
- **Decode:** complex packing and the order-2 differencing are undone exactly. The codes X are emitted for the bitmap-set (cloudy) points only, in GRIB scan order, as little-endian uint32. Physical height is H = R + X/8 m.
- **Codes:** R is the per-message float32 field minimum (38.5 to 179.4 m) and is recorded per sample. All samples share one 1/8 m step.
- **Excluded:** nothing is rescaled. The bitmap is not emitted, and no sibling field is included (cloud base, ceiling, `PRES:cloud top`, `RETOP`).
- **Native width:** the group-reference width nbits is 18 in 19 fields and 19 in 125 fields. Maximum codes run from 82,711 to 144,938, so uint32 is the smallest standard container.

## Accepted output

| Measure | Value |
| --- | --- |
| Primary samples | 144 (every scheduled date present, none substituted) |
| Primary values | 60,289,719 |
| Primary bytes | 241,158,876 |
| Minimum sample | 175,477 values (701,908 bytes) |
| Median sample | 407,352 values |
| Maximum sample | 824,772 values (3,299,088 bytes) |
| Cloudy fraction per field | 9.2% to 43.3% |
| Distinct codes per field | 34,916 to 105,852 |
| Maximum single-code share | 1.51% |
| Share of codes above 65535 | 23.95% overall, 1.6% to 56.0% per field |
| Download | 136,367,987 bytes (messages and idx) |
| Aggregate decoded SHA-256 (samples in date order) | `52fabb42c82ff4010fafc6e7454a4d1d28f3d2f2c76f3631c6b162089ed52ee4` |

Strict v2 verdict is OK:
- Nearest family: `tr_ood:cb_v_f32`, at fdist 0.1999 with d_bf 0.447.
- Best ratio: 2.95, top op `zl.delta_int`.
- gap_pct: -6.68.
- Warnings: no redundant series, sibling clones, fill warnings or interleave warnings.

Minor note: the manifest's `semantic_meaning` and `representation_notes` still quote probe-time figures ("maxima ~108k-128k in probes, nbits 19"). They are labelled as probes, and the README states the realized ranges.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself (40 s). All 144 fields were re-derived by the independent decoder and matched the built samples byte for byte. Index fields and the manifest totals matched.
- **Local-only build:** `build.sh` and both Python scripts contain no network code.
- **Pins:** all 144 message sha256 values are pinned in `plan.tsv`, and the plan lengths sum to the manifest `size_bytes`.
- **Bytes:** read with `struct`. Byte 3 is always 0 and byte 2 is in {0,1,2}: honest ~18-bit codes.
  - Min code is 0 in every one of the 144 samples. This matches R being the field minimum, and a wrong integration would almost never produce it.
  - All 144 sample sha256 values are unique.
- **Decode cross-check:** no wgrib2 or eccodes is available, so I scattered 2022-08-15, 2024-01-01 and 2025-04-15 back onto the grid through the bitmap.
  - Median adjacent difference is 5 to 10 m in both the EW and NS directions, with 85% to 95% of pairs under 300 m. Random pairs have medians of 0.5 to 5 km.
  - Height histograms are bimodal: low stratus at 0 to 2 km, anvils and cirrus at 9 to 15 km.
  - The ASCII map shows Pacific-coast stratus and Rockies/Plains convection at 00z in August. The NS coherence confirms that the bitmap and scan order are right.
- **Rights:** I fetched `noaa-hrrr-pds.yaml` myself and confirmed the License text covers the `noaa-hrrr-bdp-pds` bucket. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms` found no NWP cloud-top family locally or downstream.
  - `--type nwp_cloud_top_height_model_field` returned 0 matches.
  - The instrument and archive keys match only the HRRR 8- and 16-bit families.
  - A host grep showed the other HRRR recipes use t21z, t18z, or hrrrzarr at 12z.
  - `novelty.py --url` crashed on another recipe's bracketed URL, so I ran the URL check as a manual grep.
- **Homogeneity:** one field, one model version, one cycle and forecast hour, and one code step. The per-message R offset follows the accepted `ecmwf_opendata_ifs_vo500_grib_u16` precedent.
