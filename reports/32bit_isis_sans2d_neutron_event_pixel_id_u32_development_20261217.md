# ISIS SANS2D neutron event pixel-ID uint32: development report

## Outcome

Accepted `isis_sans2d_neutron_event_pixel_id_u32`. The repository had no ISIS ICAT/IDS source and no neutron event-mode stream. Each sample is the native `event_id` array of one raw SANS2D run: the detector spectrum (pixel) number of every neutron recorded in event mode.

The existing neutron families are NCNR histogram counts (`ncnr_ng7sans_ornl_detector_counts_i16`, `ncnr_bt1_powder_diffraction_counts_u16`, `ncnr_dcs_tof_detector_histograms_u16`), IMAT imaging projections, and MESSENGER pulse heights. Event-address families (EER electron events, event cameras) already exist, so this is labelled `new_source`, not a new modality. Strict v2 verdict: OK. The nearest family is `tr_ood:cyprus_pmu_phase_voltage_magnitude_f32` at fdist 0.347, d_bf 0.227, and the Transformer gap is -5.68%.

## Source and rights

- Source: STFC ISIS Neutron and Muon Source data catalogue (ICAT 6.2) and data server (IDS). Access goes through the public `anon` authenticator with empty credentials; no account, key or login is involved.
- Selection: frozen in `scripts/pins.tsv` by `discover.sh` on 2026-12-16.
  - SANS2D `*.nxs` files of 12-25 MB, created 2016 or later.
  - The investigation must have `releaseDate < now` and a DOI.
  - This gives 7,685 files in 272 investigations. The recipe keeps 72 evenly spaced investigations, each with 3 ranked candidate runs pinned by datafile id, name and exact size.
- Licence: CC-BY-4.0.
  - ISIS Data Policy §3.4.2: after the 3-year embargo, raw data "will become available to the wider community under the CC-BY license that obliges users to acknowledge ISIS and cite Digital Object Identifiers (DOI)". §3.6.2: data not under embargo "will be openly accessible".
  - The investigation DOI landing pages state "Data is released under the CC-BY-4.0 license" (checked for 10.5286/ISIS.E.RB2320109-1).
  - `download.sh` and `build.sh` fail if the §3.4.2 sentence disappears from the policy page.
  - Each index row carries its investigation DOI, and the README credits ISIS.

## Shape and conversion

- Natural record: one SANS2D raw run (ISIS NeXus / HDF5), at most one run per investigation (RB).
- Sample: the complete `/raw_data_1/detector_1_events/event_id` array (uint32, 32,000-element deflate chunks, v1 chunk B-tree), inflated, cropped to the dataset length and written little-endian, in the order the source stores it. Nothing is sorted, filtered, sharded or concatenated.
- Values: spectrum numbers 9..122888, where spectrum = 9 + tube × 512 + pixel. Tubes 0-119 are the rear detector and 120-239 the front detector. Spectra 1-8 are histogram-only monitors and never appear in the event stream. Values need 17 bits, so uint32 is both the native type and the minimal standard width.
- Admissibility rule (the same in download and build):
  - beamline `SANS2D`;
  - `detector_1/counts` dims exactly [1,122880,481];
  - `spectrum_index` exactly 9..122888;
  - DAE tables `*gastubes_01*`;
  - at least 200,000 events;
  - `total_counts` equal to the decoded length;
  - `event_index` monotone;
  - every ID inside the lattice.
- Order within a frame: the DAE emits events either in readout order (45 runs, mostly before April 2021) or in time-of-flight order (25 runs). Both are partly TOF-sorted permutations of the same events: about 0.81 vs 0.97 of TOF steps are non-decreasing. Both are kept as stored and documented in the README.
- Not emitted: `event_time_offset`, pulse bookkeeping, and the `counts` histogram. The histogram is used only as a verification cross-check.

## Accepted output

- Investigations pinned: 72. Investigations with an admissible run: 70, all rank 0. Skipped: 2010205 and 2010517, whose candidates are all 25-bin histogram runs.
- Run files kept: 1,103,556,521 bytes.
- Primary samples: 70
- Primary values: 82,926,485
- Primary bytes: 331,705,940
- Sample size: minimum 602,491 values (RB1720160), median 1,089,785.5 values (gate), maximum 2,240,583 values (RB1710066).
- Distinct spectra per run: 20,096 to 120,745. The narrow footprints are GISANS runs.
- Histogram/event ratio per run: 0.9972 to 1.0000.

## Judge checks

- `gate.py staging/isis_sans2d_neutron_event_pixel_id_u32`: PASS, no warnings.
- `verify.sh`, run from the scratch directory: rc=0. All 70 samples were re-decoded byte-identically from their pinned files, sha256 and min/max matched, `total_counts` matched, the histogram cross-check passed, and the manifest totals equal the realized output.
- `build.sh` uses only local files: selftest, licence check on the local HTML, then the build.
- Bytes: I inspected 10 samples with `array('I')`.
  - Byte 3 is always 0 and byte 2 is 0 or 1.
  - The beam-centre and SANS peak sit on rear-detector tubes 45-60. The front detector carries a wide-angle plateau, and end-of-tube pile-up pixels are visible.
  - Counts at adjacent IDs correlate at 0.56-0.98, against about 0 for shuffled IDs. So the value is a genuine 2-D detector address, not an opaque ID.
  - The two GISANS runs put 70-97% of events on the specular tube (one of them, RB2000004, is an alignment scan), but no single ID exceeds about 8% of events.
- Ordering regimes: I confirmed them against the source `event_time_offset`.
  - Delta coding helps readout order (zlib 0.676 → 0.573) and not TOF order (0.663 → 0.674).
  - Raw zlib, marginal distribution, lattice and unit are the same in both.
  - Three runs from 2017-2019 are already in TOF order, so the ordering is a run-level DAE property, not a regime split.
  - Judged homogeneous.
- Rights: I read §3.4.2 and §3.6.2 in the fetched policy, and the DOI landing-page licence line. Release dates are all in the past, the latest being 2026-12-15. No credentials appear in any script, and there are no person names in pins.tsv or runs.tsv.
- Novelty:
  - `novelty.py --url` crashes inside the tool ("Invalid IPv6 URL" on some existing recipe's URL), so I grepped every manifest, the registry and the ledger instead. Only this staging recipe references isis.stfc or isisicatds.
  - A terms search and the type/instrument/archive queries return no comparable family.
- Housekeeping: my inspection import of `isis_h5` created `scripts/__pycache__` at 01:25:50, because `-I` does not imply `-B`. I removed it, so the recipe is as the builder left it.
- Cosmetic, not blocking:
  - The header comment of `download.sh` still says IDS ranges are "exactly what curl -C - sends". The script actually resumes manually, as the README explains.
  - The README's "runs of neighbouring pixels are common" overstates things: only 0.1-0.3% of steps have |Δ| ≤ 2. The non-decreasing steps are larger readout sweeps.
