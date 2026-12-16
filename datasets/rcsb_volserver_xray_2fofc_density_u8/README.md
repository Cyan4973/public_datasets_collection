# RCSB PDB VolumeServer X-ray 2Fo-Fc / Fo-Fc density maps (uint8 codes)

Full unit-cell crystallographic electron-density maps for 120 PDB X-ray
entries, as served by the RCSB PDB Mol* VolumeServer at `maps.rcsb.org`.
Each entry contributes one 3-D uint8 volume to each of two primary series:

| series | map | regime |
|---|---|---|
| `xray_2fofc_density_codes_u8` | 2mFo-DFc (model-phased density) | positive-skewed: atom peaks over a flat solvent level |
| `xray_fofc_difference_density_codes_u8` | mFo-DFc (difference density) | roughly symmetric residual around a mid-range code, with sparse peaks |

The two maps are never interleaved. If the breadth gate flags Fo-Fc as
redundant, drop it and keep 2Fo-Fc.

## Source and license

- API: `https://maps.rcsb.org/x-ray/{pdb_id}/cell?detail=6`. VolumeServer
  0.9.8, OpenAPI spec at `https://maps.rcsb.org/openapi.json`. Only
  maps.rcsb.org is used. The PDBe mirror
  (`ebi.ac.uk/pdbe/densities`) is under EMBL-EBI terms and is not used.
- License: CC0-1.0. RCSB usage policy (https://www.rcsb.org/pages/usage-policy):
  > The wwPDB policy states that data files contained in the PDB archive are
  > available under the CC0 1.0 Universal (CC0 1.0) Public Domain Dedication.
  > All data provided by RCSB PDB programmatic APIs are available under the
  > same license.

  The RCSB web-API overview
  (https://www.rcsb.org/docs/programmatic-access/web-apis-overview) lists the
  "VolumeServer API" among RCSB's programmatic APIs and links it to
  `maps.rcsb.org`. The maps are computed from wwPDB-archived structure-factor
  and map-coefficient data. `download.sh` re-fetches both pages and fails if
  the CC0 sentences or the VolumeServer listing disappear.
- The policy sentence does not name density maps explicitly. Coverage rests
  on "all data provided by RCSB PDB programmatic APIs".

## Width honesty (derived_operational_numeric)

The header of every entry reports `valueType: float32`: the canonical maps
are float32. **The uint8 codes are the server's own distribution quantization
of those float32 maps.** In the BinaryCIF response, `_volume_data_3d.values`
is encoded as `[IntervalQuantization{min,max,numSteps=255,srcType=32},
ByteArray{type=4 (uint8)}]`. The recipe takes the stored ByteArray bytes
unchanged: it does not dequantize, re-quantize or remap. The codes run from
0 to 254, and `rho = min + q*(max-min)/254`, where `min`/`max` are the per-map
float32 extremes. Every index row records `rho_min`, `rho_max`, `rho_mean`,
`rho_sigma`, `num_steps`, `sample_rate`, `axis_order`, sample counts, space
group, cell and `server_version`. This is the payload RCSB/Mol* viewers
actually consume, which makes it a pinned machine-facing artifact. A judge may
still treat it as a quantized representation of a float32 source.

## Entry selection (discover.sh, author time)

1. RCSB Search API query (`scripts/search_query.json`): `exptl.method = X-RAY
   DIFFRACTION`, `experimental_method = X-ray`, `resolution_combined` from 1.5
   to 2.5 Å, `has_released_experimental_data = Y`,
   `initial_release_date <= 2026-11-30`. On 2026-12-16 this matched 132,677
   entries.
2. `random.Random(20261216).sample(sorted_ids, 260)`.
3. Fetch the small VolumeServer header (`/x-ray/{id}/`) for each drawn entry,
   sequentially. In draw order, keep the first 120 entries that have a
   `sampling` key, a rate-1 level with at most 3,000,000 voxels, `valueType`
   float32, channels `[2Fo-Fc, Fo-Fc]` and the full cell (origin 0,
   dimensions 1). Of the first 174 drawn, 54 exceeded the voxel cap. None
   lacked density, because the `has_released_experimental_data` filter
   already removes entries without structure factors.
4. Result: `entries.tsv` pins, per entry, the space group, cell, axis order,
   rate-1 sample counts and the exact header min/max/mean/sigma of both maps.
   It has two more columns, `fofc2_codes_sha256` and `fofc_codes_sha256`,
   holding the sha256 of each map's uint8 code payload (pinned from the
   first complete download).

The voxel cap excludes large cells (ribosomes, viruses, big complexes) and
keeps the pull bounded. It biases selection toward smaller unit cells. The
realized set has 120 entries, 122,880 to 2,973,696 voxels each (median
1,492,992), and 177,941,144 voxels per series. Space groups: 41× P2₁2₁2₁,
24× P2₁, 9× C2, 8× P1, 7× P4₃2₁2, 6× P3₂21 and others.

## Pinning a live service

Each response embeds a per-request GUID and a UTC timestamp, so a sha256 of
the whole response is never reproducible. Repeated requests for 1cbs gave
byte-identical code payloads. The pins are therefore:
- server version 0.9.8 (OpenAPI spec and the `SERVER` block of every
  response);
- exact header statistics and grid geometry per entry (`entries.tsv`);
- per-map sha256 of the decoded uint8 code payload. `download.sh` writes them
  to `$DATA_DIR/downloads/<id>/codes_sha256.tsv` and checks them against the
  `*_codes_sha256` columns of `entries.tsv`. Those columns were filled for
  all 120 entries from the first complete download (2026-12-16), so any
  re-download must reproduce the exact code bytes. Any mismatch,
  version change, `sample_rate != 1`, different sample counts or axis order,
  unexpected encoding chain, or statistics drift is fatal. The full-cell
  check on the response's fractional `origin`/`dimensions` uses a 1e-9
  tolerance. The server reports e.g. `dimensions[0] = 0.9999999999999999`
  for the triclinic cell of 3sdl, while the exact `sample_count` pin still
  fixes the grid.

Requests are sequential, with a 1 s pause between entries and curl
`--compressed` (the server negotiates brotli, which curl decodes). Responses
are a few MB each, so each one is fetched whole and validated. A failed
response is discarded and fetched again; there is no byte-range resume.

## Decode and layout

`scripts/bcif_volume.py` is a pure-stdlib MessagePack and BinaryCIF decoder.
`scripts/selftest_bcif.py` checks it against an independent synthetic
MessagePack encoder, covering every type width, the BinaryCIF encodings, a
synthetic VolumeServer document, and rejection of truncation and non-uint8
payloads. `build.sh` runs the self-test before building.

Sample layout, in server order: `sample_count[0]` varies fastest and
`sample_count[2]` slowest, so `index = i0 + n0*(i1 + n1*i2)`. Sample axis
`k` is crystal axis `axis_order[k]` (0=a, 1=b, 2=c). The realized set has
two axis orders, `1,0,2` (74 entries) and `2,0,1` (46 entries). The fast-axis
claim was established empirically. Under this layout the 2₁ screw operators
of P2₁2₁2₁ (1cbs) and P2₁ (1xej) map the codes exactly onto themselves (mean
|Δ| = 0); under the reverse layout the mean |Δ| is 18-33 codes.
`verify.sh` repeats this check on every P2₁2₁2₁ and P2₁ map with even grid
counts.

Because the server returns the full unit cell, each volume contains exact
space-group symmetry copies of the asymmetric unit: 2 to 8 copies, or more for
high-symmetry groups. That long-range repetition is part of the served
natural record and is kept.

## Outputs

- `samples/<id>/xray_2fofc_density_codes_u8/<pdb_id>.bin`, and the same for
  `xray_fofc_difference_density_codes_u8`: raw uint8, one file per entry.
- `index/<id>/samples.jsonl`: required fields plus the per-sample metadata
  listed above.
- `filtered/<id>/entry_metadata.jsonl` (per-entry server/map metadata) and
  `build_summary.json`.

Realized scope (built 2026-12-16, verify and gate pass): 2 series × 120 samples, 177,941,144 bytes per
series, 355,882,288 bytes in total. Download is about 357 MB.

## Verification

`verify.sh` re-reads each response's raw ByteArray payload and compares it
with the sample bytes. It also checks:
- index typing and per-sample sha256 against the index, the download ledger
  and the pins;
- `sample_rate == 1` and value count equal to the product of the sample
  counts;
- the codes span 0..254 exactly, with at least 32 distinct codes and no
  single code filling 80% or more of the voxels;
- dequantized mean and sigma match the server's float32 `mean_source` and
  `sigma_source` within half a quantization step;
- the symmetry layout check above;
- per-series sample counts and bytes against `manifest.toml`.
