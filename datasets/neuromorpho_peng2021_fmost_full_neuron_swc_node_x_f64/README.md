# NeuroMorpho.Org Peng 2021 fMOST full-neuron SWC node X (float64)

One primary series: the X coordinate of every node of each complete
single-neuron reconstruction from Peng et al. 2021 (Nature 598:174, bioRxiv
10.1101/675280; SEU-ALLEN / Allen Institute fMOST whole-brain imaging, Vaa3D
semi-automatic tracing, CCF registration), as hosted by NeuroMorpho.Org
(archive "Peng").

- **Source**: `https://neuromorpho.org/dableFiles/peng/Source-Version/<neuron_name>.swc`
- **Inventory**: NeuroMorpho API `q=reference_doi:10.1101/675280`, 1708
  records (4 pages of 500); 1707 "Dendrites & Axon Complete" are pinned in
  `sources.tsv` with Content-Length, weak ETag and Last-Modified (all
  2021-10-04). The single "Dendrites Complete" record (neuron_id 165238,
  `17302_00015-semi_r`) has no axon and is excluded. `discover.sh` documents
  the resolution. Download is 439,864,922 bytes.
- **License**: CC BY 4.0 (https://neuromorpho.org/useterm.jsp). Cite the
  original paper, NeuroMorpho.Org (RRID:SCR_002145) and Tecuatl et al. 2024.

## Material

Source-Version SWC (not the CNG-standardised version, which is rounded to two
decimals and soma-centred). Columns `n type x y z r parent`. Coordinates are
CCF 25-um voxel units on a 0.0004 lattice, written as shortest round-trip
binary64 text (`287.85200000000003`), so `float(token)` recovers the source's
exact binary64. Probe files: 100% of X on the lattice, repr round-trip share
1.0, X range about 117-391.

Only X is emitted. Y and Z are the same kind of quantity (statistically
identical sibling axes) and are left out on purpose. Radius is a constant 1
in most files (33 files carry diameters). Ids, types and parents are
structural.

## Conversion

`scripts/peng_swc.py`:

- skip `#` and blank lines; every row must have 7 numeric columns
- tree check: unique ids, at least one `-1` root, every parent id present.
  Parents can follow their children in the file (node 2 → parent 3), so
  `parent < id` is not required. Self-parents are also defects. A file that
  fails the tree check (duplicate ids, self-parent, dangling parent, no root)
  is excluded whole, logged in `excluded.tsv`, and never repaired. One source
  file has this defect:
  `18455_5386_x25400_y12840-semi_f` has duplicate rows for node ids 1535 and
  2720, each naming itself as parent. Malformed payloads (HTML, non-7-column
  rows, non-numeric or non-finite fields) remain fatal, and more than 20
  tree-defective files fail validation
- homogeneity check per file: X in [0, 800] voxels (the CCF box is 528
  voxels along X, but 17 on-lattice neurons have axon tips up to 567.7; 800
  still rejects any micrometre-scaled file) and at least 99% of X on
  the 0.0004 lattice (tolerance 1e-4 lattice units). One file
  (`17782_3651_x35286_y18512-semi_r`, lattice share 0.627, mixed 3-decimal
  values) fails this check. Failing files are
  excluded whole and listed in `filtered/<id>/excluded.tsv`. Nothing is
  rescaled
- X column → `<d` in file order, one `.bin` per neuron:
  `samples/<id>/peng2021_fmost_full_neuron_node_x_f64/<neuron_name>.bin`
- index rows carry min/max from the stored float64 plus sample and source
  sha256

`verify.sh` re-parses with an independent regex parser, re-derives the
exclusion list, compares bytes exactly, and checks the index, duplicates,
constants, floors and manifest totals.

## Realized output

1,705 samples (1,707 sources minus 1 tree-defect and 1 lattice failure),
8,919,168 float64 values, 71,353,344 bytes; 144-25,239 nodes per neuron
(median 4,192). Per-file sha256 of every source SWC is pinned in
`sources.tsv` and checked by `download.sh` and `build.sh`.

## Running

```
bash staging/neuromorpho_peng2021_fmost_full_neuron_swc_node_x_f64/download.sh
bash staging/neuromorpho_peng2021_fmost_full_neuron_swc_node_x_f64/build.sh
bash staging/neuromorpho_peng2021_fmost_full_neuron_swc_node_x_f64/verify.sh
```

`download.sh` fetches the files one at a time with retries (the NeuroMorpho
host and proxy return intermittent 503s), resumable `.part` files,
stall-based limits and a 0.3 s pause between files. Re-runs skip complete
files.

## Caveats

- Values sit on a fixed 0.0004 lattice and could in principle be stored as
  an int32 index; the source itself writes binary64 results, so float64 is
  the native form.
- Nearest 64-bit neighbours by shape: decimal-lattice coordinate families
  (TCIA RTSTRUCT contour x, PubChem atom x). The only local neuron-morphology
  family is `janelia_mouselight_neuron_trees_32bit` (another lab and
  pipeline, float32).
