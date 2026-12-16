# UCERF3 FM3.1 per-branch rupture rates (float64)

The Third Uniform California Earthquake Rupture Forecast (UCERF3; Field et al.
2014, USGS OFR 2013-1165) solves a "grand inversion" for the long-term annual
rate of every possible multi-fault rupture on the California fault system. The
official compound fault-system-solution ZIP (Zenodo DOI 10.5281/zenodo.5519802,
CC BY 4.0) stores one solution per logic-tree branch. Each `<branch>_rates.bin`
member is a headerless big-endian float64 vector (Java `DataOutputStream`) with
one annual rate per rupture. For Fault Model 3.1 there are 253,706 ruptures,
in the same order for every branch.

This recipe emits one little-endian float64 sample per branch. It covers 72
FM3.1 branches, one per distinct water-level regime: 4 deformation models (ABM,
GEOL, NEOK, ZENGBB) x 3 scaling relationships (EllB, HB08, Shaw09Mod) x 3 M>=5
total rates x 2 spatial seismicity PDFs, all with off-fault Mmax 7.6 and tapered
slip (DsrTap). Each sample is 253,706 values (2,029,648 bytes). The total is
146,134,656 bytes.

## Why this subset

- FM3.2 has 305,709 ruptures in a different index space, so it is excluded to
  keep one rupture indexing.
- About 87% of each branch's values sit on branch-specific water-level floors
  (minimum rates). Three logic-tree axes leave those floors unchanged, so
  siblings that differ only in one of them are near clones:
  - off-fault Mmax (7.3/7.6/7.9): the 7.3 and 7.6 solutions of the same branch
    agree within 1% for about 148k of 254k ruptures;
  - slip along rupture (DsrTap/DsrUni): 80-84% of positions bit-identical;
  - scaling relationships that share a magnitude-area relation (EllB vs
    EllBsqrtLen, Shaw09Mod vs ShConStrDrp): 80-82% of positions bit-identical.
  Each of these is collapsed to one value.
- The axes that are kept change the solution broadly. Single-axis sibling
  pairs over deformation model, magnitude-area relation, M5 rate or SpatSeis
  share at most 0.16% of positions bit-for-bit. verify.sh enforces < 5% for
  every single-axis pair.

## Material character

Rates span about 1e-27 (1e-12 on some branches) to 2e-2 per year, and
about 140 to 440 per branch are exact zeros. Many ruptures sit at shared, branch-specific water-level values (the most common
value repeats about 2,400 times), so each branch has only about 39k distinct values.
Raw deflate compresses a member to about 21% of its size. Apart from zeros, no
value is exactly representable in float32, so float64 is the native width.

## Run

```bash
bash staging/opensha_ucerf3_fm31_branch_rupture_rates_f64/download.sh
bash staging/opensha_ucerf3_fm31_branch_rupture_rates_f64/build.sh
bash staging/opensha_ucerf3_fm31_branch_rupture_rates_f64/verify.sh
```

`download.sh` fetches the whole 849,043,240-byte ZIP from the OpenSHA project
file server with resumable curl. Zenodo returns 403 through the proxy. It then
checks:

- the archive size
- the SHA-256 of the central directory
- the 720-member FM3.1 rates population
- the 72 pinned members (`scripts/selected_members.tsv`: name, CRC32, sizes,
  offset), each inflated and sanity-checked as big-endian rates

It logs the whole-archive SHA-256 so that it can be pinned later.

`build.sh` reads members through `zipfile`. `verify.sh` independently
re-inflates each member from its local header with raw zlib. It byte-compares
each sample with the byte-swapped source, rechecks the index statistics (min/max
from the stored float64) and checks the logic-tree coverage.

Branch labels are taken from the member names and written as index metadata
only: deformation model, scaling relationship, slip model, M5 rate, MMaxOff and
SpatSeis.

## Provenance caveat

The license comes from the DataCite record of the Zenodo DOI, which names this
exact file (`full_ucerf3_compound_sol.zip`). The bytes come from the project
mirror `data.opensha.org`. The WGCEP UCERF3 page links the same path on the
legacy host `opensha.usc.edu`. Byte identity between the mirror and the Zenodo
copy could not be checked because Zenodo returns 403 through the proxy.
