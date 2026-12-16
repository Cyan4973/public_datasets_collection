# NREL NSRDB GOES v3.2.2 cloud-type codes int8 development

## Outcome

Accepted `nrel_nsrdb_goes_v322_cloud_type_codes_i8` from the official NREL
NSRDB GOES aggregated v3.2.2 file for 2010.

This is the first satellite cloud-type classification family in the corpus.
It is distinct from the accepted `nrel_nsrdb_vietnam_2016_hourly_ghi_i16`,
which reads a different file in the same bucket (`vietnam/vietnam_2016.h5`)
holding irradiance, not cloud type. It is also distinct from the categorical
weather families already collected:

- Cloudnet radar/lidar target classes (a ground-based time-height grid);
- FMI radar hydrometeor classes (PPI raster);
- MRMS precipitation flags (CONUS raster);
- DWD present-weather ww and okta cloud-cover codes (synoptic observer codes).

## Source and rights

- Source: `https://nrel-pds-nsrdb.s3.amazonaws.com/GOES/aggregated/v3.2.2/nsrdb_2010.h5`
- Size: 1,599,024,650,686 B, last modified 2025-04-12
- ETag: `"2cd10cd923a20d7435752093a215a1e4-5957"`
- Access: anonymous HTTPS, byte ranges only, with If-Match pinned to the ETag
- Downloaded: 476,587,728 B in 586 range files
  - 225 chunks of 2,000,000 B
  - about 21 MB of HDF5 metadata and B-tree nodes
  - 3.25 MB of `/meta` rows and 0.44 MB of `/time_index`
- License: CC BY 3.0 US. The AWS Open Data Registry entry
  `datasets/nrel-pds-nsrdb.yaml` states "License: Creative Commons Attribution
  3.0 United States License" for the root bucket `arn:aws:s3:::nrel-pds-nsrdb/`.
  This is the same basis as the accepted Vietnam GHI recipe.
- Attribution: NREL / NSRDB, Sengupta et al. (2018), RSER 89:51-60.

## Shape and conversion

`/cloud_type` is a native signed int8 HDF5 dataset:

- shape [17520 time, 2,018,267 site], chunked [2000, 1000];
- no filters, scale_factor = psm_scale_factor = 1;
- `data_source` = UW-GOES;
- code table -15 N/A, 0 clear .. 12 smoke.

Chunk addresses come only from the 18,171 leaves of the version-1 chunk
B-tree. The resolved chunk list is pinned by sha256 `e04a8f80…`.

Each natural record is one grid site's complete 2010 half-hourly series
(17,520 codes). It is gathered from its column across the 9 time chunks. The
last chunk is truncated to rows 0..1519, and its zero fill tail is checked in
all 25 last chunks. Values are written unchanged as raw int8.

Selection is fixed: site-chunk columns c = 40 + 80i (i = 0..24) and in-chunk
offsets 3, 9, …, 999 (stride 6). That gives 4,175 candidates.

Site policy, applied in gid order:

- drop a site whose N/A share is above 0.80;
- drop a constant site;
- drop a site byte-identical to an earlier kept site;
- drop a site that agrees with an earlier kept site of the same column at 95% of steps or more.

The policy removed 3 exact and 42 near duplicates. Forty-one of them are
high-latitude disk-edge cells, where one GOES pixel is copied into several
4-km cells.

## Accepted output

- Candidate sites: 4,175
- Excluded: 45 (3 duplicate, 42 near-duplicate, 0 N/A, 0 constant)
- Primary samples: 4,130
- Primary values: 72,357,600
- Primary bytes: 72,357,600
- Sample size: 17,520 values each (min = median = max)
- Spatial span: 20.99 S to 59.97 N, 151.78 W to 42.06 W. By country: US 1150,
  Canada 929, Brazil 795, no country 355, Mexico 222, Peru 174, others.
- Codes present: 0-4 and 6-10. -15, 5, 11 and 12 are absent.
- Code shares: clear 33.3%, cirrus 19.1%, super-cooled water 14.5%,
  water 9.7%, probably clear 8.4%, overlapping 7.2%, opaque ice 6.0%,
  fog 1.6%, overshooting 0.18%, unknown 0.05%.
- Per-site mode share: median 0.35, max 0.82.
- Aggregate decoded SHA-256 (samples in gid order):
  `1f38b9501a93cc82c92459640d557c2b4ac4acb39a38d78583b353df35dc83ff`
- Strict v2: OK.
  - Nearest family: `opendata_bcn_bicing_station_bikes_available_u8:ebikes_available_u8`
    (fdist 0.265, d_bf 0.29, c_top3 0.30).
  - best_bf 4.21, top op `zl.tokenize_numeric_sorted`, production gap -4.68%.
  - No redundant, sibling, fill or interleave warnings.

Caveat: some values may have been gap-filled by NSRDB. The sibling
`cloud_fill_flag` marks them; it is not emitted, and this is disclosed in the
README.

## Judge checks

- `python3 tools/autocollect/gate.py`: PASS with no warnings.
- `bash verify.sh` re-run by the judge passed: 4,130 samples, 45 excluded,
  18,171 leaves. verify.py independently re-walks the full B-tree, re-decodes
  with struct, re-applies the site policy both ways, and checks the index and
  manifest totals.
- Build is local-only: no network calls in `scripts/`. `h5range.py` is
  byte-identical to the copy in the accepted Vietnam recipe.
- Independent raw re-gather of 6 random gids from the range files using the
  `plan.json` addresses: all byte-identical to the samples.
- Over 300 random samples, distributions are natural:
  - 8-10 distinct codes;
  - 1,651-7,089 runs per site, max run 42-644 steps;
  - zlib-9 ratio 3.5-9.6.
- Diurnal UTC-slot histograms show no constant night fill. Runs of 96 steps or
  more are almost all clear (code 0).
- Agreement: random pairs 0.19 at the median (max 0.38). Over all 339k
  same-column kept pairs, 51 pairs (36 sites, 0.9%) are at 0.90-0.949, mostly
  near 20 S, and none reaches 0.95.
- License evidence opened directly: the AWS registry yaml applies CC BY 3.0 US
  to the root bucket.
- Novelty: no same type, instrument or archive families, and no downstream
  hits for cloud_type, PATMOS or CLAVR. `novelty.py --url` crashes ("Invalid
  IPv6 URL") on a malformed URL in another recipe, so it was run through a
  scratch wrapper that skips bad URLs; the tool needs a fix.
