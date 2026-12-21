# ClimSim High-Res E3SM-MMF Cloud Liquid and Cloud Ice Mixing-Ratio Fields (float64)

Native float64 condensate fields from the E3SM-MMF climate simulation that
LEAP publishes as
[ClimSim high-res](https://huggingface.co/datasets/LEAP/ClimSim_high-res).
Each sample is the complete `state_q0002` (cloud liquid) or `state_q0003`
(cloud ice) variable of one model-timestep input file: 60 vertical levels ×
21,600 ne30pg2 physics columns = 1,296,000 doubles, in kg/kg.

| | |
|---|---|
| Source | `LEAP/ClimSim_high-res`, HF dataset revision `f8dda6917eea8e8e05d7037cbc18c240aa9af2a9` |
| License | CC-BY-4.0: dataset-card front matter `license: cc-by-4.0` at the pinned revision; HF API `cardData.license = cc-by-4.0`, `gated = false` |
| Citation | Yu et al., *ClimSim: A large multi-scale dataset for hybrid physics-ML climate emulation*, NeurIPS 2023 D&B, arXiv:2306.08754 |
| Primary series | `climsim_hr_e3sm_mmf_state_q0002_cloud_liquid_f64`: 37 × 10,368,000 bytes = 383,616,000 bytes |
| | `climsim_hr_e3sm_mmf_state_q0003_cloud_ice_f64`: 37 × 10,368,000 bytes = 383,616,000 bytes |
| Total | 74 samples, 95,904,000 values, 767,232,000 bytes |
| Download | about 875 MB: 37 × (16 KB header range + 20,736,000-byte q0002+q0003 range), one 106.6 MB whole-file canary, HTTP header dumps and API JSON |

## Material

ClimSim is a set of E3SM-MMF climate simulations. In E3SM-MMF the
Multiscale Modeling Framework embeds a cloud-resolving model (CRM) in each
host-model column. The high-res set runs on the ne30pg2 grid (21,600
columns) with 60 hybrid levels and saves every 20-minute host timestep
(`NO_LEAP` calendar, model years 0001-02 to 0009-01). Each
`E3SM-MMF.mli.<yyyy-mm-dd>-<sssss>.nc` file (106,619,808 bytes) is the input
state to the MMF physics at that step: a NetCDF classic CDF-5 file holding 29
big-endian `NC_DOUBLE` variables plus the `ymd`/`tod` scalars.

This recipe keeps the two grid-scale condensates, as two separate homogeneous
series:

- `state_q0002`, cloud liquid water mixing ratio
- `state_q0003`, cloud ice mixing ratio

These are zero-inflated, exponent-wide fields, unlike the dense, smooth
temperature field of the low-res recipe. Probe of `0003-06-15-36000`, every
third level:

| | liquid (`q0002`) | ice (`q0003`) |
|---|---|---|
| exact zeros overall | 30.9% | 35.3% |
| zeros by level | 0% at levels 0-12, 99.6% at level 15, falling to ~12% near the surface | 0% at levels 0-12, 74% at level 15, ~22% mid-troposphere, rising to ~71% near the surface |
| model-top background | ~2e-36 to 3e-36 | ~1e-19 to 2e-19 |
| smallest nonzero | ~1e-57 | ~1e-40 |
| largest | ~8.5e-4 | ~8.9e-4 |
| negatives / subnormals | 0 / 0 | 0 / 0 |
| distinct values | ~69% | ~65% |

The two series differ in vertical structure, in exponent floor and in where
the zeros sit, so they are separate regimes rather than sibling clones. The
driver's Strict v2 gate checks this on the built bytes.

Realized build (all 37 timesteps per series):

| | liquid (`q0002`) | ice (`q0003`) |
|---|---|---|
| exact zeros, series / worst sample | 30.08% / 31.65% | 35.91% / 38.12% |
| negatives / negative zeros / subnormals | 0 / 0 / 0 | 0 / 0 / 0 |
| max | 1.0163e-3 | 1.5058e-3 |
| Strict v2 own best ratio (depth-3 bruteforce) | 1.838 | 1.518 |

Strict v2 (`tools/autocollect/strict_v2.py gate`): verdict OK, no redundant
series, no sibling clones (the liquid/ice best ratios differ by
|log| ≈ 0.19, above the 0.05 clone limit). The nearest family for both series
is `seanoe_eot20_ocean_tide_constituent_grids_f64` (fdist 0.33 for liquid, 0.23
for ice; not clones, because c_top3 is 0.33 and 0.41). The low-res ClimSim
temperature and the GEOS-Chem restart species are not among the ten nearest.

Variables deliberately not taken: `state_t` (the low-res recipe already has
temperature, in a dense regime), `state_q0001` (vapour, dense), the winds, the
pressure fields, the prescribed gases and the surface scalars.

## Selection

`scripts/climsim_hr.py planned_steps` picks one mli file every 5,083
twenty-minute steps (70 d 14 h 20 min), starting at `0002-01-01-00000` and
running through model years 0002-0008. That gives 37 timesteps.
5083 mod 72 = 43 is coprime with the 72 steps per day, so the picks fall on 37
distinct times of day and drift through the seasons. `selection.tsv` pins the
size, LFS sha256 and xet hash of each file. `discover.sh` regenerates it from
the paths-info API, which is metadata only. The month folders hold more than
1000 entries, so the tree API pages them. Paths are therefore built from the
step lattice and confirmed by paths-info instead of walking the listing.

Size: about 384 MB per series and 37 samples per series. That stays well
under the 1 GB cap while giving downstream plenty of timesteps.

## Pipeline

- `download.sh`:
  1. Self-tests the CDF-5 parser and the conversion on synthetic files.
  2. Checks the license, the gating and the revision through the HF API and
     README, and checks every pinned path through paths-info.
  3. Range-fetches the 16 KB header prefix of each file. The real header is
     about 2.2 KB; the script fails loudly if a header ever outgrows the
     prefix.
  4. Parses each header and checks dims, types, `vsize`, adjacency of q0002
     and q0003, and the in-file `ymd`/`tod`.
  5. Range-fetches the q0002+q0003 slab whose offsets that file's header
     declares.
  6. Validates every response: 206, exact Content-Range, xet ETag and
     X-Linked-Etag. Decodes and guards every field.
  7. Fetches one whole file as a canary and checks its sha256 and
     range-slice equality.

  curl is resumable for the canary and stall-bounded everywhere, with no
  hard `--max-time` on big transfers.
- `build.sh` slices each variable out of its slab and byte-swaps it
  (`array('d').byteswap`, no float arithmetic, so all bit patterns survive).
  It writes `samples/<id>/<series>/<stem>.state_q000N.f64le.bin`, the index
  (with per-sample zero, negative, negative-zero and subnormal counts) and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-derives every sample with an independent per-8-byte
  reversal of the source slab. It compares bytes, index rows and manifest
  totals, re-applies the value guards, and rejects degenerate, duplicated or
  over-filled (≥ 80% zero) series.

## Notes

- Nearest local families: `leap_climsim_lowres_e3sm_mmf_state_fields_f64`
  (same model family but a different release, grid and files, and a dense
  temperature field) and `geoschem_gc1470_fullchem_restart_species_f64`
  (exponent-wide float64 chemistry restart species, not zero-inflated).
- Python standard library only. The byte swap requires a little-endian build
  host, which is checked.
