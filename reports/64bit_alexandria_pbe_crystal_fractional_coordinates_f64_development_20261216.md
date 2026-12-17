# Alexandria PBE crystal site fractional coordinates float64 development

## Outcome

Accepted `alexandria_pbe_crystal_fractional_coordinates_f64` from the Alexandria
materials database PBE 3-D release `2025.07.02` (ICAMS / rcFEMS, Ruhr University
Bochum).

The family has one primary float64 series: the fractional (unit-cell-relative)
coordinates of every atomic site of VASP-PBE-relaxed inorganic crystals. No local
or downstream family holds crystal or fractional coordinates. The nearest
families are a different quantity in a different regime:
- `wwpdb_mmcif_atom_coords_f32`: biomolecular Cartesian coordinates in Å;
- `figshare_rmd17_trajectories_f64`: molecular MD Cartesian frames.

Strict v2 verdict is OK: nearest fdist 0.244, best_bf 2.64, no clones and no warnings.

## Source and rights

- Source: <https://alexandria.icams.rub.de/data/pbe/2025.07.02/>, 58 bzip2 JSON
  shards `alexandria_00000..00057.json.bz2` (3,736,633,271 bytes in total).
- Selected: 20 shards with indices `round(i*57/19)`, i = 0..19. Names and listing
  sizes are pinned in `shards.tsv`, 1,221,881,501 bytes in total. Upstream publishes
  no checksums, so SHA-256 is recorded at download time, and build and verify
  re-hash every shard against it.
- License: CC BY 4.0. <https://alexandria.icams.rub.de/about.html> says:
  "Alexandria is available for use under the terms of the Creative Commons
  Attribution 4.0 License. Under this license you are free to share and adapt the
  data…". No per-dataset override exists on datasets.html or in the release
  directory. `download.sh` re-checks the license sentence on every run.
- Citation: Cavignac et al., *J. Phys. Mater.* 9, 025014 (2026),
  doi:10.1088/2515-7639/ae6620.

## Shape and conversion

- Each shard is a pymatgen-serialized table `{"entries": [ComputedStructureEntry…]}`
  of up to 100,000 crystals, about 10.3 sites each.
- One crystal (about 30 values) is below the median floor. A sample is therefore the
  `structure.sites[].abc` column of one published shard, in the same way the accepted
  `gmn_meteor_trajectory_orbit_summary_f64` takes columns of monthly tables and
  `protomaps_osm_z15_building_coords_i16` takes the many small polygons of one
  published tile.
- Layout is component-planar (all a, then all b, then all c, in entry/site file
  order). This is a de-interleaved transpose of the (sites, 3) table, with
  value_count = 3 × sites.
- Each JSON decimal goes through `float()` and is stored as little-endian IEEE-754
  float64. Nothing is wrapped, rounded or filtered.
- Lattice, xyz, forces, magmoms and energies are not emitted.
- About 65.5% of values are not exactly representable in float32. Float32 spacing
  near 0.5 is coarser than the 1e-8 print step, so float64 is the honest width.

## Accepted output

- Samples: 20 (19 shards with 100,000 entries each, plus 00057 with 77,914).
- Entries: 1,977,914. Sites: 20,334,338.
- Primary values: 61,003,014. Primary bytes: 488,024,112.
- Values per sample: min 2,399,262, median 3,085,114.5, max 3,094,623.
- Realized range is [0.0, 1.0] in every sample, with no negatives.
- About 1.33M distinct values per full shard.
- Per-shard float32-exact share is 0.342-0.346; all of those values are multiples
  of 1/8 (special positions).
- Aggregate SHA-256 of the samples in index order:
  `3060cc42f53a01e5d5b7798c381bd5672f085cd24cd1cdabf4a03638d9f161ed`.

## Judge checks

- **Gate**: `gate.py` gives PASS with no warnings (values=61003014,
  bytes=488024112, samples=20, median 3085114.5, widths [64]).
- **Verify**: I ran `verify.sh` myself and it exited 0
  (`verify_summary samples=20 values=61003014 bytes=488024112`). Its regex
  re-derivation is independent of the build's `raw_decode` parser. It requires:
  - abc count == species count == site count;
  - CSE count == entry count;
  - samples byte-identical to the re-derivation.
- **Local only**: build and verify use only local files (stdlib bz2/json/re/struct,
  no network imports).
- **Cross-check**: in my own check on shard 00030, `json.loads` of 8,431 raw entries
  matched the stored a, b and c block offsets exactly.
- **Byte distributions** (struct / array('d') on shards 00000, 00030 and 00057):
  - Value shares: 0.0 15.4%, 0.5 12.2%, 0.25/0.75 about 2.7% each,
    0.33333333/0.66666667 about 0.7% each, 1.0 about 0.25%.
  - 6-decimal 0.333333/0.666667 (about 0.09% each) appear inside entries that
    otherwise print 8 decimals: they are symmetry-fixed prototype inputs, not a
    second workflow.
  - Block means are a 0.4195, b 0.4254, c 0.4262. Thirds are about 2% in a/b and
    0.2% in c, consistent with hexagonal cells: one quantity with mild axis
    differences.
  - Histograms are identical across shards.
  - About 22% of entries share an identical abc list with another entry
    (high-symmetry prototypes). This is intrinsic to the source, not duplication.
- **Rights**: I checked about.html myself, in the downloaded copy and live; it states
  CC BY 4.0 for the data. datasets.html carries no conflicting terms.
- **Novelty**:
  - `novelty.py --terms` finds no Alexandria, pymatgen or crystal-structure match in
    recipes, registry, ledger or downstream.
  - `--url` crashed on another recipe's malformed URL (a tooling bug), so I grepped
    instead: icams.rub.de appears only in this candidate's own ledger row.
  - `--type`, `--instrument` and `--archive` each return 0.
  - Downstream 32/64-bit families contain no crystal or fractional-coordinate family.
- **Strict v2**: OK; no redundant series, sibling clones, fill warnings or
  interleave warnings.
