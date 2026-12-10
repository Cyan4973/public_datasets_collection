# hf_pilarnet_m_lartpc_point_records_f32

Per-event 3-D ionization spacepoint fields from **PILArNet-M** (DeepLearnPhysics,
SLAC), a public dataset of **simulated** liquid-argon time projection chamber
(LArTPC) events. Each event's HDF5 `point` vlen<float32> entry (N spacepoints x
8 fields) is split into four per-field scalar series (dE, time, ionization
electrons, dx). Each series has one sample per event, and the float32 words are
copied bit-exactly. The x, y, z voxel-index columns and the voxel-value column
are not emitted (see below).

This is Monte Carlo simulation data (PILArNet generic_v2 generator in a
768^3-voxel detector volume), not measured detector output.

## Source

- Repository: <https://huggingface.co/datasets/DeepLearnPhysics/PILArNet-M>,
  revision `f32f36bd1c17d707d0a24f0c63ec16419475c20f` (pinned in every URL).
- File: `val/generic_v2_66800_v2.h5` (9,343,531,083 bytes, 66,800 events).
- License: Apache-2.0 (dataset card YAML `license: apache-2.0`; HF API
  `cardData.license = apache-2.0`, not gated, not private). `download.sh`
  re-checks the card by SHA-256 and the exact license line.
- Citation: Young, Jwa, Terao, arXiv:2502.02558 (2025); original PILArNet,
  Adams et al., arXiv:2006.01993.

## Stored point fields and emitted series

Column layout from the dataset card ("`point` dataset"). Realized ranges cover
the 2,088 collected events (build `ingest_stats.json`).

| column | field | realized range | emitted as |
| --- | --- | --- | --- |
| 0, 1, 2 | `x`, `y`, `z` voxel index (3 mm voxels) | integer-valued, 0-767 | **not emitted** (see below) |
| 3 | voxel value (MeV) | 0.01-19.15 | **not emitted** (see below) |
| 4 | energy deposited `dE` (MeV) | 2.5e-13-39.64 | `deposited_energy_de_mev_f32`, [N] |
| 5 | absolute time (ns) | 8.8e-8 to 9.22e6 (long tail) | `absolute_time_ns_f32`, [N] |
| 6 | number of ionization electrons | integer-valued, 0-188,991 | `ionization_electrons_f32`, [N] |
| 7 | `dx` step length (card: mm; see caveats) | 0-322.88 | `step_length_dx_mm_f32`, [N] |

Columns 0-2 are dropped. They are integer-valued lattice indices 0-767 stored
as float32: byte 0 of every value is zero and the other byte lanes take only a
handful of values, so they are a widened <=16-bit code rather than genuine
32-bit floats. This follows the `goose_vls128_lidar_scan_xyz_f32` precedent,
which dropped its integer-valued float32 remission field. Build and verify
still check that columns 0-2 of every decoded record are integers in 0..767; a
violation is fatal.

Column 3 is dropped too. The card says that "for the vast majority of voxels
`voxel value` and `dE` are identical": voxel value is the winning particle's
energy, and dE is the total over all particles in the voxel. In this scope the
two are bit-identical for 90.0% of points (8,482,787 of 9,424,869, measured by
`build.sh`), so emitting voxel value would duplicate the dE series.

Points are stored in cluster order, and the first cluster of each event holds
the low-energy deposits ("LED"). All points are kept, and every series keeps
the stored point order, so sample k of each series describes the same event.

`ionization_electrons_f32` needs 32 bits: its maximum is 188,991 and about
0.33% of values exceed 65,535, so no narrower standard width holds the counts
losslessly. float32 is the upstream type.

## Scope

The scope is every event referenced by the first chunk of the `point` dataset.
The chunk holds 2,088 events, i.e. events 0-2087 of the val file. Points per
event run from 135 to 14,857 (median 3,722).

| series | samples | values | bytes | median values/sample |
| --- | --- | --- | --- | --- |
| `deposited_energy_de_mev_f32` | 2,088 | 9,424,869 | 37,699,476 | 3,722 |
| `absolute_time_ns_f32` | 2,088 | 9,424,869 | 37,699,476 | 3,722 |
| `ionization_electrons_f32` | 2,088 | 9,424,869 | 37,699,476 | 3,722 |
| `step_length_dx_mm_f32` | 2,088 | 9,424,869 | 37,699,476 | 3,722 |
| total | 8,352 | 37,699,476 | 150,797,904 | |

The full file is 9.3 GB, so the recipe fetches only what chunk 0 needs:

1. bytes 0-341,408,298: the superblock, root group, chunk B-tree, all chunk-0
   global heap collections and the chunk-0 reference block, which ends exactly
   at byte 341,408,298. The first ~39.7 MB are the unused `cluster` /
   `cluster_extra` data.
2. bytes 9,309,950,283-9,309,962,570 (12 KB): the `point` object header
   (dataspace, datatype, layout, attribute) and the heap holding its `note`
   attribute.
3. the dataset card `README.md` (license evidence).

Download total: 341,430,448 bytes.

## Decode and conversion

`scripts/h5vlen.py` is a pure-stdlib reader for exactly the HDF5 features the
file uses:

- superblock v3 and v2 root object header, with lookup3 checksums verified;
- compact hard links and a v1 dataset object header;
- vlen sequence of IEEE binary32 LE (16-byte element);
- layout v3 chunked, with any filter pipeline rejected;
- v1 chunk B-tree;
- 16-byte vlen refs (u32 element count, u64 GCOL address, u32 object index);
- GCOL v1 collections with 8-byte aligned objects.

Three collections in chunk 0 hold two events each, and the reader resolves the
object index. Each ref's count must be a positive multiple of 8 and equal the
heap object size / 4.

`scripts/pilarnet.py` (`split_event`) reads each heap object as uint32 words
and strides them. Columns 4, 5, 6 and 7 each become one [N] sample; columns
0-3 are not emitted. No float conversion, byte swap, rescaling or type change
happens. Integer-valued electron counts stay float32 as stored upstream; they
exceed 65,535.

The reader was self-tested on a synthetic HDF5 file (two-level B-tree, shared
collection with a free-space object, partial last chunk, split local ranges).
The self-test also checked that a filter pipeline and a corrupted checksum are
rejected. The reader was then checked against live byte ranges of the real
file, where events 0, 1, 2, 103 and 104 decode to the documented column ranges.

## Scripts

- `download.sh`:
  - liveness check;
  - dataset card, checked by SHA-256 and the license line;
  - the two byte ranges, fetched with manual resume (`bytes=<have>-END`, HTTP
    206 required), because curl 7.x ignores the range end when `-C -` and `-r`
    are combined;
  - signature checks (HDF5, `TREE`, `GCOL`);
  - a structural walk (`pilarnet.py check-download`: 2,088 refs, 75,398,952
    source values, object sizes, point-count range 135-14,857);
  - pinned SHA-256 for both ranges (prefix `a62fec3b...`, tail `e8b7bdd2...`).
- `build.sh`:
  - runs `scripts/selftest_h5vlen.py`;
  - `pilarnet.py build` clears the old sample tree (including any retired
    series directory), validates every decoded record (finite, columns 0-2
    integers in 0..767, electrons non-negative integers) and writes
    `samples/<id>/<series_id>/event_NNNNNN.bin` for the four series;
  - writes `index/<id>/samples.jsonl` with 8,352 rows (one per series and
    event), each with event index, shape, source columns, stored-float32
    min/max, SHA-256 and GCOL address;
  - writes `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `verify_pilarnet.py`, a separate minimal HDF5 parser that
  does not import `h5vlen.py`. For every event it:
  - re-extracts the heap object;
  - rebuilds each series sample by plain byte slicing of the 32-byte point
    records and compares it byte for byte;
  - checks that the sample root holds exactly the four series directories and
    each series directory against the index;
  - checks every source record is finite and that columns 0-2 are integers in
    0..767 (not emitted, but a structural check);
  - recomputes value counts, stored-float32 min/max and SHA-256;
  - applies the same policy per series: finite, electrons non-negative
    integers, no constant sample, no duplicate sample
    within a series.

  It also checks every manifest series' `sample_count` / `total_size_bytes`
  and the recipe totals.

## Caveats

- This is simulation, not measurement. All events come from one file (the val
  split) and one generator.
- `ionization_electrons_f32` is integer-valued floats, which is how upstream
  stores it. It is kept as float32 because the counts exceed 16 bits.
- The dx unit is uncertain. The card documents dx in millimetres, but the
  realized dE/dx peaks at about 1.7-1.9 MeV per dx unit (mode over points
  with dx > 0.5; the acceptance review measured about 1.6-1.8). That is the
  liquid-argon minimum-ionizing most-probable value per centimetre, so the true
  unit may be cm. The series id and `unit` label follow the card.
- dE, time and dx may measure as redundant with existing corpus families;
  the electron-count series is expected to carry the recipe's novelty.
- The full-file SHA-256 (HF x-linked-etag `6e14c568...`) cannot be checked on a
  prefix. Integrity rests on:
  - the pinned revision and exact range lengths;
  - the range SHA-256 values pinned from the first run;
  - the checksummed HDF5 metadata and the structural walk.
- Time (column 5) has a long tail. In a 1-in-20 event subsample the median is
  about 2.4 ns, the 99th percentile about 780 ns, and 0.04% of points are
  above 1e4 ns. The maximum in this scope is 9.22e6 ns.
