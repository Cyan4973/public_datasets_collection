# Pierre Auger Open Data SD-1500 vertical events: WCD PMT FADC traces (float32)

Calibrated surface-detector traces of real cosmic-ray air showers recorded by
the Pierre Auger Observatory (Malargüe, Argentina). Every triggered
water-Cherenkov station (WCD) has three 9-inch PMTs, and each PMT records
768 FADC bins at 40 MHz (25 ns per bin, 19.2 µs in total, UB electronics).
The Collaboration publishes these traces with the baseline subtracted, in units
of VEM peak, rounded to 0.01.

- Source: <https://opendata.auger.org/data.php>, release 3 (2024-03-20),
  SD-1500 vertical dataset (`evsel=1`, zenith 0–60°, 22,731 events, the 10%
  sample of the ICRC-2019 dataset, reconstructed with Offline
  v3r99p1-icrc-2019; the 2018 events, 68 of the 1,197 pinned ones, carry the
  patch release v3r99p2a-icrc-2019 with an identical schema and 768-bin VEM
  traces. Both versions are accepted; each event's version is recorded in the
  index and the trace_layout sidecar).
- License: **CC BY-SA 4.0**. The portal index says: "The Open Data are
  released under the (CC BY-SA 4.0) International License. All datasets have
  a DOI that you are requested to cite…". DataCite for
  10.5281/zenodo.10488964 (version 3) gives `rightsIdentifier = cc-by-sa-4.0`.
  `download.sh` re-checks the license sentence and the DOI on the live index
  page.
- Citation: Pierre Auger Collaboration, *Auger Open Data release 2024*,
  DOI [10.5281/zenodo.10488964](https://doi.org/10.5281/zenodo.10488964)
  (concept DOI 10.5281/zenodo.4487612). Derived copies must carry attribution
  and the same license. The Collaboration does not endorse derived work.

## Selection (pinned)

`display_selection.php?evsel=1` lists all 22,731 SD-1500 vertical event IDs
in ascending order. The recipe takes every 19th ID starting at index 0, which
gives **1,197 events** spread uniformly across the whole selection, from the
first event (January 2004) to the last listed ID. That ID list, plus the
Content-Length, ETag and Last-Modified that a HEAD request returned on
2026-11-30, is pinned in `events.tsv` (449,763,710 bytes in total).
`discover.sh` documents the resolution and records the SHA-256 of both ID
lists, so you can audit drift. The download itself never consults the live
selection.

The Zenodo bulk zip (826 MB) holds the same files, but Zenodo returned 403
to this network. The recipe therefore makes paced per-event GETs to
`https://opendata.auger.org/releases/3/data/dataSD1500/Auger_<evid>.json`.

## Output

- One sample per event:
  `samples/<id>/auger_sd1500_wcd_pmt_trace_vem_f32/Auger_<evid>.bin`, a
  little-endian float32 matrix of shape `[n_traces, 768]`.
- Trace order: stations in source JSON order, then `pmt1`, `pmt2`, `pmt3`.
- Missing PMTs: the source publishes a dead or absent PMT as an empty list.
  These are skipped without padding and listed in
  `filtered/<id>/trace_layout.jsonl` (`missing_pmts`) and in the index
  (`missing_pmt_count`).
- Strict length rule: any non-empty trace that is not exactly 768 bins long
  is fatal.
- Auxiliary data (sidecar only, never a primary series): for each station,
  `sat` (saturation flag), `signal`/`dsignal`, `t`/`dt`,
  `signalStartBin`/`signalStopBin`, `isSelected`, `spDistance`, and event
  `gpstime`, energy and zenith. All of these live in `trace_layout.jsonl`.
- Index rows also carry `shape`, `event_id`, station, trace and missing
  counts, `min`/`max` (computed from the stored float32), `baseline_fraction`,
  `top_value`/`top_value_fraction`, the source SHA-256 and the sample SHA-256.

## Representation (`derived_operational_numeric`)

The values are the Collaboration's published pseudo-raw form,
`(ADC − baseline) / VEM_peak` rounded to 0.01. Integer ADC counts are not
published.

- Each PMT has its own lattice. One ADC count equals 1/VEM_peak, which is
  about 0.01–0.02 on some PMTs and about 0.5–0.6 on others.
- The recipe does not try to recover integers.
- Each value is stored as the float32 nearest to the published decimal.
  float32 is the natural width for these decimals; float64 would be widening.
- The published sign of `-0.0` is preserved (bit pattern `0x80000000`).

Saturated stations near the shower core are kept exactly as published,
because they are part of the natural event. Their flag stays in the sidecar.

## Baseline dominance (expected, natural)

Most of each 19.2 µs window is pedestal around 0. In a 10-event probe:

- 80% of values had |v| ≤ 0.02.
- The single most frequent float32 bit pattern (`-0.0` or `0.0`) covered at
  most 34% of a sample.
- Shower pulses reached hundreds of VEM peak (up to 665 in the probe).

This is intrinsic to the detector, not fill. `verify.sh` fails any sample
that:

- is constant;
- has fewer than 32 distinct values;
- has a peak below 1 VEM peak (an all-baseline event);
- has one value covering more than 90% of it.

## Scripts

- `download.sh`:
  - re-checks the license text and DOI on the portal index;
  - fetches each pinned event with curl (retries, stall detection, 0.25 s
    pacing, resumes by skipping complete files);
  - rejects size mismatches;
  - runs `auger_traces.py validate`, which checks the schema, `meta.format=2`,
    the Offline version (v3r99p1 or v3r99p2a, ICRC-2019), `info.id`, `flags.sd1500=1`/`sd750=0`, theta < 60°,
    unique stations, 768-bin traces and finite numbers;
  - deletes invalid files so a re-run fetches them again;
  - writes `download_manifest.tsv` with the SHA-256 of each file.
- `build.sh` works from local files only and needs the manifest SHA-256s to
  match.
- `verify.sh` re-parses every JSON file independently with `Decimal` tokens:
  - it checks that every bin has at most two decimals;
  - it byte-compares each sample with the float32 re-encoding;
  - it checks the sidecar layout, the index fields, the manifest
    `sample_count`/`total_size_bytes`, the floors, the cap and the degeneracy
    rules.

Pure standard-library Python. Expected scale: about 19 M values (about 77 MB
of float32) from about 450 MB of JSON.
