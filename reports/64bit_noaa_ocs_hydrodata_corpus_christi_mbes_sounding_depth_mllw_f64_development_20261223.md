# NOAA OCS hydrodata Port of Corpus Christi multibeam sounding depth (MLLW) float64 development

## Outcome

Accepted `noaa_ocs_hydrodata_corpus_christi_mbes_sounding_depth_mllw_f64`. The family is the per-sounding seabed elevation relative to Mean Lower Low Water, in metres with negative values below MLLW, of the qualified multibeam channel and berth condition surveys that the Port of Corpus Christi Authority delivers to NOAA's Office of Coast Survey. It is distributed through NOAA Open Data Dissemination in the public bucket `s3://noaa-ocs-hydrodata-pds`.

There is no 64-bit bathymetric sounding family yet. The modality exists locally at other widths and from other archives:
- EM300 'D' datagram depth codes (u16, NCEI);
- EM304 kmall #MRZ (f32, NODD dcdb);
- GEODAS smooth-sheet decimetres (i16, NCEI);
- the BlueTopo 4 m raster (f32).

This recipe is the datum-reduced, navigation-qualified per-point deliverable, so it counts as new content in a known modality. Strict v2 measures it STRONG.

## Source and rights

- Registry entry: <https://registry.opendata.aws/noaa-ocs-hydrodata/>. STAC items are at `Qualified/<id>/<id>.json` and data assets under `03-Staging/Qualified/<id>/`.
- Selection from the 2026-12-23 listing (`scripts/discover.py`): `Source Institution == Port of Corpus Christi`, `Data License Type == CC-BY-4.0`, and an `<id>_MB_MLLW_1of1.parquet` asset. That gives 191 candidate surveys, reduced to 94 after the exclusions below.
- Pins: 94 GeoParquet files, 61,220,300 bytes (186,898 to 1,270,292 B each). Each is pinned by size, sha256 (equal to the STAC asset `SHA256`) and S3 ETag md5 in `surveys.tsv`.
- License: every one of the 94 STAC items states `"Data License Type": "CC-BY-4.0"`, and `download.sh` re-checks this per item. The bucket registry entry adds: "NOAA data disseminated through NODD are open to the public and can be used as desired" and "Qualified data is cleared for application to the navigation products and for public distribution without restriction."
- Attribution: Port of Corpus Christi Authority via NOAA OCS / NODD.
- Access is anonymous HTTPS with no credentials. No personal data.

## Shape and conversion

- One natural record is one survey (E-number). A sample is the Z member of every WKB PointZ in the survey's geometry column, in stored row order.
- The column is decoded with a pure-stdlib reader: thrift footer, snappy, a PLAIN BYTE_ARRAY dictionary page (capped at 32,768 entries), DATA_PAGE v1 RLE_DICTIONARY pages and PLAIN fallback pages.
- The emitted bytes are bytes 21..29 of each 29-byte little-endian ISO PointZ (type 1001), unchanged. Nothing is sorted, rescaled, re-rounded or sign-flipped.
- Value policy (fatal):
  - finite Z in [-40, 5] m, exactly on the 0.001 m lattice;
  - survey median below 0;
  - CRS EPSG:6343, and X/Y extent equal to the geo bbox;
  - decoded extremes equal to the footer statistics, and row count equal to the footer;
  - `local_step_fraction >= 0.5`;
  - 0.1 ft `ft_lattice_share < 0.5`.
- Excluded whole and listed in `excluded_surveys.tsv`:
  - 1 re-issue (E00288, superseded by E01622);
  - 3 surveys off the mm lattice (unrounded feet × 0.3048);
  - 56 surveys stored as a random spatial permutation (`local_step_fraction` 0.002-0.021, against 0.826-0.925 kept);
  - 37 surveys on the 0.1 ft lattice rounded to mm (share 0.978-0.988, against 0.094-0.103 kept).

## Accepted output

- Primary samples: 94 (2023: 8, 2024: 4, 2025: 57, 2026: 25)
- Primary values: 2,984,693
- Primary bytes: 23,877,544 (little-endian IEEE-754 float64)
- Values per sample: min 8,673, median 30,383.5, max 64,461. The largest sample is 2.16% of the output.
- Z range: -19.672 to -0.582 m, all negative, all exact mm decimals. Distinct values per survey: 1,257-1,862.
- Pages decoded: 94 dictionary, 94 RLE_DICTIONARY, 39 PLAIN fallback.
- Strict v2 (driver):
  - verdict STRONG, best_bf 8.64, top op `zl.tokenize_numeric_sorted`, transformer gap -6.89%;
  - nearest family `local:hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64:reach_vertex_lon_f64` (fdist 0.418, d_bf 0.309, c_top3 0.309);
  - no redundant series, sibling clones, fill warnings or interleave warnings.

## Caveats recorded at acceptance

1. **Lattice characterization.** The recipe calls the kept regime a "metric ~1 cm grid". The judge found that 97.5-99.1% of distinct values in every kept survey sit within 0.5 mm of the 0.01 ft (3.048 mm) lattice, against about 33% by chance, with roughly every third 0.01-ft step occupied. The data are effectively ~1 cm resolution passed through 0.01 ft and rounded to mm, which explains the 9/12/10/13 mm distinct-gap pattern. All 94 surveys share this signature, so the series has one lattice. The excluded 37 surveys use the 10x coarser 0.1 ft lattice (about 30.5 mm steps), a different scale and therefore correctly a different regime.
2. **Overlapping provider deliverables.** E00285 (Oil Dock 5, 2025-03-05) and E01619 (Oil Dock 5, 2026-02-17) are 100% point subsets of E00666 and E01628 (Oil Dock 9 & 10). E01507/E01512, E00275/E00280, E00645/E00646 and E01673/E01672 share 20-55% of the smaller survey's soundings. In total 54,285 soundings (1.8% of values) appear in two samples. They are stored in a different interleaved order: the longest common ordered run is 9-71 values and no sample is a byte substring of another. So the byte streams are distinct sequences, and the redundancy is about 1% for the two wholly contained surveys.
3. Each file starts with a scattered head (about the first 12-17% of rows) followed by smooth along-line runs at about 1 m spacing. Head and tail point sets are disjoint and spatially interleaved, so this is the writer's stored order of one point set, not a concatenation.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings (values 2,984,693, bytes 23,877,544, 94 samples, median 30,383.5).
- `bash staging/<id>/verify.sh`: selftest ok, then `verify_ok samples=94 values=2984693 bytes=23877544 median_values=30383.5`.
- `build.sh` reads only the local downloads and STAC copies. The download log shows 94 surveys and 61,220,300 bytes, and the downloads directory holds exactly 94 parquet + 94 STAC + the registry YAML.
- Bytes: decoded all 94 samples with `struct`, checking range, sign, mm exactness, distinct counts, mode share (at most 0.0192), adjacent repeats (0.027-0.106), zlib -9 ratio (4.04-5.10) and float32-exact share (at most 0.08%, so not widened f32). The per-survey lattice tests used the 0.01 ft share, the 0.1 ft share and the gap histograms.
- Conversion: re-walked the geometry pages of E00273, E01685, E00666 and E01617 independently. The dictionary indices are exactly 0..k-1, with PLAIN fallback rows following, so dictionary order equals stored order. XY trajectory analysis confirms the along-line order: median step about 1 m and 1-2% jumps after the head.
- Duplicates: built a global (x, y, z) WKB map over all 94 decoded surveys (found the overlaps above) and checked ordered-run lengths and byte-substring containment.
- Rights: inspected all 94 STAC items (94/94 CC-BY-4.0, Port of Corpus Christi) and the registry YAML license text. Scripts contain no credentials.
- Novelty: `novelty.py --terms` (hydrodata, ocs-hydrodata, Corpus Christi, MLLW, sounding) and the `--type/--instrument/--archive` query found no same-archive or same-instrument family. `--url` crashes on any input (tool bug, `Invalid IPv6 URL`). Labeled `new_content_same_modality`, consistent with the EM300 precedent.
