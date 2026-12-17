# Bedmap3 MCoRDS airborne radar ice thickness int32 development

## Outcome

Accepted `bas_pdc_bedmap3_mcords_radar_ice_thickness_cm_i32`. It is the first along-track glaciological ice-thickness family in the corpus. Each sample is the per-trace land-ice thickness picked from CReSIS MCoRDS-family airborne radio-echo sounding over Antarctica. Values are stored as exact integer centimetres in little-endian int32, one sample per CReSIS radar frame.

The family is distinct from the existing radar families:
- the raw-echo and radargram families (`nasa_pds_sharad_*`, `zenodo_gpr_rd3_i16`);
- the ApRES FMCW chirp family (`pangaea_79ng_apres3_fmcw_chirp_u16`);
- the moored-sonar sea-ice draft family (`arcticdata_bgep_uls_ice_draft_cm_u16`).

The quantity here is the picked surface-to-bed thickness.

## Source and rights

- Source: SCAR Bedmap3 standardised data points v1.0, published by the NERC EDS UK Polar Data Centre, DOI 10.5285/91523ff9-d621-46b3-87f7-ffb6efcd1847, distributed through RAMADDA.
- Files: 10 of the 84 Bedmap3 survey CSVs, 1,629,671,230 bytes, each pinned by Content-Length in `sources.tsv`. NASA_2013 and AWI_2019 are also SHA-256 pinned.
- Observed SHA-256 digests (driver download, 2026-12-16):
  - NASA_2013 `98b90ea7…3c84`
  - CRESIS_2013_Siple-Coast `27062810…6512`
  - NASA_2014 `f83aea5c…d04e`
  - NASA_2016 `771bd6dc…ac10`
  - NASA_2017 `e4e0c2b6…d153`
  - NASA_2018 `36ee4a2b…26ae`
  - AWI_2018_DML-Coast `57014664…861a`
  - AWI_2018_JURAS `a076ff00…587b`
  - AWI_2019_JURAS `7759c5eb…8b97`
  - NASA_2019 `e6f25d30…138a`
- License: CC BY 4.0. Three sources confirm it:
  - The DataCite rightsList is 'Creative Commons Attribution 4.0 International' (SPDX cc-by-4.0).
  - The UK PDC record GB/NERC/BAS/PDC/01614 says: "This data is covered by a Creative Commons License (https://creativecommons.org/licenses/by/4.0/)".
  - Every CSV carries `#license: https://creativecommons.org/licenses/by/4.0/`.

  download.sh checks both DataCite and the per-file license line.

## Shape and conversion

- **Scope:**
  - Kept: every Bedmap3 survey flown with an MCoRDS-family radar whose thickness column is on the 0.01 m lattice:
    - NASA OIB 2013 (MCoRDS V3), 2014/2016/2018 (V2), 2017 (V3 and v6), 2019 (V7);
    - CReSIS 2013 Siple Coast (v4);
    - AWI 2018 DML-Coast, 2018 JURAS and 2019 JURAS (AWI UWB = MCoRDS v5).
  - Excluded because they are not on the lattice: CRESIS_2009, AWI EMR and ANIRES, BAS PASIN, UTIG, INGV, CECS, LDEO, KOPRI, PRIC, RNRF and NIPR.
- **Processing:** all kept files declare 2-D SAR focused processing, a wave speed in ice of 168.9 to 169 m/µs, and firn_correction 0.
- **Natural record:** one CReSIS radar frame, meaning one contiguous `trajectory_id` run (date + segment + frame), in native trace order. The build fails if a trajectory_id is not contiguous.
- **Missing values:** rows with the -9999 sentinel (1,455,834) are skipped, never filled. 845 `-0.0` tokens become 0 cm.
- **Conversion:** every other token must match `^(0|[1-9][0-9]*)(\.[0-9]{1,2})?$` and satisfy Decimal*100 integral and at most 5 km, otherwise the build fails. Valid values are packed as LE int32 cm.
- **Dropped frames:**
  - 251 frames with fewer than 1,000 valid picks;
  - 159 frames whose mode is at least 80% of picks (all ice-free rock or ocean).
- **Not emitted:** bedrock altitude, surface altitude and two-way travel time (derived siblings), plus coordinates and times.

## Accepted output

- Source rows parsed: 15,379,776
- Frames seen: 4,805
- Frames kept: 4,395
  - NASA 2013: 277
  - CReSIS 2013 Siple: 349
  - NASA 2014: 928
  - NASA 2016: 1,028
  - NASA 2017: 584
  - NASA 2018: 763
  - AWI 2018 DML-Coast: 36
  - AWI 2018 JURAS: 40
  - AWI 2019 JURAS: 10
  - NASA 2019: 380
- Primary series: `land_ice_thickness_cm_i32` (int32 LE)
- Primary values: 13,341,920
- Primary bytes: 53,367,680
- Values per sample: 1,007 minimum, 3,332 median, 7,393 maximum
- Value range: 0 to 474,615 cm
- Aggregate decoded SHA-256: `35dce9f033ea9c7c26fc4df152b5736c207c27ffc54ad80d94c5c6c9bd0b6198`
- Strict v2: STRONG
  - best_bf 3.348, top op `zl.delta_int`, gap_pct -10.63%
  - nearest `tr_train:active_matter_concentration_f32` at fdist 0.371
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it myself. It exited 0 in 27 s, with 4,395 samples and 53,367,680 bytes, matching the manifest.
- **Download log:** the current download.sh (modified 13:41) ran at 19:07 and validated all 10 files. build.sh reads only local files.
- **Bytes:** I decoded 16 samples spread over every file, plus all 4,395 for global statistics.
  - Upper-byte use: 66.2% of values are at least 65,536.
  - Zeros: 1.94% globally. 70 frames are more than half zeros: partly ice-free lines with surface equal to bed, as published.
  - The 0.01 m lattice holds in every file, from the per-file decimal census: 0-decimal 0%, 1-decimal about 10% plus the zero tokens.
  - No trajectory_id appears in two files and all payloads are distinct. The only shared 50-value prefixes are leading-zero runs.
- **Step-like frames:** traced to the source rows. NASA 2018111204004 steps by about 1.68 m range bins (1106.39 / 1108.07 / 1109.76 m) over a flat ice shelf. This is the radar's native quantisation, not a recipe artefact.
- **Third parser:** my own parser (split on ',', integer cm) matched all 46 AWI frames byte-exactly.
- **Rights:** I read the DataCite rightsList in the downloaded JSON, fetched the UK PDC full record (CC BY 4.0 Use Constraints), and confirmed the per-file license lines (grep count 1 × 10). No credentials and no personal data.
- **Novelty:**
  - `novelty.py --url` crashed on another recipe's malformed URL ('Invalid IPv6 URL'). I reran it through an error-tolerant wrapper in /tmp: no match outside this staging recipe.
  - The terms (bedmap, ice thickness, icebridge, mcords, cresis, radio echo, radar sounder) match nothing in the corpus, registry or downstream.
  - `--type/--instrument/--archive` return 0/0/0.
  - Downstream 32-bit has only point-catalog elevation (geonames).
- **Scope:** checked against the RAMADDA JSON listing (84 CSVs). The 10 kept files are the full MCoRDS/UWB set on the 0.01 m lattice.
- **Follow-up (non-blocking):** 8 of the 10 CSVs are pinned by size only. Their observed digests are listed above and in `SHA256SUMS.observed`, and could be copied into `sources.tsv`.
