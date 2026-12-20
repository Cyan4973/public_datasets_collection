# FHWA HPMS 2023 road-section AADT uint32 development

## Outcome

Accepted `fhwa_hpms2023_road_section_aadt_u32`. It collects the Annual Average Daily Traffic (AADT, vehicles/day) of every road inventory section that has a reported AADT in the FHWA Highway Performance Monitoring System 2023 full-extent submissions. Each of the 52 submitting jurisdictions (50 states, DC, PR) is one natural record and one sample.

This is the corpus's first road-network traffic-volume inventory. The road material already accepted measures other quantities:
- detector scan counts (`usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16`)
- motorway mean speed (`webtris_midas_motorway_15min_avg_speed_mph_u8`)
- axle loads (`tii_wim2014_hgv_axle_load_spacing_u16`)
- congestion state (`opendata_bcn_trams_traffic_state_u8`)
- graph topology (`snap_roadnet_edges_i32`)

Strict v2 measured the series as STRONG: nearest family `nd:cms_luminosityBlock` at fdist 0.688, transformer gap 3.41%, best_bf 16.1 with top op `zl.divide_by_gcd`.

## Source and rights

- Source: the 52 FHWA-published hosted feature layers `https://geo.dot.gov/server/rest/services/Hosted/HPMS_FULL_<ST>_2023/FeatureServer/0`. Georgia's service is `HPMS_FULL_GA3_2023`. Each service is pinned in `states.tsv` with:
  - its serviceItemId and FIPS stateid
  - the aadt field type
  - its total and non-null feature counts
  - its aadt==0 and exact-duplicate counts
- Download: attribute-only objectid keyset paging, stored as gzip JSON pages: 177,136,170 page bytes and 178 MB on disk for 10,085,088 rows.
- License: CC0 1.0. The data.gov record "BETA - Highway Performance Monitoring System 2023" (publisher FHWA) declares `https://creativecommons.org/publicdomain/zero/1.0/`. The NTAD ISO metadata `USDOT_BTS_NTAD_HPMS_2023.xml` (sha256 `7c1651814aeae620ced9db05b8172c2813f06a78a6297ab3643b87b503c2e436`) states the dataset is a US Government work "not protected by any U.S. copyrights … available for unrestricted public use", with "Access Constraints: unrestricted". The BTS ArcGIS item `483bd180fe814872b82a66dbf65e25f0` carries the same licenseInfo and asks for acknowledgment of FHWA and BTS.
- The data.gov `accessLevel=non-public` / `rights=otherRestrictions` fields do not restrict use:
  - The record's own distribution is the public NTAD download page (doi:10.21949/d5qb-rw68).
  - `otherRestrictions` is the ISO code that points to the "unrestricted" text.
  - The portal items are `access=public`.

## Shape and conversion

- Primary series `hpms_section_aadt_u32`: native `aadt` (esriFieldTypeInteger; exact decimal strings in AL and VA), uint32 little-endian.
- Order: per state, sorted by (routeid code-point order, beginpoint, objectid). This is HPMS linear-referencing order, so values form piecewise-constant runs along routes wherever one traffic count covers several sections.
- Policy:
  - Null AADT (and the literal `'NULL'` in AL/VA) is excluded server-side: 8,336,482 of 18,421,570 features.
  - 230 `aadt==0` placeholders are dropped (DC 61, NY 70, VA 60, IA 32, OR 5, WA 2).
  - 116,807 exact duplicate (routeid, beginpoint, endpoint, aadt) rows are collapsed to the lowest objectid. SD accounts for 114,997: every section of its layer appears exactly twice. The rest are AL 69, MS 24, NC 1,706 and SC 11.
  - All drop counts are pinned and checked by both build and verify.
- Not mixed in: `aadt_single_unit`, `aadt_combination`, `future_aadt`.

## Accepted output

- Primary samples: 52
- Primary values: 9,968,051
- Primary bytes: 39,872,204
- Minimum sample: 10,933 values (DC)
- Median sample: 109,400 values
- Maximum sample: 1,000,753 values (PA)
- Value range: 1 to 397,000 (GA max; CA max 386,600)
- Values above 65,535: 273,896 (2.7%), present in 47 of 52 states. AK, MT, SD, VT and WY stay below 65,536.
- Aggregate SHA-256 of samples concatenated in `states.tsv` order: `d4a97f50ec04181323d6d1f87da7ae4c623e985f572b24c32945fa171f7a87e2`

Caveats:
- AADT coverage varies by state: some states report it only on Federal-aid and sample sections.
- Section granularity varies by state: AL and MT use 0.1-mile pieces; HI sections have a median length of 0.01 mi, giving a mean run length of 66.9.
- The README's "several percent above 65,535" is a slight overstatement of the measured 2.7%.

## Judge checks

- `gate.py staging/fhwa_hpms2023_road_section_aadt_u32`: PASS, no warnings.
- `bash verify.sh`: passed. All 52 samples were re-derived byte for byte from the local pages; pinned counts, index, manifest totals and the >65,535 presence check all held. build.sh and verify.sh have no network code.
- Bytes: decoded every sample with `struct '<I'` and computed per-state min/median/p99/max, distinct counts, top-value share, run length, rounding lattice and >16-bit counts.
  - The values are a real heavy-tailed AADT distribution. No sample is degenerate, and the largest top-value share is MT's default local-road estimate 65 at 16.8%.
  - Byte 3 is always zero. The 32-bit width is still the native integer type, and 16 bits would not hold the values.
- Raw-page checks:
  - SD's key multiplicity histogram is exactly {2: 114,997}, with objectid pairs from interleaved ranges.
  - The NC and AL duplicates are exact.
  - HI and MT section-length and gap distributions confirm the native segmentation.
  - CA's frequent values 397/404 are county default estimates on local streets.
- Rights: fetched the data.gov dataset page (CC0, accessLevel non-public, distribution = public NTAD catalog), the saved NTAD XML (useLimitation and otherConstraints text, hash matches the pin), the BTS ArcGIS item licenseInfo, and the geo.dot.gov CA portal item (access=public, FHWA owner).
- Novelty:
  - `novelty.py` crashes with `ValueError: Invalid IPv6 URL` on a malformed bracketed URL in some other recipe. I ran it through a /tmp wrapper that tolerates bad URLs, without modifying the repo.
  - URL and term searches (hpms, aadt, annual average daily traffic, highway performance monitoring, geo.dot.gov, ntad) match only the candidate itself, apart from spurious `ntad` substring hits in two music recipes.
  - The registry has no HPMS/AADT row; `--type/--instrument/--archive` return 0/0/0; downstream has no traffic-volume family at 32 bits.
- Scope: the server also hosts HPMS_FULL 2022, 2024 and 2025 sets. One data year is the coherent choice, because adjacent years largely repeat the same sections with carried-forward counts.
- Maintenance note: `tools/autocollect/novelty.py` needs a guard in `normalize_url` against malformed URLs in recipe scripts.
