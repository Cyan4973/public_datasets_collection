# FHWA HPMS 2023 full submissions: road-section AADT (uint32)

One primary series, `hpms_section_aadt_u32`: the Annual Average Daily Traffic
(AADT, vehicles/day) of every road inventory section that has a reported AADT
in the FHWA Highway Performance Monitoring System 2023 full-extent
submissions. Each of the 52 submitting jurisdictions (50 states, DC, PR) is one
natural record and one sample. Values are in HPMS linear-referencing order,
(routeid, beginpoint), and stored as little-endian uint32.

## Source

- FHWA-published hosted feature layers on `geo.dot.gov`:
  `https://geo.dot.gov/server/rest/services/Hosted/HPMS_FULL_<ST>_2023/FeatureServer/0`.
  The 52 `HPMS_FULL_*_2023` services were taken from `Hosted?f=json`.
  Georgia's service is `HPMS_FULL_GA3_2023`, the only 2023 Georgia FULL layer
  there; its layer 0 reports the name `HPMS_FULL_GA_2023`, which the metadata
  check accepts because the pinned serviceItemId matches. Other years and the non-FULL layers are not used. `states.tsv` pins
  each layer's service name, serviceItemId, FIPS stateid, aadt field type,
  total feature count, non-null AADT count and `aadt = 0` count, all probed on
  2026-12-19.
- Every layer has datayear = 2023 and a single stateid equal to the state FIPS
  code. Both are checked on every downloaded row.
- The portal items are `access = public`. Their owner is the FHWA HPMS contact
  named on the data.gov record. The official NTAD distribution
  (https://doi.org/10.21949/d5qb-rw68, BTS item 483bd180fe814872b82a66dbf65e25f0)
  is a file geodatabase with "HPMS data for each state as an individual
  feature class". The hosted layers are those per-state feature classes as a
  queryable service, so only the needed attributes are downloaded (~190 MB
  gzip JSON in total, instead of the full geodatabase with geometry).

## License

- data.gov record "BETA - Highway Performance Monitoring System 2023"
  (publisher FHWA): `license: https://creativecommons.org/publicdomain/zero/1.0/`.
- NTAD ISO metadata, `USDOT_BTS_NTAD_HPMS_2023.xml` (this is the data.gov
  identifier). Its useLimitation reads: *"This NTAD dataset is a work of the
  United States government as defined in 17 U.S.C. § 101 and as such are not
  protected by any U.S. copyrights. This work is available for unrestricted
  public use."* Its accessConstraints field reads `otherRestrictions`, with
  otherConstraints *"Access Constraints: unrestricted"*.
  `download.sh` saves this XML and checks that the useLimitation text is
  present.
- Caveats on data.gov: the record also shows `accessLevel: non-public`,
  `rights: otherRestrictions` and a "BETA" label.
  - `otherRestrictions` is the ISO 19115 code meaning "see otherConstraints",
    and that field says "unrestricted".
  - `non-public` contradicts the record's own CC0 license, the public-domain
    statement, and the facts: the services answer anonymous requests and the
    portal items are public.
  - "BETA" marks a preliminary release of the 2023 data, not a usage
    restriction.
  - Attribution requested by BTS: "Acknowledgment of the Federal Highway
    Administration (FHWA) and the Bureau of Transportation Statistics (BTS)
    [distributor]."

## Download (`download.sh`)

1. Fetch the Hosted services listing, the NTAD XML, and the 52 layer JSONs.
   Check that every pinned service exists. Check field types: `aadt` must be
   Integer, or String in AL and VA; objectid must be the OID; pagination must
   be supported.
2. For each layer, compare live `returnCountOnly` counts (all features, and
   non-null AADT) with the pinned values. A mismatch fails the download, since
   it means the upstream data changed.
3. Page with an objectid keyset:
   - `where=<filter> AND objectid > <last>`, `orderByFields=objectid`,
     `resultRecordCount=10000`, `maxRecordCountFactor=5`.
   - Attributes only: `objectid,routeid,beginpoint,endpoint,aadt,datayear,stateid`.
   - objectid is unique, so pages cannot skip or duplicate rows. This avoids
     the offset-pagination hazard of sorting by non-unique `routeid,beginpoint`.
4. Each page is stored gzip-compressed as served and validated before it is
   kept. The checks:
   - valid JSON with no `error` object (ArcGIS returns errors with HTTP 200);
   - the exact attribute set;
   - objectid strictly increasing across pages;
   - datayear and stateid as pinned;
   - the aadt type.

   Failed pages are retried with backoff. A re-run re-validates cached pages
   and resumes after the last good one.
5. Per-layer and grand totals must equal the pins: 10,085,088 rows.

Filters: `aadt IS NOT NULL`. The AL and VA layers store aadt as text, with
the literal string `'NULL'` for missing values, so they also get
`AND aadt <> 'NULL' AND aadt <> ''`.

## Build (`build.sh`)

For each layer:
1. Parse all pages strictly. AL/VA strings must be plain decimal digits.
2. Check the row count and objectid uniqueness again.
3. Sort locally by (routeid in code-point order, beginpoint with null first,
   objectid).
4. Drop `aadt == 0` rows; their count must equal the pinned count.
5. Drop exact duplicate section rows, i.e. rows with the same (routeid,
   beginpoint, endpoint, aadt), keeping the lowest objectid. The count must
   equal the pinned `expected_dup_rows`.
6. Write `samples/<id>/hpms_section_aadt_u32/<ST>.bin` as uint32 LE.

`filtered/<id>/build_stats.json` records, per state, the dropped null and zero
counts, the number of routes, exact duplicate (routeid, beginpoint, endpoint)
rows, overlapping intervals, values above 65,535, distinct values and mean
run length.

## Missing-value and record policy

- Null AADT (and `'NULL'` strings): excluded and counted. There are
  10,085,088 non-null of 18,421,570 features. Many states report AADT only
  on part of the network, such as Federal-aid and sample sections, so the
  non-null share varies by state.
- `aadt == 0`: 230 rows (DC 61, NY 70, VA 60, IA 32, OR 5, WA 2). These are
  dropped as non-measurement placeholders. A public road section in the AADT
  inventory with zero daily traffic is a coding artifact.
- Exact duplicate section records are collapsed to one: 116,807 rows. In
  every duplicate group of every state, routeid, beginpoint, endpoint and
  aadt are all identical, so the copies add no information.
  - **SD:** the layer holds every section exactly twice. 229,994 non-null
    rows form 114,997 identical pairs, with objectids from interleaved ranges,
    so the layer looks double-loaded. Keeping the copies would turn the SD
    sample into an `AABBCC…` stream.
  - Smaller counts: AL 69, MS 24, NC 1,706, SC 11.
  - Per-layer counts are pinned in `states.tsv` (`expected_dup_rows`). Build
    and verify check them independently.
- Partially overlapping route intervals that are not exact duplicates are
  kept as published, e.g. concurrent routes (AL has 15 such rows, MS 1).
  They are counted in `build_stats.json`.
- Not mixed in: `aadt_single_unit`, `aadt_combination`, `future_aadt`.

## Character of the data

- Heavy-tailed integers from about 1 to about 4×10^5. The maximum is 397,000
  in GA and 386,600 in CA. Several percent of values exceed 65,535, so 16
  bits are not enough.
- Values sit on mixed rounding lattices: states round counts to the nearest
  10, 100 or 1000 differently.
- In route/milepoint order, AADT forms piecewise-constant runs (mean run
  length about 8–12 in the self-test states), because a traffic count covers
  several consecutive sections.
- Section granularity is state-specific. For example, AL submits mostly
  fixed 0.1-mile pieces. This is the native submission structure.

## Scope

52 samples, 9,968,051 values, 39,872,204 bytes. Sample sizes range from
about 10.9 k values (DC) to 1.0 M (PA); the median is about 109 k.

## Verify (`verify.sh`)

Verify re-derives every sample independently (its own JSON walk, filter and
sort) and compares the bytes. It also checks:
- index fields and file sizes;
- index min/max and sha256;
- at least 1,000 values and at least 100 distinct values per sample;
- no constant sample, no value covering 80% or more of a sample, no zeros;
- the pinned zero and exact-duplicate drop counts;
- unique sample hashes;
- that some values exceed 65,535;
- manifest `sample_count` and `total_size_bytes`.
