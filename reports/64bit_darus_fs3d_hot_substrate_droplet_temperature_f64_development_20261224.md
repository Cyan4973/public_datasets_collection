# FS3D hot-substrate droplet temperature float64 development

## Outcome

Accepted `darus_fs3d_hot_substrate_droplet_temperature_f64`. It collects the FS3D temperature field from the DaRUS-6475 deposit: a conjugate-heat-transfer DNS of a 2.3 mm water droplet (We = 20, Re = 1817) impacting and spreading on a hot hydrophobic silicon substrate, with the solid resolved inside the 512³ domain.

The family is distinct from the accepted `darus_fs3d_droplet_film_impact_vof_fraction_f64`. That recipe stores a volume fraction from a different deposit (DARUS-3102): 66.5% exact 0 and 33.3% exact 1, with thin interface bands. This recipe stores temperature in kelvin from a different run. It covers smooth conduction in the substrate, plus a droplet lamella and a heated gas boundary layer above the wall. The local corpus has no other simulated CFD temperature field at any width.

## Source and rights

- Source: DaRUS (University of Stuttgart Dataverse) doi:10.18419/DARUS-6475, version 1.0, released 2026-09-23T14:40:18Z, dataset id 659898, 62 files, none restricted.
- Files used: `temp0001.hdf` … `temp0010.hdf` (ids 659951, 659925, 659939, 659933, 659938, 659904, 659920, 659911, 659916, 659943), each 1,073,746,928 B, with Dataverse MD5s pinned in `files.tsv`. Also `fs3d.xmf` (id 659907, 18,495 B, MD5 `a6962887259b70a1c093e1528e1087d3`), fetched whole and MD5-checked.
- License: CC BY 4.0, from the dataset-level Dataverse `latestVersion.license`. download.sh re-checks the license, version, title, persistent URL and every pinned file id/name/size/MD5 on each run.
- Citation: Saha et al., Replication Data for: Local heat flux distribution at the solid-liquid interface during droplet impact and spreading at a hot substrate. Solver: Eisenschmidt et al. 2016 (FS3D).

## Shape and conversion

Each `tempNNNN.hdf` is HDF5 with superblock v0 and a single root dataset `/funs` of shape (512,512,512), IEEE binary64 little-endian. Its root attribute `info` reads 'temperature [K] parallel', and fs3d.xmf maps `temperature[K]` to `tempNNNN.hdf:/funs`. Storage is chunked (512,256,256) as 4 unfiltered chunks of 268,435,456 B, starting at offset 4776 and indexed by a single-leaf v1 chunk B-tree. The root group's SNOD sits after the data.

download.sh fetches the 8 KiB head and the 4 KiB tail of each file and walks the metadata fail-closed. It then fetches, from each chunk, the contiguous 8 MiB run holding axis-0 (wall-normal) layers 184–199. build.sh re-interleaves the four runs into C order (16,512,512). Values are copied bit for bit; only the order of 256-value runs changes.

The window straddles the solid-fluid interface (i < 192 is solid) and is fixed for every snapshot. It is one bounded subset per natural record (the full source is 10.7 GB), not tiling. temp0000, the exact two-level initial condition (333.15 K / 293.15 K), is excluded.

## Accepted output

- Samples: 10 (temp0001..temp0010, t = 5.0012e-4 … 5.0004e-3 s, 0.5 ms cadence)
- Sample shape: (16, 512, 512) float64 LE = 4,194,304 values = 33,554,432 B each
- Primary values: 41,943,040
- Primary bytes: 335,544,320
- Median sample: 4,194,304 values
- Value range: 293.1500000021 – 333.1411968262 K (per-sample max falls from 333.141197 to 333.139014 K as the substrate cools)
- Distinct values per sample: 4,190,248 (t1) to 4,194,268; top-value count ≤ 3; float32-exact share 0
- Download: 335,739,971 B for 335,544,320 B kept
- Strict v2: STRONG; nearest `tr_train:galileo_inav_i0_inclination_rad_f64`, fdist 0.277, d_bf 0.31, best_bf 2.44 (zl.delta_int), gap_pct −18.94%; no redundant series, sibling clones, fill or interleave warnings

## Judge checks

- `gate.py`: PASS, no warnings. `verify.sh`: re-run by me, OK. The self-test passed (synthetic HDF5, 12 mutations plus a wrong info attribute rejected), and the independent walker byte-compared all 10 samples against their source windows.
- Bytes: wrote my own stdlib reader under /tmp/autocollect/.
  - 8,000 random values compared bit for bit with the downloaded chunk ranges using my own index arithmetic: 0 mismatches.
  - Values change smoothly across the j=255/256 and k=255/256 chunk seams, confirming the reassembly order.
  - Layer statistics show smooth solid layers (330.1–333.141 K), a sharp jump at i=192, and fluid layers from 293.15 to 332.6 K with fully distinct values.
  - No bitwise-identical value at the same position between consecutive snapshots; zlib-6 ratio 1.43–1.54.
- Rights: confirmed CC BY 4.0, v1.0 RELEASED, 0 of 62 files restricted on the live Dataverse API. No credentials in the scripts; no personal data.
- Novelty:
  - `novelty.py --terms`: DARUS-6475 and 'hot substrate' match only this candidate.
  - `--type/--instrument`: 0 matches.
  - The DaRUS archive holds three other accepted recipes, all different deposits and quantities.
  - `novelty.py --url` crashes on another recipe's bracketed URL (Python 3.14 netloc check), a tooling bug. I re-ran the check with that URL skipped: the matches are only the shared Dataverse access endpoint, with different file ids.
- Accepted caveats:
  - Only 10 samples, but that is the whole useful population of the deposit.
  - Each sample is a 3.1% window of the field, but it is a fixed, physically chosen bounded subset and not tiling.
  - The window mixes solid and fluid cells, but it is one solver variable on one grid, with identical composition in every sample.
  - No whole-file MD5 on byte ranges. Integrity rests on exact-length 206 responses, the fail-closed metadata walk with dual parsers, and physical-range checks.
