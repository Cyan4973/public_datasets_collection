# ISCCP H-series HXG IR cloud-top pressure uint8 development

## Outcome

Accepted `ncei_isccp_h_hxg_ir_cloud_top_pressure_codes_u8` from the NOAA NCEI
ISCCP H-series Climate Data Record (HXG v01r00, global 0.1-degree, 3-hourly
pixel-level product).

This is the first ISCCP or cloud-top-property retrieval in the corpus. The
categorical cloud products already present are different things:
`nrel_nsrdb_goes_v322_cloud_type_codes_i8` is a cloud-type class map and
`cloudnet_juelich_target_classification_u8` is a profile target class. This
recipe emits a pressure-ordered, physically quantized retrieval lattice of
about 240 levels. Novelty kind: new source. Strict v2 verdict: OK. The
nearest family is `tr_ood:olci_wfr_chl_oc4me_log10_code_u8` at fdist 0.262,
d_bf 0.25, c_top3 0.33, so it is not a clone.

## Source and rights

- Source: NCEI archive
  `www.ncei.noaa.gov/data/international-satellite-cloud-climate-project-isccp-h-series-data/access/isccp/hxg/`
- Files: 72 pinned HXG files (`ISCCP.HXG.v01r00.GLOBAL.YYYY.MM.01.0000.GPC.10KM.*.nc`).
  `sources.tsv` holds each file's name, size and listing modification time,
  and is itself pinned by SHA-256 (`c00a776c...`).
- Upstream size: 2,700,746,543 bytes of complete files. Only HTTP byte
  ranges are fetched: 214,289,059 bytes.
- DOI: 10.7289/V5QZ281S
- License: NOAA CDR Use Agreement 01B-29: "the CDR data sets are
  non-proprietary, publicly available, and no restrictions are placed upon
  their use". Citation and acknowledgement are requested, and both are in
  the manifest. Every file also carries the global attribute
  `license = 'No constraints on data access or use.'`, which download, build
  and verify all require verbatim.

NCEI publishes no per-file checksums. Integrity rests on:

- HTTP 206 responses with the pinned total size and Last-Modified time;
- the HDF5 lookup3 checksums of the metadata blocks;
- the pinned SHA-256 of the `pretab` table;
- the zlib adler32 trailers of the chunks;
- a local `pieces.sha256`.

## Shape and conversion

Each natural record is one HXG file. A sample is the complete `iprs`
variable: uint8 standard counts, 1800 x 3600, row-major, rows south to north
(-89.95 to +89.95), columns eastward from 0.05 degrees.

Conversion steps:

1. Fetch byte ranges: a 256 KiB head, a 64 KiB tail and the four iprs
   deflate chunks of 900 x 1800.
2. Paste the ranges into a zero-filled image of the pinned file size.
   Overlapping ranges must agree.
3. Parse the image with the repository's pure-stdlib `h5lite`, imported, not
   copied.
4. Inflate each chunk to exactly 1,620,000 bytes and paste it at its element
   offset.

Values are copied exactly. The count-to-hPa table (`pretab`) is documented,
not applied: 5, 4 and 3 hPa per count; 0 = 10 hPa, 242 = 1013 hPa,
246 = 1025 hPa; 247..254 have no pressure value. Fill 255 is kept in place.

Sibling variables of the same files (`vprs`, `itmp`, `tau`, ...) are
excluded.

## Accepted output

- Primary series: `isccp_hxg_iprs_0000utc_u8` (uint8, native_numeric)
- Primary samples: 72 (00:00 UTC on the 1st of Jan/Mar/May/Jul/Sep/Nov, 2005-2016)
- Primary values and bytes: 466,560,000
- Sample size: 6,480,000 values each (minimum = median = maximum)
- Distinct codes: 231-242 per map, 242 across the family
- Valid code range: 4..244; no-value codes 247..254: 0 occurrences
- Fill 255: 0.986% overall (per map min 0.398%, median 0.679%, max 3.997%)
- Top code: always 242 (1013 hPa, clear ocean), 17.7-24.6% of a map, 20.86% overall
- Contributing satellites: 6-7 per file
- Download: 214,289,059 bytes of byte ranges

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed. It ran the selftest,
  then re-derived all 72 samples (raw B-tree leaf parse, streamed inflate,
  row-wise stitch) and compared them byte for byte with the samples. It also
  re-checked the policy rules, the index fields and the manifest totals.
- **Build is local:** `build.sh` reads only local pieces; there is no
  network code in `isccp.py`.
- **Code table:** I decoded `pretab` from the 2010-01-01 pieces with the
  recipe's own parser and confirmed the anchors and step histogram (201 x 4,
  38 x 5, 7 x 3 hPa).
- **Physical plausibility and orientation:** I took the 21x21 neighbourhood
  median and maximum at known places, converted to hPa:
  - Tibet: about 520-548
  - Antarctic plateau: about 550-610
  - Greenland ice sheet: about 630-700
  - Sahara: about 920
  - Arctic and clear equatorial Pacific: 1013

  So rows really run south to north and columns east from 0.
- **Row profile:** row 0 (-89.95) is 99.4% fill. Runs lengthen toward the
  poles because the native product replicates pixels in longitude there.
  Mean run is 2.1 at the equator and 3.1 overall.
- **Compressibility:** zlib-9 ratio 2.40, lzma 3.10.
- **Near-duplicates:** any two maps (including the same month in different
  years) agree on only 11-19% of cells, mostly clear-ocean 242, so there are
  no near-duplicates.
- **License:** I opened UseAgreement_01B-29.pdf myself; it names the ISCCP
  H-Series CDR and its open-data clause covers the data sets. Grep finds no
  credentials in any script.
- **Novelty:** `novelty.py --terms` and the breadth-key lookups return no
  hits outside this candidate. `--url` crashed on an unrelated corpus URL
  (urlparse IPv6 error), so I grepped instead: `datasets/` manifests,
  `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` contain no
  ISCCP entry besides this candidate, and neither does the downstream
  `transformer/source_data/u8`.
- **Volume:** 72 samples at 467 MB is the cap-limited subset (6.48 MB per
  map). It exceeds the 50+ desirable sample count and the ~100 MB downstream
  sub-sample.
