# cern_opendata_atlas_jetset_track_silicon_hit_counts_u8

Per-track **silicon hit counts** (pixel and SCT) of
reconstructed charged-particle tracks in Geant4-simulated ATLAS ttbar jets
(13.6 TeV), from the JetSet flavour-tagging release on the CERN Open Data
Portal (record 93940, "ATLAS $t\bar{t}$ simulation for ML-based jet flavour
tagging (JetSet)", ATLAS-FTAG-2023-05). This is Monte Carlo simulation, not
collision data.

Two 8-bit series, aligned value for value. Each one is the native one-byte
member of the `tracks` compound dataset:

| series | source member | type | built range | built mode (share) |
| --- | --- | --- | --- | --- |
| `pixel_hits_u8` | `numberOfPixelHits` @4 | uint8 | 0..11 | 4 (54.2%) |
| `sct_hits_u8` | `numberOfSCTHits` @7 | uint8 | 0..20 | 8 (47.7%) |

(Figures from the full build, 915 chunks, 14,249,512 valid tracks; per-value
histograms are in `ingest_stats.json`.)

## Source

- Record: <https://opendata.cern.ch/record/93940>, API
  <https://opendata.cern.ch/api/records/93940>, DOI
  `10.7483/OPENDATA.ATLAS.QG8W.TO8P`, type Dataset / Derived, Simulated,
  ATLAS collaboration, 2025.
- File: `mc-flavtag-ttbar-small.h5`, 3,055,139,850 bytes, `adler32:8d7e9098`,
  fetched by HTTP Range from
  `https://opendata.cern.ch/eos/opendata/atlas/datascience/ATLAS-FTAG-2023-05/`.
  The record's `root://eospublic.cern.ch` URIs are not used.
- Not used: `mc-flavtag-ttbar-medium.h5` (13.9 GB), `-large.h5` (90.8 GB),
  and the `eventwise`, `jets` and `truth_hadrons` datasets.
- Documentation: <https://gitlab.cern.ch/atlas/open-data/transforming-jet-flavor>,
  arXiv:2505.19689.

## License

The record JSON carries `"license": {"attribution": "CC0-1.0"}`. The portal
terms of use (<https://opendata.cern.ch/docs/terms-of-use>) agree: "All
metadata and datasets in the CERN Open Data Portal are made available under
the terms of the CC0 waiver." The usage text asks publications to cite the
record and the GN2 paper. `download.sh` stops if the license field changes.

## File layout (probe 2026-12-24)

HDF5 superblock v0, 8-byte offsets, v1 object headers. The root group has
`eventwise` @800, `jets` @1,823,431, `tracks` @37,783,877 and
`truth_hadrons` @294,453,560. `/tracks` has:

- dataspace (5,619,475 jets, 40 track slots), maxdims (unlimited, 40);
- a compound datatype of 76 bytes with 36 members: 9 uint8 hit counts, int8
  `GN2v01_trackOrigin` and `GN2v01_vertexIndex`, int32 truth labels, f16/f32
  kinematics, and the `valid` enum {FALSE=0, TRUE=1} over int8 @75;
- a v3 chunked layout with chunks of 2,048 x 40 x 76 bytes and a v1 B-tree at
  37,786,821 (level 1, 49 leaves, 2,744 chunks);
- filter pipeline DEFLATE level 7 **only**. The exact pipeline bytes are
  pinned, so a shuffle, fletcher32 or any other filter is fatal.

Chunks are about 0.89-1.0 MB compressed and 6,225,920 bytes inflated. The last
chunk (index 2743) holds only 1,811 jets (5,619,475 = 2,743 x 2,048 + 1,811)
and is never selected.

Within each jet the valid tracks always occupy a leading prefix of the 40
slots (`build` counts violations in `valid_slots_outside_leading_prefix`; the
count was 0 on the probe). The publisher's dumper sorts them by **descending
lifetimeSignedD0Significance** (1,971 of 1,971 jets with at least 3 tracks in
chunk 0). Padding slots are not zero: they hold the HDF5 fill values (NaN for
the f16 members). The `valid` flag removes them.

## Natural record and scope

A jet holds about 7.7 valid tracks (from 0 to about 30). That is far below
the 1,000-value median floor, so one jet cannot be a sample. The smallest
self-contained unit the publisher stores is one HDF5 chunk: 2,048
consecutive jets x 40 slots, compressed and indexed as one B-tree entry. Each
sample is the valid tracks of one stored chunk, about 14.8k-16.2k values. The
chunk is a fixed upstream storage unit, not a local concatenation chosen to
pass the floor. Precedents for stored-block samples over tiny records are the
GIAB BGZF-block and DANDI chunk-row recipes. `natural_record_kind` names it
`jetset_tracks_hdf5_chunk_2048_jets_valid_tracks`.

Scope: every 3rd complete chunk (`chunk_index` 0, 3, ..., 2742), **915
chunks = 1,873,920 jets**, spread evenly over the whole small file. The
realized build holds 14,249,512 valid tracks, so 14,249,512 bytes per series
and 28,499,024 bytes in total (1,830 samples). The download is 852,000,306
bytes of compressed chunks plus about 215 KB of metadata. Taking every chunk would need 2.55 GB, about 3x
the download time on a server that gives about 0.1-0.3 MB/s per connection,
and would only add more of the same regime. The stride keeps the run well
inside the driver's time limit.

## Why these members and not others

- Pixel and SCT hits come from different subdetectors with different
  supports and modes (pixel mode 4, SCT mode 8, because each SCT layer gives
  two stereo hits). They are not symmetric siblings. Strict v2 on the full
  build finds no sibling clone and no corpus clone (nearest fdist: pixel
  0.255 to a Hyperliquid order-count u8 family, SCT 0.238 to total cloud
  cover in okta; verdict OK).
- `GN2v01_trackOrigin` (int8 @9) was emitted in an earlier draft and then
  **dropped**. It is a model-predicted categorical class (argmax of GN2's
  per-track origin head, FTAG scheme 0..7), not a measurement. On the full
  build it nearly cloned `total_cloud_cover_okta_u8` under Strict v2
  (fdist 0.126 < 0.15, d_bf 0.029 < 0.05; only c_top3 0.111 against 0.10
  kept it from being flagged). Its offset is still parsed and pinned as part
  of the datatype check.
- Left out: `GN2v01_vertexIndex` (an opaque per-jet cluster id), the
  near-degenerate members (innermost-layer hits: one value has 85%; the
  shared and split hit counts), the `valid` flag itself, the int32 truth
  labels and the f16/f32 kinematics (other widths).

## Conversion

1. `download.sh` validates the record JSON (identity, CC0-1.0, file size and
   checksum). It then iterates `jetset_tracks.py plan`, which walks
   superblock -> root symbol table -> `/tracks` object header -> chunk
   B-tree from range-fetched nodes and asks for missing nodes (exit 3)
   until the walk converges (4 rounds). The plan pins the root membership,
   shape, chunk shape, filter pipeline bytes, datatype sha256 and member
   offsets (re-parsed from the compound datatype message), plus the sha256
   of the 2,744-chunk inventory and the compressed total. It then fetches
   the 915 selected chunks, one file each, with 4 parallel curl calls.
   Every response must carry the exact `Content-Range` and match the B-tree
   size. Finished chunks are skipped on a re-run. `inventory` inflates
   every chunk (6,225,920 bytes, complete zlib stream), checks that `valid`
   is in {0,1}, and records per-chunk sha256.
2. `build.sh` re-walks the metadata, compares it with the stored
   inventories, re-checks the chunk sha256 and inflates each chunk. It
   extracts each member with a strided byte slice filtered by the valid
   mask (`itertools.compress`) and writes
   `samples/<id>/<series>/chunk_NNNN_jets_NNNNNNN.bin`. The index rows
   carry the chunk index, jet offset, file offset, stored-type min/max,
   mode value and share, distinct values and sha256.
3. `verify.sh` re-derives every sample independently with a per-record
   `struct` unpack, jet by jet and slot by slot. It compares sample bytes,
   every index field, the ingest stats and the manifest scope.

Fatal checks in both paths: `valid` outside {0,1}; pixel > 30 or SCT > 40 (signs of a misdecode); fewer than 5,000
valid tracks in a chunk; a constant sample; a duplicate sample payload; a
series whose top value holds >= 80% of values; too few distinct values.

## Caveats

- Monte Carlo simulation (Geant4 full detector simulation plus ATLAS
  reconstruction), not measured collision data.
- The hit counts are peaked small integers with low entropy (H0 about 1.9
  bits for pixel and 2.4 bits for SCT).
- The download-to-kept ratio is about 20:1, because the 76-byte records are
  inflated whole. No leaner source exists: the members are only available
  through the compound chunks.
