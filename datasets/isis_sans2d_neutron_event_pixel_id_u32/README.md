# ISIS SANS2D raw event-mode detector spectrum IDs (uint32)

Detector spectrum number of every neutron recorded in event mode by **SANS2D**,
the time-of-flight small-angle neutron scattering instrument on target station 2
of the **ISIS Neutron and Muon Source** (STFC Rutherford Appleton Laboratory, UK).
Each sample is the complete `/raw_data_1/detector_1_events/event_id` array of one
raw run file (ISIS NeXus, HDF5), in native acquisition order, written as raw
little-endian `uint32`. The recipe takes one run per experiment (RB
investigation) for up to 72 released investigations spread evenly over
2016-2023.

## Credit and licence

Data provided by the ISIS Neutron and Muon Source, STFC Rutherford Appleton
Laboratory. The ISIS Data Policy, section 3.4.2, says:

> Access to raw data obtained from an experiment is restricted to the
> experimental team for an embargo period of three years after the end of the
> experiment. Thereafter, it will become available to the wider community under
> the CC-BY license that obliges users to acknowledge ISIS and cite Digital
> Object Identifiers (DOI) that are linked to ISIS data.

(<https://www.isis.stfc.ac.uk/Pages/Data-Policy.aspx>, now served at
<https://www.isis.stfc.ac.uk/using-isis/academics/policies/>.) `download.sh`
and `build.sh` fail if that sentence disappears from the fetched page. Only
investigations whose ICAT `releaseDate` is in the past and that carry a DOI are
pinned. **Cite the investigation DOI of each run** (`10.5286/ISIS.E.*`). It is
listed in `scripts/pins.tsv`, in the `doi` field of every index row, and in
`$DATA_DIR/index/<id>/runs.tsv` together with the experiment title.

## What the values are

- SANS2D's two position-sensitive 3He tube detectors (DAE tables
  `detector/spectrum/wiring_gastubes_01`) are read out as 122,880 detector
  spectra numbered **9..122888**. That count is consistent with 2 x 120 tubes x
  512 pixels. Spectra 1-8 are the beam monitors. They are histogram-only and
  never appear in the event stream. The candidate card assumed monitor IDs
  122880-122886 inside the stream; probing showed that IDs 122880-122888 are
  ordinary detector spectra (`detector_1/spectrum_index` = 9..122888 in every
  probed file).
- One value is one detected neutron: the spectrum (pixel) it hit. Values need
  17 bits, so `uint32` is the native width and the narrowest standard one.
- Order is the DAE's: frame by frame (one ISIS TS2 pulse per frame; see
  `event_index`). Within a frame the source uses one of two orders, and the
  recipe keeps whichever the file has:
  - readout order: 45 of the 70 samples, most runs before April 2021. In these,
    50-76% of event_id steps are non-decreasing, and runs of neighbouring pixels
    are common.
  - time-of-flight order: 25 samples, every run from about run 67000 (April
    2021) on, plus 3 earlier runs (44350, 48663, 58331). Here event_time_offset
    is about 99% non-decreasing within a frame, so event_id looks shuffled
    (about 0.50 non-decreasing, few neighbouring-pixel steps).
  Both orders hold the same quantity on the same lattice; only the
  permutation inside each frame differs. It is reported, not normalised. Spatially it is concentrated around the beam centre and the
  scattering pattern of each sample, so the distribution changes from
  experiment to experiment (sample, detector distance, collimation), but the
  unit, lattice and acquisition process do not.
- Not emitted: `event_time_offset` (full-resolution float32 time of flight with
  sub-bin jitter, a generic noisy float), `event_time_zero` / `event_index`
  (pulse bookkeeping), and the large `detector_1/counts` histogram
  [1, 122880, 481]. verify.sh uses that histogram only as a cross-check.

## Selection (frozen in `scripts/pins.tsv`)

`discover.sh` (author time, 2026-12-16) queried ICAT with an anonymous session
for Datafiles of instrument SANS2D:

- named `SANS2D*.nxs`, 12,000,000-25,000,000 bytes;
- investigation `releaseDate < CURRENT_TIMESTAMP` and `doi IS NOT NULL`;
- `datafileCreateTime >= 2016-01-01`. Pre-2016 files, e.g. SANS2D00012570
  from 2010, use the old detector lattice.

The query returned 7,685 files in 272 investigations. `scripts/select_pins.py`
sorts the investigations by RB number and keeps 72 evenly spaced ones. Within
each, it ranks candidates by (description contains `TRANS`, |size - 15 MB|,
datafile id) and keeps the top 3 as fall-backs. The rank-0 files total
1,132,862,792 bytes.

`download.sh` fetches rank 0 and validates it. If the file is complete but
inadmissible, it is deleted, the reason is recorded under
`downloads/<id>/rejected/`, and rank 1 (then rank 2) is fetched. Transport
failures never trigger a fall-back: the script fails and a re-run resumes.
Histogram-only runs (no `detector_1_events`) and monitor-only runs do exist in
the catalogue; the probed 2020 run SANS2D00064977 is one.

**Admissible run** (the same rule in `download.sh` check-file and `build.sh`):

- beamline `SANS2D`;
- `detector_1/counts` dims exactly [1, 122880, 481];
- `detector_1/spectrum_index` exactly 9..122888;
- DAE spectra, wiring and detector tables `*_gastubes_01*`;
- `event_id` present as a 1-D uint32 dataset with at least 200,000 events;
- `total_counts` equal to the decoded length;
- `event_index` non-decreasing from 0;
- every ID within 9..122888.

HDF5 structures outside the reader's scope also reject the run. No sharding,
concatenation, sorting or filtering of events.

## Access

ICAT 6.2 REST: `POST https://icat.isis.stfc.ac.uk/icat/session` with
`json={"plugin":"anon","credentials":[]}` returns a session id. This is the
public anonymous authenticator: no account, token or login is involved. The
data server is reached at
`GET https://isisicatds.stfc.ac.uk/ids/getData?sessionId=<sid>&datafileIds=<id>`.
A fresh session is opened before every file.

IDS accepts only open-ended `Range: bytes=N-` requests. It answers them with
`206` but no `Content-Range` header, so `curl -C -` refuses to resume (exit 33).
`download.sh` therefore resumes manually. It sends `bytes=<have>-` and accepts
the `206` only if `Content-Length` equals the number of missing bytes. HTTP
error bodies are kept out of the `.part` file with `--fail`. Transfers are
stall-bounded (`--speed-limit 1024 --speed-time 120`), never `--max-time`.
ICAT stores no checksums. The recipe enforces the exact pinned size, the HDF5
signature and a full decode, and records the SHA-256 of every kept file under
`downloads/<id>/ok/`.

## Decoding

`scripts/isis_h5.py` is a pure-stdlib HDF5 reader, adapted from the accepted
`cxidb_13_lcls_amo_pnccd_spi_frames_i16` reader. It handles:

- superblock v0/v1;
- v1 object headers (and v2 `OHDR`/`OCHK`, just in case);
- symbol-table groups and compact link messages;
- dataspace v1/v2 and fixed-point datatypes of either byte order;
- layout v1-v3 in the compact, contiguous and chunked (v1 B-tree type 1) classes;
- deflate-only filter pipelines;
- chunks with filter-mask bit 0 set, which are copied raw;
- partial edge chunks in any rank. Missing chunks are an error.

`event_id` is chunked at 32,000 elements with deflate level 1. Each run yields
`samples/<id>/event_id_u32/RB<investigation>_SANS2D<run>.bin`.

`scripts/synth_h5.py` writes synthetic files for the self-test that `build.sh`
runs first (`sans2d.py selftest`). The synthetic files cover:

- v1 and v2 object headers;
- a compact-link group;
- an out-of-order 2-level chunk B-tree;
- a raw (mask = 1) chunk;
- 1-D and 3-D partial edge chunks;
- big-endian conversion;
- a corrupted deflate chunk;
- rejection of histogram-only, `total_counts`, out-of-range, wrong-lattice and
  too-small runs, plus a histogram that exceeds the events.

## Verification (`verify.sh` → `scripts/verify_events.py`)

- Index fields, size = 4 x `value_count`, SHA-256, and min/max recomputed from
  the stored bytes.
- Each sample re-decoded from its pinned source file and compared byte for byte.
- `total_counts` equal to the event count.
- **Physical cross-check** against a different dataset of the same file. The
  run's `detector_1/counts` histogram, summed over the 481 TOF bins, must never
  exceed the number of events with that spectrum ID, and must hold at least 90%
  of all events. In the probed runs it holds 99.4-99.9%; the rest fall outside
  the histogram TOF window.
- Non-degeneracy: at least 1,000 distinct IDs, no ID with 80% or more of the
  events, and a non-decreasing fraction below 0.99 (the stream is not sorted).
- One run per investigation, at least 20 samples, the floors and the 1 GB cap,
  and manifest `sample_count`/`total_size_bytes` equal to the realized output.

## Novelty

New source (STFC ISIS ICAT/IDS) and new measurement type
(`neutron_event_pixel_id`). The existing neutron recipes are NCNR histogram
counts (`ncnr_ng7sans_ornl_detector_counts_i16`,
`ncnr_bt1_powder_diffraction_counts_u16`), IMAT imaging projections
(`zenodo_imat_neutron_projections_f32`) and evaluated cross sections. The
nearest event-style families are event-camera addresses and EER electron
positions, but those are sorted raster positions within a frame. These values
are unsorted detector-spectrum IDs of scattered neutrons on a tube lattice.

## Scope and caveats

- Realized: 70 samples (70 of the 72 pinned investigations). They hold
  82,926,485 events in 331,705,940 bytes; the median is 1,093,894 events per
  run and the range is 0.65-2.2 M. Investigations 2010205 and 2010517 have no
  admissible run: all three ranked candidates of each are 25-bin histogram
  runs (`detector_1/counts` [1, 122880, 25]), so they are skipped and the
  reasons are kept under `downloads/<id>/rejected/`. No fall-back rank was
  needed elsewhere.
- Four runs have narrow footprints (about 20,000-23,000 distinct spectra in
  RB2000004, RB2220642; and RB2010687 with about 58,000; RB2320109 with about
  65,000). They are probably partly masked or partly shadowed detectors, so
  they are kept as genuine runs.
- Only about 25-40% of each downloaded file is `event_id`; the rest is the
  unused compressed histogram, time offsets and logs. The whole file is needed
  because HDF5 metadata is spread through it.
- Sample spatial distributions differ by experiment. This is one instrument
  and one lattice, but not one sample type.
