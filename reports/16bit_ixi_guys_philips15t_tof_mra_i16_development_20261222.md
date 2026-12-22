# IXI Guy's Hospital Philips 1.5T TOF-MRA int16 development

## Outcome

Accepted `ixi_guys_philips15t_tof_mra_i16`: complete 3D time-of-flight MR angiography (TOF-MRA) volumes of healthy adults from the IXI dataset. All volumes come from a single site, scanner and protocol (Guy's Hospital, Philips 1.5T), and the stored int16 NIfTI codes are kept unchanged.

The corpus has no angiography yet, but it is not a new modality. 16-bit MRI magnitude volumes already exist locally (`openneuro_ds000030_fmri_bold_i16`, `tcia_prostatex_dwi_adc_map_u16`, `openneuro_ds000221_siemens_gre_fieldmap_phasediff_i16`) and downstream (`tcia_brain_mri_u16`, `openneuro_ds004146_qtab_mp2rage_uni_u16`). Novelty is therefore `new_content_same_modality`. The card's `new_modality` claim was corrected.

The bytes are distinct from those families. TOF-MRA has a suppressed near-zero air floor, a narrow tissue mode and sparse bright inflow-enhanced vessels. Strict v2 rates the series OK, with nearest family fdist 0.327 and no clone.

## Source and rights

- Dataset page: https://brain-development.org/ixi-dataset/
- Archive: `https://biomedic.doc.ic.ac.uk/brain-development/downloads/IXI/IXI-MRA.tar`
  - 12,377,712,640 bytes
  - ETag `"2e1c4e800-504d8ae7e6cfa"`
  - Last-Modified 2014-10-07
  - Accept-Ranges: bytes
- License: CC BY-SA 3.0 (share-alike).
  - The IXI page says: "This data is made available under the Creative Commons CC BY-SA 3.0 license. If you use the IXI data please acknowledge the source of the IXI data, e.g. this website."
  - That sentence directly follows the list of per-modality tar links, which includes the MRA tar.
  - The page links the by-sa/3.0 legalcode. `download.sh` re-checks both on every run.
- Attribution in the manifest and README: IXI, EPSRC GR/S21533/02, Imperial College London, brain-development.org.
- Safety:
  - These are the project's public deidentified images of healthy volunteers.
  - Demographic spreadsheets and other modalities are not used.
  - `contains_sensitive_data = true` is flagged, as in other accepted MRI and medical recipes.

## Shape and conversion

- **Natural record:** one subject's complete MRA NIfTI-1 volume, 512 × 512 × 100 at 0.46875 × 0.46875 × 0.8 mm.
- **Acquisition:**
  - `discover.sh` walked all 570 tar headers with 512-byte range requests and probed the NIfTI header of all 316 Guys members.
  - The 18 selected members are range-fetched at offsets pinned in `selection.tsv`, with no `--max-time` on the large transfers and `--max-filesize` as a guard.
  - Each fetch is validated: tar header checksum, name and size; gzip CRC32/ISIZE; a single gzip member; the NIfTI header; the payload length; and the pinned member sha256.
- **Conversion:**
  - Gunzip, skip the 352-byte header, and write the 26,214,400 stored int16 codes unchanged in NIfTI order (i, then j, then k).
  - Source and output are both little-endian.
  - No scaling, cropping, reorientation or resampling.
- **Homogeneity:**
  - Hammersmith (Philips 3T) and IOP (GE 1.5T) members are excluded.
  - Within Guys, 85 members are excluded:
    - 83 Philips-rescaled exports with non-unit `scl_slope` (4.3 to 9.1), exactly sessions 0696 to 0788;
    - 6 members with 0.488 mm in-plane spacing (4 overlap the slope group).
  - The other 231 share one representation and geometry. 18 of them are taken evenly spaced by name, from IXI002 to IXI662.
- **Missing values:**
  - There is no sentinel; code 0 is genuine air background and is kept.
  - Negative codes, constant volumes or slices, more than 80% zeros, and duplicate payloads are fatal.

## Accepted output

| | |
|---|---|
| Series | `ixi_guys_tof_mra_i16` (int16, little-endian, primary) |
| Samples | 18 (18 distinct subjects) |
| Values per sample | 26,214,400 (512 × 512 × 100) |
| Primary values | 471,859,200 |
| Primary bytes | 943,718,400 (under the 1 GB cap) |
| Compressed bytes downloaded | 266,483,107 (of a 12.4 GB tar) |
| Value range | 0 to 690 (per-volume max 437 to 690) |
| Zero fraction | 0.266909 overall (0.205 to 0.324 per volume) |
| Strict v2 | OK. best_bf 4.87 (zl.range_pack), gap_pct 0.32. Nearest family `cloudnet_lindenberg_ld40_spf_backscatter_u16` at fdist 0.327, d_bf 0.227 |

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed. It re-derives all 18 payloads by a separate streaming inflate and matches their SHA-256, index fields and manifest totals.
- **Build path:** `build.sh` and `verify.sh` contain no network code, and the scripts contain no credentials.
- **Independent decode:** I decoded IXI389-Guys-0930 with `gzip` and `struct`. Header: n+1, dim 3/512/512/100, datatype 4, bitpix 16, vox_offset 352, slope 1, intercept 0. The payload is byte-identical to the sample.
- **Orientation:** all 18 headers share one orientation (qfac −1, srow diagonal signs −,+,+).
- **Distributions** (4 volumes inspected):
  - 437 to 545 distinct codes, H0 4.48 to 4.93 bits.
  - Code 0 is 24 to 27%, decaying smoothly through codes 1 to 7, then a tissue mode at about 40 to 50.
  - Mid-slice corners are about 77 to 81% zero with mean about 0.3, so this is a real noise floor, not a mask. The center has no zeros, mean about 45.
  - Row and column profiles show vessel spikes of 150 to 270.
  - Native int16 width (values fit in 10 bits); no widening.
- **Discovery claims:** I re-tallied the builder's discovery tables and confirmed 570/316/181/73 members, 83 slope exclusions limited to sessions 0696 to 0788, 6 at 0.488 mm with 4 overlapping, and 231 eligible. The 18 selected rows match `selection.tsv`.
- **License:** confirmed directly in the fetched page HTML.
- **Novelty:**
  - A direct grep of `datasets/`, `attempts/` and `pipeline/` found no IXI, biomedic or angiography match. I grepped because `novelty.py --url` crashes on the registry with a ValueError.
  - `novelty.py --type/--instrument/--archive` returned 0 matches.
  - The vocabulary and 16-bit listing show the existing local and downstream MRI families above. Hence `new_content_same_modality`.
- **Volume:** 18 is set by the 1 GB cap at 52 MB per natural volume, and sharding is not allowed. It sits at the "about 20 when limited" guidance, and the samples are diverse across subjects.
