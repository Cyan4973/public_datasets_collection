# mdCATH MD-trajectory DSSP secondary-structure codes uint8 development

## Outcome

Accepted `hf_mdcath_md_trajectory_dssp_secondary_structure_codes_u8`.

Each sample is the complete `dssp` dataset of one mdCATH all-atom molecular-dynamics trajectory. It is a `(numFrames, numResidues)` matrix of native 8-state DSSP characters, stored frame-major with one frame per ns and kept unchanged as ASCII uint8.

This is the corpus's second DSSP family. The first, `pdbredo_dssp_xray_large_protein_secondary_structure_codes_u8`, holds static crystal-structure strings in chain order. This family is time-resolved simulation output, which is a different source and a different generation process:
- each row is a frame that partly repeats the previous one;
- helices and strands fray, melt and re-form;
- change density grows with temperature.

Strict v2 measures it as STRONG. The nearest family is pdbredo DSSP, at fdist 0.385 and d_bf 0.115, with a transformer gap of −31.4%.

## Source and rights

- Source: Hugging Face `compsciencelab/mdCATH`, pinned at revision `5e3ed8aec62b689e01751db16275fdcdbc39e47f` (2024-11-30).
  - One HDF5 file per CATH domain: `data/mdcath_dataset_<domain>.h5`, 5,398 files, 3.61 TB in total.
- Access: HTTP byte ranges only. The 80 selected files total 32.2 GB, and none is fetched whole. Every 206 response must carry:
  - the pinned `x-repo-commit`;
  - the file's LFS sha256 as `x-linked-etag`;
  - the exact `Content-Range`.
- License: CC BY 4.0.
  - The pinned card front matter reads `license: cc-by-4.0`.
  - The revision API reports `cardData.license = cc-by-4.0` for a public, ungated repo.
  - The card first said cc-by-nd-4.0 (July 2024). HF discussion #1 changed it: opened by co-author T. Giorgino and merged by first author A. Mirarchi on 2024-08-22.
  - The published paper (Sci Data 11:1299, PMC11604666) states: "The mdCATH dataset makes the trajectories available under a CC BY 4.0".
- Attribution: Mirarchi, Giorgino and De Fabritiis 2024, cited in the manifest and README.

## Shape and conversion

- Natural record: one trajectory, meaning one (domain, temperature, replica) group.
- HDF5 walk, all pure standard library from SHA-256-pinned metadata ranges, with every lookup3 checksum verified:
  1. superblock v3;
  2. root group;
  3. `/<domain>` (dense links: fractal heap plus v2 B-tree);
  4. the 5 temperature groups, then the 5 replica groups of each;
  5. the `dssp` dataset header.
- Required `dssp` header properties:
  - the pinned class-9 vlen ASCII string datatype (element size 16);
  - contiguous layout and no filters;
  - shape equal to the `numFrames` and `numResidues` attributes;
  - storage equal to frames × residues × 16.
- Decode: each 16-byte reference (u32 length, u64 GCOL address, u32 object index) resolves to a global-heap object.
  - Length and object size must both be 1, and the byte must be in `' HGIPEBTS'`. Anything else is fatal.
  - Only the byte is emitted. References, heap headers and container bytes never are.
- Selection:
  - Population: the 2,700 files of size ≤ 564,420,972 B (the median).
  - The 80 domains are sorted IDs at index `floor((2i+1)·2700/160)`, i = 0..79.
  - All 25 trajectories of each domain are taken.
  - download.sh re-derives the selection from the live tree listing.

## Accepted output

| | |
|---|---|
| Domains | 80 (50–133 residues) |
| Primary samples | 2,000 (80 × 5 temperatures × 5 replicas), 0 excluded |
| Primary values and bytes | 75,426,558 |
| Values per sample | min 6,500, median 38,500, max 66,500 |
| Frames per trajectory | 108–504. Mostly 500 (1,179), 440 (358) and 450 (325); 133 short runs of 108–310 frames, as stored upstream |

**Pooled codes:** ' ' 29.6%, H 20.3%, E 16.2%, T 14.7%, S 14.5%, G 3.4%, B 1.0%, I 0.3%. P never appears; the mdCATH tool does not emit it.

**Per temperature:**

| Temperature | Loop share | Mean frame-to-frame change |
|---|---|---|
| 320 K | 0.236 | 0.171 |
| 348 K | 0.247 | 0.201 |
| 379 K | 0.275 | 0.249 |
| 413 K | 0.320 | 0.319 |
| 450 K | 0.402 | 0.421 |

**Other numbers:**
- Largest single-code share in any sample: 0.744 (H).
- Byte-identical samples: none.
- Download: 3,085,739,089 bytes of range pieces (about 41 bytes per kept code, forced by vlen-string storage), 0 rejected responses.
- Strict v2: STRONG.
  - best_bf 6.08, top operation `zl.field_lz`.
  - Nearest family is local pdbredo DSSP: fdist 0.385, d_bf 0.115, c_top3 0.115.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **gate.py:** PASS with no warnings. I ran it myself.
- **verify.sh:** I ran it myself: exit 0, `verify_summary samples=2000 excluded=0 values=75426558`. It re-derives every sample with a second GCOL decoder and checks:
  - bytes and sha256;
  - alphabet and index fields;
  - duplicates and floors;
  - the manifest totals.
- **Third decoder:** my own pure-`struct` refs-to-GCOL decoder matches the emitted bytes for 1dh3A00/450 K/r3, 2ynmD04/320 K/r0 and 4p02B01/450 K/r4.
- **No network in build or verify:**
  - build.sh and verify.sh read only `.data/downloads` pieces and the pinned TSVs.
  - `curl_range` is reachable only from the authoring-time `discover` command.
  - There are no credentials in any script.
- **Sample bytes:**
  - Rows read as physically plausible DSSP: helix and strand runs, turn and bend flanks, 3-10 and pi segments.
  - At most 0.9% of frames are verbatim copies of the previous frame.
  - frame_change_fraction ranges from 0.076 to 0.526.
  - Replica pairs agree on 0.47 of cells at the median (max 0.90, a stable β domain at 320 K, which is physics, not duplication).
  - Only 10 of 24,000 sample pairs share an identical first frame.
- **License:** I read the pinned card, the revision API, the HF discussion #1 event history and the Sci Data full text myself. All of them cover the trajectory files.
- **Novelty:**
  - Term search finds only pdbredo DSSP (accepted) and the rejected 32-bit mdCATH forces candidate (a different quantity and file region).
  - The type, instrument and archive queries return 0/0/0.
  - Labelled `new_source`: same quantity as pdbredo DSSP, but a new archive and a simulation-over-time generation process. Not `new_modality`.
  - Tooling note: `novelty.py --url` still crashes on an unrelated corpus URL ('Invalid IPv6 URL').
- **Homogeneity:** one alphabet, DSSP implementation, force field, engine and cadence. Temperature is a recorded run condition (`temperature_K`, `replica` in the index), not a change of unit or lattice.
- **Volume:**
  - 75 MB is close to the downstream ~100 MB target.
  - The extraction ratio is poor but unavoidable: there is no leaner source of these codes, and the absolute kept signal is large.
  - Restricting to the smaller half of files is documented and realized.
