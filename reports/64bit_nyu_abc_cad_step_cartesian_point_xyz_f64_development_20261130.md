# ABC CAD STEP B-rep CARTESIAN_POINT float64 development

## Outcome

Accepted `nyu_abc_cad_step_cartesian_point_xyz_f64` from the pinned ABC Dataset
chunk 0032 STEP archive on the NYU Faculty Digital Archive.

This is the first parametric B-rep CAD geometry in the corpus at any width. The
nearest local modality is `modelnet10_off_mesh_vertices_f32`, which holds
tessellated mesh vertices in float32. This recipe instead keeps the exact
boundary-representation entity points of each model at the exporter's native
double precision: topological vertices, placement origins of planes,
cylinders, cones, tori and circles, line anchors, and B-spline curve and
surface control points. Novelty kind: new source and new quantity in known 3-D
object geometry; not a new modality.

## Source and rights

- Item record: NYU FDA hdl:2451/44349, "ABC Dataset Chunk 0032"
- Archive: `abc_0032_step_v00.7z`, 981,130,031 bytes
- SHA-256: `fad11429a20048a19742b7d0bd040a7121c9b1bc28cd70122768c6f1c03962d2`
- Published MD5 (ABC `data/md5.yml`): `12e4eb54b8a0b64af9bf725b37076ae8`
- License: MIT. The item record's Rights field reads "MIT License", and its
  description says "The dataset is released under the MIT License."

The same record says model copyright stays with the creators and points to
Onshape Terms of Use 1.g.ii. For Public Documents created on or after
2018-08-07, or created earlier without a LICENSE tab, that clause grants any
third party a worldwide, royalty-free licence to use, copy, modify, publish,
distribute, sublicense and sell copies. Every STEP header in the consumed range
carries a June 2018 export timestamp, so all models predate 2018-08-07. The
only residual is a pre-2018 document whose LICENSE tab reserves more rights.
ABC does not flag such documents, and the README states the gap.

## Shape and conversion

Each natural record is one STEP model file,
`<id>/<id>_<onshape doc hash>_step_<part>.step`. A sample is every
`CARTESIAN_POINT` of that model in STEP entity order, written as interleaved
x, y, z little-endian float64 in metres. Each REAL token is parsed once to the
nearest binary64.

`build.sh` streams the solid 7z through `bsdtar -cf - --format pax` into a
stdlib `tarfile` pass and never extracts it to disk. `DIRECTION`, `VECTOR`,
radii, knot vectors and weights are excluded.

Population rule, applied in archive order:

- the length unit is metre (Onshape's `CONVERSION_BASED_UNIT('METRE')` with
  factor 1.0 SI METRE);
- every point is 3-D;
- the model has at least 1,000 values;
- exact duplicates are dropped;
- collection stops before the first eligible model that would pass
  200,000,000 bytes.

## Accepted output

- Archive members consumed: 2,950 of 10,000. 1,962 were below 1,000 values; 0
  failed the unit or parse checks; 0 were duplicates. The cap was reached at
  `00322950/00322950_a980a423e178fd5d3e650946_step_012.step`.
- Primary samples: 988 models, from 554 Onshape documents
- Primary values: 24,936,504 (8,312,168 points)
- Primary bytes: 199,492,032
- Minimum / median / maximum sample: 1,008 / 4,977 / 2,702,925 values
  (p10 1,305, p90 45,858)
- Float32-exact share: 2.9%
- Worst single-value share: 41.6% (0.0)
- Aggregate SHA-256 of the samples in index order:
  `7fe28fe03d06d76bcdb257ec45ab28d2bea1fd0fd49f4ffd1b73000996077d5b`
- zlsim: OK, nearest `nist_matrix_market_sparse_f64` at 0.0764 (loss 0.0167)

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself: exit 0 in 2 min 41 s. The verifier is
  independent of the builder (quote-aware tokenizer, entity-table unit chain,
  `Decimal`) and requires byte-identical samples, index rows, manifest totals
  and ingest stats. `build.sh` reads only the local, size-checked archive.
- **Independent bytes check:** I extracted
  `00320094_5e817d0c6eebf8f113678f37_step_000.step` and parsed it with a third
  ad-hoc splitter. Its 1,485 values match the stored `.bin` byte for byte.
- **Value distribution** (all samples, stdlib `struct`):
  - 89.9% of values lie in [1 mm, 1 m), 2.5% are exact zeros, and 0.48% are at
    or above 10 m;
  - 21 values reach ±5000 m, all in the largest model (Onshape's
    modelling-space bound);
  - exact ±500/±499 values (0.28%, in 197 samples) trace to PLANE
    `AXIS2_PLACEMENT_3D` origins on the Parasolid ±500 m size box, which is
    native exporter output.
- **Content:** design constants (0.0508, 0.03175, 0.015875) are interleaved
  with computed values at 13–15 significant digits. The float32-exact share is
  low, so this is not a widened code.
- **Concentration:** the largest model holds 10.8% of the bytes, and the top
  document holds 16.3% across 22 parts. Those parts are geometrically distinct
  (pairwise point-set Jaccard ≤0.01), so this is not near-duplication.
- **Rights:** I opened the downloaded item record (Rights: MIT License) and
  fetched Onshape ToU 1.g.ii myself. No credentials appear in any script.
  Header strings are not emitted.
- **Novelty:** `novelty.py` for URLs, terms, type, instrument and archive found
  no existing recipe, registry, ledger or downstream match. The vocabulary
  neighbour `mesh_geometry` (f32 tessellated vertices) is why this is labelled
  new_source rather than new_modality.
- **README wording:** the README says the June 2018 export timestamps "do not
  settle which branch" of ToU 1.g.ii applies. That is conservative: an export
  in June 2018 places every model in the pre-2018-08-07 branch, so the only
  open question is the LICENSE tab.
