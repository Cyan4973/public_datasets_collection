# ISIS EMU muSR raw positron time histograms (uint16)

Decay-positron counts per 16 ns time bin for each of the 96 positron detectors
of **EMU**, the pulsed-muon spin relaxation/rotation (muSR) spectrometer at the
**ISIS Neutron and Muon Source** (STFC Rutherford Appleton Laboratory, UK).
Each sample is the complete `/raw_data_1/detector_1/counts` histogram
`[1 period, 96 spectra, 2048 bins]` of one raw run file (muon NeXus v2, HDF5),
spectrum-major as stored, written as raw little-endian `uint16` (393,216 bytes,
196,608 values). Up to 2 high-statistics runs per released investigation; all
187 released EMU investigations (2012-2021) are pinned.

## Credit and licence

Data provided by the ISIS Neutron and Muon Source, STFC Rutherford Appleton
Laboratory. The ISIS Data Policy, section 3.4.2, says:

> Access to raw data obtained from an experiment is restricted to the
> experimental team for an embargo period of three years after the end of the
> experiment. Thereafter, it will become available to the wider community under
> the CC-BY license that obliges users to acknowledge ISIS and cite Digital
> Object Identifiers (DOI) that are linked to ISIS data.

(<https://www.isis.stfc.ac.uk/Pages/Data-Policy.aspx>, served at
<https://www.isis.stfc.ac.uk/using-isis/academics/policies/>.) `download.sh`
and `build.sh` fail if that sentence disappears from the fetched page. Only
investigations whose ICAT `releaseDate` is in the past and that carry a DOI are
pinned. **Cite the investigation DOI of each run** (`10.5286/ISIS.E.*`). The
DOIs are listed in `manifest.toml` (`license.investigation_dois`), in
`scripts/pins.tsv`, in the `doi` field of every index row, and in
`$DATA_DIR/index/<id>/runs.tsv` with the experiment title.

## What the values are

- Positive muons from the ISIS target station 1 arrive in pulses (one frame
  per pulse) and stop in the sample. Each muon decays with a
  2.197 us lifetime and emits a positron preferentially along its spin. EMU's
  96 scintillator detectors, in forward and backward rings around the sample,
  count those positrons in 2048 bins of 16 ns (a 32.768 us window), summed over
  every good frame of the run.
- So each detector histogram is `N0 exp(-t/tau) (1 + A G(t)) + background`:
  about 5 near-zero bins before the pulse, a rise to a peak of hundreds to
  ~10,000 counts, then the muon-lifetime decay. The sample's spin relaxation or
  precession `G(t)` (magnetic order, spin glasses, superconducting vortex
  lattices, ionic diffusion, ...) modulates it, with opposite sign in forward
  and backward detectors. After ~15-20 us the bins are mostly zero.
- Probed runs: summed decay over one lifetime 0.366-0.371 (e^-1 = 0.368),
  38-49% zero bins (the late tail), 9-22% of values above 255, max 4,167-9,320,
  1,700-6,900 distinct values per run.
- Source dtype is int32; counts of admissible runs fit in 0..65535 and are
  narrowed losslessly to uint16. A run with any value outside that range would
  be rejected, never clipped. Runs whose max count is below 1024 (low
  statistics, high byte nearly unused) are skipped and logged.
- Not emitted: the bin-edge axes, `corrected_time`, `time_zero`, `alpha`,
  `dead_time`, grouping tables, sample-environment logs, monitors.

## Selection

1. `discover.sh` (author time, already run on 2026-12-20) pages ICAT with a
   keyset JPQL projection over every released, DOI-bearing `EMU*.nxs_v2`
   datafile: 36,569 files in 187 investigations, 2012-02 .. 2021-06.
   `scripts/select_pins.py` keeps files <= 1.5 MB (bigger ones are almost all
   multi-period), groups them by investigation (RB number + visit; 15 RB
   numbers have several visits, each with its own DOI), ranks them by file size
   descending (for one fixed histogram layout the deflated size grows with the
   counts, so this puts high-statistics runs first), and pins the top 12 per
   investigation: 2,231 candidates in `scripts/pins.tsv`.
2. `download.sh` walks each investigation in rank order. It skips a candidate
   whose run number is within 2 of a run already kept for that investigation
   (repeat runs), fetches the file, validates it (`scripts/emu.py
   check-file`), and stops after 2 admissible runs. Rejected files are deleted
   and their reason kept under `downloads/<id>/rejected/`.
3. `build.sh` applies the same rule to the local files.

Admissible run: HDF5 signature (HDF4 muon NeXus v1 is rejected); beamline
`EMU`; counts dims exactly `[1, 96, 2048]` with 32-bit integers;
`periods/number == 1`; `spectrum_index == 1..96`; bin edges exactly `16 k` ns
for k = 0..2048 (`detector_1/time_of_flight` in ns, or `detector_1/raw_time` in
us in 2020+ files); `good_frames > 0`; all counts in 0..65535; max >= 1024; the
detector-summed histogram peaks within the first 64 bins and its
one-lifetime ratio lies in [0.28, 0.46].

Known exclusions, from probes:

- The probed 2012 runs (28915, 30587) use `[1, 94, 2000]` and are rejected,
  so the 2012 investigations probably contribute nothing. It is a different
  lattice, so it is not mixed in. The 2013+ probes are all `[1, 96, 2048]`.
- Multi-period runs (e.g. `[8, 96, 2048]`, ~2 MB) are rejected.
- Some investigations are low-rate (rank-0 runs with max 564-943 were seen).
  They fall back through their 12 ranks and may end with 0 or 1 run.

Realized outcome (build 2026-12-20): 330 samples (129,761,280 bytes) from 166 investigations: 164 with 2 runs, 2 with 1 (1310088_1, 1510281_1), and 21 with none (9 are 2012-era `[1, 94, 2000]` investigations; the rest offer only multi-period, other-lattice or low-statistics runs among their 12 ranks). 630 files fetched, 300 rejected: 281 for layout (132 `[2, 96, 2048]`, 10 `[3, 96, 2048]`, 1 `[4, ...]`, 2 `[8, ...]`, 84 `[1, 94, 2000]`, 3 `[2, 94, 2000]`, 36 `[1, 96, 4096]`, 13 `[1, 192, 2000]`) and 19 for max count < 1024. None was rejected for a count above 65535; the largest kept max is reported in the index. Expected download
is about 0.5-0.8 GB. The hard upper bound is 2.19 GB (all 2,231 pinned files).

## Homogeneity

One instrument (EMU), one detector array (96 detectors), one time lattice
(2048 x 16 ns), one period, one file type and DAE chain, one quantity (positron
counts per detector per bin). The sibling ISIS muon instruments (MUSR, HIFI,
ARGUS, CHRONUS: other detector arrays and rates) are deliberately excluded. Runs
vary in sample, temperature, field and statistics, which is the instrument's
natural diversity. All 96 detectors of a run are kept together as the natural
record: they are one histogram block of the same quantity, not separate
physical channels with distinct regimes.

## Redundancy check (build time, 2026-12-20)

`tools/autocollect/strict_v2.py gate`: verdict OK, no clone. Depth-3 best
bruteforce ratio 3.82 (top op `zl.sparse_num`), production gap +3.29 %.
Nearest families by feature distance: TCIA CT slice pixels i16 (fdist 0.319,
d_bf 0.21), FSA pressure frames u16 (0.334), KHGX ZDR codes u16 (0.389,
d_bf 0.06, c_top3 0.20). The `ncnr_dcs_tof_detector_histograms_u16` family is
not among the nearest neighbours.

## Scripts

- `discover.sh`, `scripts/select_pins.py`: author-time pin resolution.
- `download.sh`: licence page + pinned runs (anonymous ICAT session per file,
  IDS getData, manual open-ended `bytes=N-` resume, stall-bounded curl).
- `build.sh` -> `scripts/emu.py build`: samples + `index/<id>/samples.jsonl` +
  `index/<id>/runs.tsv`.
- `verify.sh` -> `scripts/verify_emu.py`: chunk-level re-decode with its own
  placement, byte-identical comparison, physics/width/degeneracy checks,
  selection rule, manifest totals.
- `scripts/isis_h5.py`, `scripts/synth_h5.py`: pure-stdlib HDF5 subset reader
  and synthetic writer, copied from the accepted
  `datasets/isis_sans2d_neutron_event_pixel_id_u32` recipe.

Logs go to `$DATA_DIR/logs/isis_emu_musr_positron_histogram_counts_u16/`.
