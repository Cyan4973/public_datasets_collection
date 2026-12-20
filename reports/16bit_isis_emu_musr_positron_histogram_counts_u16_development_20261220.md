# ISIS EMU muSR positron time-histogram uint16 development

## Outcome

Accepted `isis_emu_musr_positron_histogram_counts_u16`. Each sample is the complete raw positron-count histogram of one run of EMU, the pulsed-muon spin relaxation/rotation (muSR) spectrometer at the ISIS Neutron and Muon Source (STFC Rutherford Appleton Laboratory).

This is the first muon-spin-spectroscopy material in the corpus. It differs from the accepted `isis_sans2d_neutron_event_pixel_id_u32`, which uses the same ICAT/IDS archive and licence but a different instrument, file set and quantity (32-bit neutron event pixel IDs).

It is also distinct, both semantically and on the bytes, from the accepted `ncnr_dcs_tof_detector_histograms_u16`. That family is the closest modality: also detector × time-bin count histograms. Here, though, each detector curve is a 2.197 µs muon-lifetime exponential decay modulated by the sample's spin relaxation G(t), ending in a sparse tail. Strict v2 does not place ncnr_dcs among the nearest families.

The novelty is labelled `new_quantity`. The card's `new_modality` is an overclaim, because a comparable detector-time count-histogram modality already exists.

## Source and rights

- Source: STFC ISIS ICAT catalogue (`https://icat.isis.stfc.ac.uk/icat`) and the ISIS data server (`https://isisicatds.stfc.ac.uk/ids/getData`).
- Access: anonymous ICAT session (`{"plugin":"anon","credentials":[]}`); no account, token or login.
- Pins: `scripts/pins.tsv` was written on 2026-12-20 by `discover.sh` and `select_pins.py`. It holds a keyset JPQL projection over every released (`releaseDate < now`), DOI-bearing `EMU*.nxs_v2` datafile: 36,569 files in 187 investigations. Per investigation, the files are ranked by size, kept if ≤ 1.5 MB, and the top 12 retained: 2,231 candidates, each with datafile id, name, run and exact size.
- Licence: CC-BY-4.0 under ISIS Data Policy §3.4.2: "Access to raw data obtained from an experiment is restricted to the experimental team for an embargo period of three years after the end of the experiment. Thereafter, it will become available to the wider community under the CC-BY license that obliges users to acknowledge ISIS and cite Digital Object Identifiers (DOI) that are linked to ISIS data."
  - `download.sh` and `build.sh` both fail if that sentence disappears from the fetched page.
  - The latest release date among used pins is 2024-06-07.
  - The 166 contributing DOIs (`10.5286/ISIS.E.*`) are listed in the manifest and on every index row.

## Shape and conversion

- **Natural record:** one EMU raw run, i.e. one muon NeXus v2 (HDF5) file.
- **Source field:** `/raw_data_1/detector_1/counts`, int32 [periods=1, spectra=96, bins=2048], chunked [1,8,2048] and deflated.
- **Bin lattice:** the edges are exactly k × 16 ns for k = 0..2048. They come from `time_of_flight` (ns) in 254 runs and from `raw_time` (µs) in 76 runs from 2020 on.
- **Decode:** the pure-stdlib HDF5 subset reader copied from the accepted SANS2D recipe; the code is identical and only the docstring differs.
- **Narrowing:** every value is checked to lie in 0..65535, then written as little-endian uint16, spectrum-major as stored (393,216 bytes per run). A run with any value outside the range is rejected, never clipped; none were.
- **Admissibility:**
  - beamline `EMU`, dims exactly [1,96,2048], `periods/number == 1`, `spectrum_index == 1..96`, `good_frames > 0`;
  - max count ≥ 1024 (width honesty);
  - the detector-summed histogram peaks within 64 bins, with a one-lifetime ratio in [0.28, 0.46].
- **Selection:** up to 2 runs per investigation, in rank order, at least 3 run numbers apart.
- **Rejections:** 630 files fetched, 300 rejected.
  - 281 for layout: 145 multi-period, 84 [1,94,2000] from 2012, 3 [2,94,2000], 36 [1,96,4096], 13 [1,192,2000].
  - 19 for max < 1024.
- All 96 detectors stay together as one natural record, following the ncnr_dcs precedent.
- Not emitted: bin-edge axes, `time_zero`, `alpha`, dead-time, grouping tables, logs.

## Accepted output

- Investigations pinned: 187. Contributing: 166 (164 with 2 runs, 2 with 1). None: 21, of which 9 are 2012-era.
- Primary samples: 330 (years 2013 and 2015–2021; mostly 2017–2020).
- Primary values: 64,880,640.
- Primary bytes: 129,761,280.
- Sample size: 196,608 values (393,216 bytes) each.
- Per-run maximum: 1,026 / 4,993 / 65,135 (min / median / max). 15 runs exceed 32,767; 40 stay below 2,048.
- Zero fraction: 0.225 / 0.416 / 0.543. Fraction of values above 255: 0.047 / 0.169 / 0.336.
- Distinct values per run: 838 / 3,904 / 21,684.
- Total counts per run: 7.09 M / 44.0 M / 500.3 M.
- Download kept: 345,101,758 bytes (330 files).
- Aggregate decoded SHA-256 (index order): `6124d66ec159e7ae36b151ef8a2203ff17115954cac539c9271ebe5b0675939a`.
- Strict v2: OK. Best depth-3 ratio 3.82 (`zl.sparse_num`), production gap +3.29%. Nearest family `tr_ood:tcia_ct_slice_pixels_i16` (fdist 0.319, d_bf 0.21, c_top3 0.28). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py staging/isis_emu_musr_positron_histogram_counts_u16` passed with no warnings.
- **verify.sh:** ran successfully. All 330 samples were re-decoded chunk by chunk from SHA-256-matched source files and were byte-identical. The selection rule and manifest totals also passed.
- **build.sh:** uses only local files: selftest, the local licence HTML, the runs directory and the committed pins.
- **Independent decode** (my own code, not the recipe's reader): for 25 random runs I scanned the raw `.nxs_v2` bytes for zlib streams. Every file has exactly 12 chunks of 65,536 bytes, and all 12 uint16 blocks of each sample match one of them. On 8 runs the chunk file offsets increase with block index, which confirms placement.
- **Bytes:** decoded 7 samples spanning the max distribution and saw the expected muSR profile:
  - pre-t0 zeros, then a rise to a peak near bin 13;
  - lifetime decay, with forward and backward detectors at different amplitudes;
  - an occasional genuine prompt spike, and a sparse tail to bin 2047.
  - The highest-max runs are long acquisitions (500k–819k frames), not outliers.
- **Duplicates:** none. There are no duplicate sample hashes and no 4 KB spectrum shared across runs. Paired runs share at most 8.3% of nonzero-bin values, consistent with independent Poisson noise.
- **Homogeneity:** per-year medians of peak bin, zero fraction, decay ratio and max are stable from 2013 to 2021 and across both time-axis variants.
- **Rejection tally:** matches `rejected/*.reason` and the download log exactly.
- **Rights:** I read §3.4.2 in the fetched policy page. All used pins carry a DOI and a past release date. A grep of the scripts found no credentials.
- **Novelty:** `novelty.py --type/--instrument/--archive/--terms/--vocabulary` found no muSR family locally, downstream or in the registry. `--url` crashed on a malformed URL inside an existing recipe (a tool bug); a manual grep shows the ISIS hosts only in `isis_sans2d_neutron_event_pixel_id_u32` and the ledger.
- **Noted but acceptable:** the selection is biased toward high-statistics runs (largest files first), and 40 runs peak below 2,048. Every run still uses the high byte (at least 4.7% of values above 255), and both points are documented in the README.
