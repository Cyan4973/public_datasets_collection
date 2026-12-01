# NCNR NG7 30-m SANS raw ORNL detector count frames (2009-2015), int16

Raw neutron count frames from the NIST Center for Neutron Research (NCNR)
NG7 30-m small-angle neutron scattering (SANS) instrument. Each sample is one
raw scattering measurement: the 128x128 ORNL position-sensitive area detector's
per-pixel neutron counts, emitted verbatim as little-endian int16 words from
NCNR's VAX-format raw files.

- Source: <https://www.ncnr.nist.gov/pub/ncnrdata/ng7sans/> (DOI 10.18434/t4201b)
- Scope: cycles 2009-02 .. 2015-11 (the VAX raw-file era with the ORNL
  detector; NG7 moved to int32 NeXus files in 2016, which this recipe does not
  touch). NG7 only (`.SA2_` files); NG3/NGB30 SANS and VSANS are excluded.
- Selection: 8,617 pinned files from 440 experiments in 40 cycles, up to 20
  evenly spaced files per experiment, so that no single experiment dominates.
  Cycle 2012-03 is absent because its server listing gives no SHA-256 for its
  files, and only hash-pinned files are used.
- Output: one `128 x 128` int16 sample (32,768 bytes) per kept scattering
  frame. Realized (build of 2026-11-30): 3,678 samples, 120,520,704 bytes,
  from 409 experiments in 39 cycles (at most 19 frames per experiment).
  Exclusions out of 8,617 files: 2,318 beamstop_out, 1,136 low_total,
  1,362 sparse, 123 compressed_code; 0 structure, 0 detcnt_mismatch,
  0 duplicate_content. Per-frame maxima range from 16 to 32,542 (median
  about 1,350); total counts from 4.1e4 to 1.8e8 (median 1.0e6).

## License and attribution

NCNR Data Management Plan
(<https://www.nist.gov/ncnr/for-users/data-and-tools/ncnr-data-management-plan>):

> All NCNR raw data within the scope stated above are made available to the
> public following an experiment ...
>
> Permission is granted to all for unrestricted use and distribution of all
> NCNR raw data and published data within the scope stated above, subject to
> the following conditions: Publications and presentations that use the raw
> data must cite or acknowledge the researchers who generated the raw data and
> the NCNR must be acknowledged for the use of its facilities in generating
> the raw data.

Proprietary-use and CRADA data are outside the plan's scope and are not posted
on the public server. Attribution: the NIST Center for Neutron Research
(NG7 30-m SANS) and the researchers of each experiment. The VAX headers carry
no personal names. Experiments are identified by cycle and NCNR experiment id
(`<cycle>/NG7SANSnn`), and runs by their file name, whose middle code (e.g.
`SA2_ICE_...`) is the instrument user code. All of these are listed per file in
`sources.tsv` and per sample in the index (`cycle`, `experiment`,
`source_file`, `source_url`). Cite the repository DOI 10.18434/t4201b.

## File format and decode

From NCNR's Igor reduction macros
(`NCNR_User_Procedures/Reduction/SANS/NCNR_DataReadWrite.ipf`, functions
`ReadHeaderAndData`, `SkipAndDecompressVAX`, `Decompress`):

- 33,316 bytes = 514-byte header + 16,401 little-endian I*2 words
  (`GBLoadWave/B/T={16,2}/S=514`).
- Header fields used: run file name (bytes 2-22), `RUN.DETCNT` VAX F_floating
  at byte 47, run type `RAW` at 75, detector type `ORNL  ` at 214 (0xD6),
  beam-stop X position (cm, VAX F_floating, `realw[37]`) at byte 368.
- `SkipAndDecompressVAX` skips every word whose index k satisfies
  `k % 1022 == 0` (VAX segmented-record markers): 17 words at 0, 1022, ...,
  16352. That leaves 16,384 detector words in file order, detector x fastest.
- `Decompress`: words `<= -10000` encode counts above 32767 (4 significant
  digits plus a power of ten). They are not counts.

The recipe emits the 16,384 words bit-for-bit as little-endian int16 in file
order, giving 128 rows of 128 with x fastest. The VAX F_floating decoder
(word-swapped IEEE bits / 4, exponent 0 means zero) was self-tested on
synthetic values. The verifier uses a separate bit-math implementation.

## Frame selection (pinned rule, applied in this order)

1. `structure`: run type `RAW`, detector `ORNL `, and all 17 marker words
   zero. `download.sh` also audits this and fails if more than 2% of files
   break it.
2. `compressed_code`: the frame contains any negative word (an NCNR
   compression code). The whole frame is excluded, so every emitted value is a
   direct count in 0..32767.
3. `detcnt_mismatch`: the header `RUN.DETCNT` differs from the word sum by
   more than VAX-float rounding (`0.5 + sum * 2^-22`). This guards the decode.
4. `beamstop_out`: beam-stop X <= -5 cm. The stop is parked at -15 cm or
   beyond for transmission, empty-beam and direct-beam runs. In-beam values
   observed in probes were -1.4 to +1.0 cm.
5. `low_total`: total counts < 16,384 (mean below 1 count/pixel). This removes
   blocked-beam, empty-cell and test frames.
6. `sparse`: more than 1,638 zero pixels (10%). This removes remaining
   blocked-beam, alignment, lens/very-long-distance and short frames.
7. `duplicate_content`: exact duplicate payloads.

Per-reason counts go to `filtered/<id>/build_summary.json`, and per-file
decisions to `filtered/<id>/decisions.jsonl`. A 96-file random probe across
all cycles kept 42 frames and excluded 26 as beamstop_out, 15 as low_total
and 13 as sparse. None of the probe files had compression codes or nonzero
markers.

## Scripts

- `discover.sh` (author time only, metadata): crawls the JSON-LD listings
  (`?format=jsonld`) of cycles 200901..201512 and their experiments' `data/`
  directories, then runs `scripts/select_sources.py` to write `sources.tsv`.
  It must not be run by `download.sh`.
- `download.sh`: fetches the 8,617 pinned files (287,083,972 bytes) in batches
  of 50 URLs per curl process (connection reuse), pausing 1 s between batches
  and retrying up to 4 passes. Each file is checked against its pinned size
  and SHA-256 before being renamed into place, so re-runs resume. A final
  audit checks the VAX/ORNL structure.
- `build.sh`: applies the rule and writes samples, `index/<id>/samples.jsonl`
  and the filter summaries, using local files only.
- `verify.sh`: independently re-decodes every pinned file (array module and
  bit-math VAX floats), re-derives every keep/exclude decision, byte-compares
  every sample, recomputes min/max from the stored int16 values, rejects
  degenerate frames (fewer than 3 distinct values), and checks the manifest's
  `sample_count` and `total_size_bytes`.

## Caveats

- Count magnitudes depend on exposure, sample-detector distance (1-15.3 m)
  and sample. Frame maxima range from hundreds to about 30k. It is one
  physical regime (raw SANS counts on one detector) with a wide dynamic range.
- Consecutive frames of an experiment can share a configuration. The
  per-experiment cap of 20 evenly spaced files limits near-duplicates.
- Frames whose hottest pixel exceeded 32767 are excluded rather than decoded.
  This slightly under-represents very high-flux exposures.
