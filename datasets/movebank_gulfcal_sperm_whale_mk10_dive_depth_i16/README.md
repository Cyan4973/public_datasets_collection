# movebank_gulfcal_sperm_whale_mk10_dive_depth_i16

Sperm whale dive depth at 1 Hz from implanted Wildlife Computers MK10 PAT
based tags (the publication calls them Advanced Dive Behavior tags). The
whales were tagged in the Gulf of California in 2007-2008. The source is the
Movebank Data Repository package doi:10.5441/001/1.rj857167 (Irvine, Mate,
Palacios & Follett 2019), released under **CC0 1.0**.

- One sample per tag deployment (`tag-local-identifier` +
  `individual-local-identifier`). A sample holds the deployment's complete
  published `bar:barometric-depth` series in timestamp order.
- Values are the published integer metres (`-64.0` becomes `-64`), stored as
  little-endian **int16**. The source sign convention is kept: negative below
  the surface, small positive values (+3..+5 m sensor offset) at the surface.
- There is no scaling, offset correction, smoothing, resampling or gap
  filling.

## Source

| file | bitstream | size | MD5 |
|---|---|---|---|
| `...-accessory.csv.zip` | `a5dc3831-4e4e-44b3-b02b-a7caa129af9e` | 46,329,250 | `2076f8136d3e4c18c84ba221508fa939` |
| `...-reference-data.csv` | `c1081457-feb3-4caf-8c21-6ca0d9efd8bd` | 5,177 | `e16b1f0dfedb9ce57c722bb0bce2eb82` |
| `README.txt` | `d9aab70e-a3cf-4c9a-9ce4-71dc148ce94a` | 10,153 | `224ca728348e1a95bc1ae09afe050a99` |

The recipe also fetches the DSpace item JSON and bundle JSON. They are used to
check the license, the DOI and the bitstream pins. The GPS file is not
fetched.

The zip has one deflate member, `Sperm whales Gulf of California
2007-2008-accessory.csv` (CRC32 `0x47ae8998`, 1,094,356,440 bytes
uncompressed), plus some `__MACOSX/` junk. The CSV has about 6.35 M rows and
these 9 columns:
`event-id, visible, timestamp, bar:barometric-depth, sensor-type,
individual-taxon-canonical-name, tag-local-identifier,
individual-local-identifier, study-name`.
The CSV is streamed and never extracted to disk.

License evidence:
- item metadata: `dc.rights` = `CC0 1.0 Universal`, with `dc.rights.uri` =
  `http://creativecommons.org/publicdomain/zero/1.0/`
- README: "Terms of Use: This data file is licensed by the Creative Commons
  Zero (CC0 1.0) license."

`check-meta` checks both on every download and every build.

## Pipeline

- `download.sh` fetches the item JSON, bundle JSON, README and reference data,
  and checks them (`check-meta`). It then fetches the zip: resumable, bounded by
  stall detection, MD5-pinned. Last, `check-zip` checks the zip's entries,
  pinned CRC and sizes. It streams the full member, so zipfile verifies the
  CRC, and it validates the header and the first 20,000 rows.
- `build.sh` runs a synthetic self-test, then `check-meta`, then `build`.
  `build` reads the CSV with zipfile plus `csv.reader`.
- `verify.sh` re-parses the CSV independently: it parses the central directory
  by hand, raw-inflates the member with zlib and checks the CRC32 and size,
  then splits lines on bytes with its own timestamp and depth parsers. It
  re-derives every sample byte and index statistic, enforces the floors and
  rejects degenerate series. It also checks `sample_count` and
  `total_size_bytes` against the manifest.

### Row policy (identical in build and verify)

- **Malformed rows** are dropped and counted, and the build fails above 1%.
  A row is malformed if it has the wrong field count, a bad timestamp, the
  wrong study or taxon, or a non-numeric event-id.
- **`visible=false` rows** and **empty-depth rows** are dropped and counted per
  deployment.
- **Rows outside the reference window** (deploy-on..deploy-off) are dropped and
  counted.
- **Depth values** that are fractional, non-decimal or outside int16 are fatal.
  Nothing is rescaled.
- **Duplicate timestamps**: the lowest event-id is kept, and the dropped rows
  are counted as same-value or conflicting. The build fails if they exceed 1%
  of a deployment.
- **Gaps are never filled.** A deployment stays one sample, and the index
  records the gap count, the missing seconds and the maximum step.
- **Per-deployment checks**: the build fails if a deployment has fewer than
  1,000 values, fewer than 10 distinct values, or a modal step other than
  1,000 ms.
- **Fill flag**: a deployment where one value covers at least 80% is flagged,
  not trimmed.
- **Deployment count**: the set of 10 deployments with depth rows is pinned
  exactly; any change is fatal. Reference deployments without depth rows are
  listed in `ingest_stats.json`.

## Scope

The reference data list 27 deployments, but only **10** of them have any rows
in the accessory (depth) CSV. The other 17 have none at all: their dive data
were presumably transmitted as summaries or never recovered as archives.
Those 10 are the whole natural population:

- 10 samples, 6,354,370 int16 values, 12,708,740 bytes
- 52,141 to 2,309,161 values per deployment (14.5 h to 26.7 days at 1 Hz),
  depth range -1502..+9 m
- no row is dropped by any rule (no invisible, empty, out-of-window or
  duplicate rows)
- one deployment (2007MX-MK10-05963) has 4 unfilled gaps that total 134 s
  (largest step 50 s); the other nine are gap-free

The tag id `MK10-00837` was reused on two different whales (2007 `4400837`,
2008 `4700837`). These are separate deployments.

## Novelty

This is a new quantity in the corpus: animal-borne pressure (dive) depth. The
4 accepted Movebank recipes use different sensors and studies: GLS light u8,
e-obs ACC u16, Intigeo wet count u8 and Lotek activity u8.
