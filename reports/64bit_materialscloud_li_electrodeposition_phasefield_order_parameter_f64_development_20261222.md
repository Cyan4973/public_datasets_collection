# Materials Cloud Li electrodeposition phase-field order parameter float64 development

## Outcome

Accepted `materialscloud_li_electrodeposition_phasefield_order_parameter_f64`. It holds native float64 snapshots of the phase-field order parameter xi from the Jeon et al. lithium electrodeposition / dendrite-growth phase-field simulations on Materials Cloud Archive.

- **What xi is:** 1 inside the Li-metal anode and 0 in the 1M LiPF6 EC:DMC electrolyte. Between them is a diffuse interface whose exponential tails decay over more than 160 decades.
- **Sample shape:** one sample is the full 40,401-node (201x201) field of one run (temperature, applied overpotential) at one saved time step.
- **Novelty:** this is the corpus's first phase-field order parameter, and Materials Cloud Archive is a new source. Simulated PDE scalar fields already exist (VOF fraction, reaction-diffusion, fluid and solid fields), so the novelty is `new_quantity`, not a new modality.

## Source and rights

- **Source:** Materials Cloud Archive record `wdb6d-y2096`, doi:10.24435/materialscloud:pb-vt (MCID 2022.19, v1, latest, published 2022-02-01). Authors: J. Jeon, G. H. Yoon, T. Vegge, J. H. Chang.
- **Files used:**

| file | bytes | archive MD5 | SHA-256 |
|------|-------|-------------|---------|
| `333K.h5` | 471,700,297 | `b67762937a1a24321f8490cb10b3ea8e` | `faff58717010e23540f3cce660767086abce9bd8c4a914b02bcc853ae271a7b8` |
| `328K.h5` | 549,365,352 | `ff8e1ecd42453fddae36c5b1884cff64` | `b156c26c4ce135dcb9c3b5e0954d5cb71e970266dc7cd549c1cb0070f884a6f5` |
| `README.md` | 3,429 | `65a01a77f3c515174386305342556dfd` | not pinned |

- **License:** CC BY 4.0. The record metadata gives `rights = [cc-by-4.0]`, linking to the legalcode. This is the record-level license and covers the uploaded `.h5` files. `download.sh` re-validates the record id, DOI, title, published state, the license, and each pinned file's size and MD5 on every run.

## Shape and conversion

- **Decoder:** `scripts/h5lite.py` is a fail-closed, pure-stdlib reader for the subset of HDF5 these files use:
  - superblock v0
  - v1 group B-trees, SNOD symbol nodes and local heaps
  - v1 object headers
  - layout v3 chunked datasets with a v1 chunk B-tree
  - a deflate-only filter pipeline
- **Emitted field:** for each `/<ovp>/order/<time>` dataset, the 32 deflate chunks of 1263 elements are inflated and placed at their offsets. The padded final chunk is truncated to 40,401 values, and the bytes are written unchanged as raw little-endian IEEE binary64.
- **Ordering:** time keys are sorted numerically. Nodes stay in the source storage order, an anti-diagonal sweep of the 201x201 integer grid. The `coordinates` map, the `chem` and `pot` fields, and the other 12 temperatures (0.63-5.2 GB each) are not emitted.
- **Selection policy (same code in build and verify):**
  - drop the t = 0.0 initial-condition step profile of each run (16 in total);
  - drop any snapshot with one value at 80% or more of its nodes (none occurred);
  - drop exact byte duplicates (none occurred);
  - treat any non-finite value as fatal.

## Accepted output

- Snapshots walked: 1,268 (333K: 587, 328K: 681)
- Dropped: 16 t=0 initial conditions, 0 fill, 0 duplicates
- Primary samples: 1,252 (333K: 579, 328K: 673)
- Values per sample: 40,401 (323,208 bytes)
- Primary values: 50,582,052
- Primary bytes: 404,656,416
- Value range: 0.0 to 1.0. The smallest positive value is 1.66e-167. There are no subnormals, negatives or non-finite values.
- Across the series, 14.69% of values are exactly 0 and 1.48% exactly 1.
- Largest share of any single value within a sample: 0.426 (median 0.12)
- Distinct values per sample: 22,714 to 38,630 (median 34,861)
- Aggregate SHA-256 of the samples in index order: `915b767923bcd5cdcc19d89d181e73386b53b9a07c33563ea328782cab84d829`
- Strict v2 verdict STRONG:
  - best_bf 1.445, top operation `zl.sparse_num`
  - production gap -10.36%
  - nearest family `usgs_enhd_nhdplusv2_flowline_drainage_area_pathlength_f64:enhd_pathlength_f64` at fdist 0.468, with d_bf 0.996 and c_top3 1.05
  - no redundant series, sibling clones, fill or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** my own run of `verify.sh` passed in 34 s. It re-decoded all 1,252 samples, compared them byte for byte, re-derived the index and stats, and matched the manifest totals.
- **Independent decoder:** h5py 3.16 (the builder's scratch venv in /tmp, not part of the recipe) decoded 42 samples, 40 random plus the first and last. All were byte-identical. Every order dataset is `<f8`, shape (40401,), gzip, chunks of 1263, no shuffle.
- **Bytes:**
  - Values were inspected with struct and numpy over 11 samples plus every 25th sample (about 2.06M values).
  - Only 17.9% survive a float32 round trip, and 49% of positive values fall below the float32 minimum normal, so the 64-bit width is genuine.
  - Neighbouring nodes vary smoothly, rising about 6x per node into the interface.
  - Total xi grows over a run (4,255 to 20,710 at 333 K / -0.30 V).
  - Consecutive steps share no exact values other than 0 and 1, and the two temperature runs differ. There are no near-duplicates or concatenations.
- **Rights:** a live query of the record API confirmed `cc-by-4.0`, `is_latest`. The local `record.json` and `files.json` match the pinned sizes and MD5s. No credentials appear anywhere, and `build.sh` uses only local files.
- **Novelty:**
  - Term, type, instrument and archive queries returned no matches.
  - `novelty.py --url` crashes with an 'Invalid IPv6 URL' error from some existing recipe's URL (a tooling bug), so I grepped manually. materialscloud appears only in this staging recipe and its own ledger row.
  - The downstream `le-u64` source data has no phase-field family.
- **Minor note:** README and manifest quote the scout's probe tail (~1e-109), while the realized output reaches 1.66e-167. This is cosmetic, and the "100+ decades" wording is still true.
