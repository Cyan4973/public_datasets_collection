# cern_opendata_atlas_fastcalo_photon_voxel_energy_f32

Per-shower voxel energies of **Geant4 full-simulation single-photon showers in
the ATLAS calorimeter**, from the 2025 AtlFast3 re-voxelization released on the
CERN Open Data Portal (record 93941, "Photon showers in the ATLAS fast
calorimeter simulation: A voxelized dataset with minimized information loss and
improved ML models"). This is Monte Carlo simulation, not measured data.

Each sample is one shower: 5 sampling layers x 336 voxels = **1,680 native
little-endian float32** values, layer order 0, 1, 2, 3, 12. In the ATLAS
CaloCell sampling numbering these are the barrel presampler (0), the three EM
barrel LAr layers (1-3) and the first Tile barrel layer (12). Inside a layer the
336 voxels keep the source column order of the 'regular' alpha x radius binning
(geometry is in the `binstart_*` / `binsize_*` arrays, not emitted).

## Source

- Record: <https://opendata.cern.ch/record/93941>, API
  <https://opendata.cern.ch/api/records/93941>, DOI
  `10.7483/OPENDATA.ATLAS.8CT0.8CWA`, type Dataset / Simulated, ATLAS, 2025.
- File: `regular_dataset_full_val.hdf5`, 9,098,336,249 bytes, checksum
  `adler32:e51b16d7`, last-modified 2025-11-14, fetched by HTTP Range from
  `https://opendata.cern.ch/eos/opendata/atlas/software-2025/voxelization_3761/`
  (the `root://eospublic.cern.ch` URIs in the record are not used, and the
  eospublic HTTPS host fails TLS through the proxy).
- Not used: `regular_dataset_full_trn.hdf5` (the train split), and both
  `default_dataset_full_*.hdf5` files (the other, non-regular binning).
- Companion note: ATLAS PUB-NOTE ATL-SOFT-PUB-2025-003
  (<https://atlas.web.cern.ch/Atlas/GROUPS/PHYSICS/PUBNOTES/ATL-SOFT-PUB-2025-003/>,
  PDF on CDS record 2942061).

## License

The CERN Open Data Portal terms of use (<https://opendata.cern.ch/docs/terms-of-use>)
say: "All metadata and datasets in the CERN Open Data Portal are made available
under the terms of the CC0 waiver." Record 93941 is typed Dataset/Simulated and
has no record-level license field, so the portal-wide CC0 waiver for datasets
applies. The record's usage field asks: "If this dataset is used in a
publication, please cite this dataset record along with the accompanying
PUB-NOTE ATL-SOFT-PUB-2025-003." (The PUB-note web page itself is CC-BY-4.0.
That covers the note, not the data.)

## File layout (probe 2026-12-21)

HDF5 superblock v0, 8-byte offsets. The root group (v1 B-tree at 136, local
heap at 680, heap data near the end of the file) has 27 links: the
`energy_layer_{0,1,2,3,12}` datasets, `incident_energy`, `center_eta`, and
`binstart|binsize_alpha|radius_layer_*` [336] float32 geometry arrays.

| dataset | type | shape | chunk | filter |
| --- | --- | --- | --- | --- |
| `energy_layer_{0,1,2,3,12}` | IEEE f32 LE | [4,052,848, 336] | [15,832, 3] | DEFLATE level 9 only |
| `incident_energy` | IEEE f64 LE | [4,052,848] | [7,916] | DEFLATE level 9 only |

4,052,848 / 15,832 = 256 row blocks, and each row block of a layer is 112
column-strip chunks. In the file, the row-block-0 chunks of each layer sit back
to back (2.9-12.9 MB compressed per layer). The record abstract says
"1.5 M validation dataset", but the val file actually holds 4,052,848 rows.
This recipe uses only what the file contains.

## Scope

Row block 0, i.e. **rows 0..15,831 = 15,832 showers**. Upstream rows are
shuffled in incident energy (the first chunk spans 256 MeV to 4.19 TeV with
all values distinct), so the block is a fair mix of energies. The guidance is
about 100 MB per family, so one row block is enough. Two blocks would double
the file count (6,720-byte samples) without adding a new regime.

| series | samples | values/sample | values | bytes |
| --- | --- | --- | --- | --- |
| `atlas_photon_shower_voxel_energy_fraction_f32` | 15,832 | 1,680 | 26,597,760 | 106,391,040 |

Download: about 107 KB of 4 KiB metadata nodes, plus 6 coalesced ranges
totalling 36,003,982 bytes (the 562 chunks: 35,977,822 compressed bytes).

## Units / normalisation

There are no HDF5 attributes. The PUB-note PDF on CDS sits behind a bot
challenge, so the normalisation was checked empirically. Over all 15,832
built showers the per-shower voxel sum has median 0.972, mean 0.945, min
0.061 and max 1.809. The median is 0.950 for the 5,211 showers below 5 GeV and
0.968 for the 2,378 showers above 500 GeV, so the sum does not scale with
incident energy. The values are therefore **dimensionless energy fractions**
that sum to about 1 per shower, not MeV/GeV (the incident energies are MeV
values from 256 to 4.19e6). (An earlier probe on 1/8 of the column chunks
estimated median 1.07; the exact build values above replace it.) This is an
empirical reading, not a quote from the PUB note. `build.sh` records each
shower's exact sum (`voxel_sum` in the index, with min/median/max/mean in
`ingest_stats.json`).

## Sparsity (exact, from build)

Overall zero fraction: 0.676. Per layer: L0 0.896, L1 0.492, L2 0.373,
L3 0.739, L12 0.881. Median per-shower zero fraction by layer: L0 0.943,
L1 0.455, L2 0.262, L3 0.935, L12 0.994. The median per-shower zero fraction
over all five layers is 0.708, with a maximum of 0.998. That is below the
80% fill-warning level, so all five layers are kept for every shower and no
record is reshaped. There are no negative values and no duplicate showers.

## Conversion

1. `download.sh` validates the record JSON, then iterates
   `fastcalo_hdf5.py plan`. The plan walks superblock -> root symbol table ->
   object headers -> v1 chunk B-trees from 4 KiB nodes and asks for missing
   nodes (exit 3) until it converges (7 rounds at probe time). It pins the root
   membership, datatypes, shapes, chunk shapes, the DEFLATE-9 pipeline, the
   562-chunk grid, the compressed byte total and the chunk-plan sha256. Every
   range is checked against `Content-Range` and its length. `inventory` then
   inflates every chunk (each must decode to exactly 189,984 or 63,328 bytes)
   and records the range sha256s.
2. `build.sh` re-walks the metadata, checks it against the stored plan,
   inflates the chunks and transposes them with `array` extended-slice
   assignment (raw float32 words, no float64 round trip). It writes
   `samples/<id>/atlas_photon_shower_voxel_energy_fraction_f32/photon_shower_rowNNNNNNN.bin`
   plus the index (with `source_row`, `source_incident_energy_mev`, stored-f32
   min/max, zero count, voxel sum, sha256).
3. `verify.sh` re-derives every shower through an independent per-row
   byte-copy transposition, then compares sample bytes, every index field and
   the ingest stats. It rejects non-finite values, constant showers, more than
   1% duplicate showers, and output that is at least 95% zeros.

## Caveats

- Simulation output, normalised per shower. The non-zero magnitudes span about
  4e-13 to 0.68. Many voxels are exact zeros, and layers 0 and 12 are mostly empty.
- `incident_energy` is not a primary series. It appears only as an index
  annotation.
- Nearest families to check under Strict v2: `zenodo_calochallenge_showers_f64`
  (same modality, 64-bit, different detector), and at 32 bits
  `auger_opendata_sd1500_wcd_pmt_traces_f32`, the sparse EMPIAR f32 frames and
  the CAMELS maps.
