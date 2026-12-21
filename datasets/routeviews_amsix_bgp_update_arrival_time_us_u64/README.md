# RouteViews route-views.amsix BGP4MP_ET message receive times (uint64 µs)

Collector receive timestamps of every BGP message that the University of
Oregon RouteViews **route-views.amsix** collector (AMS-IX, Amsterdam) logged
from its peers. Each timestamp is Unix-epoch **microseconds**, stored as
little-endian `uint64` in native MRT file order. There is one sample per
15-minute MRT UPDATES file.

- **Collector:** route-views.amsix only. route-views2, linx, eqix and the
  other collectors have different peer sets and burst structure, and are not
  mixed in.
- **Slots:** the fixed 12:00 UTC file (`updates.YYYYMMDD.1200.bz2`, covering
  12:00:00–12:14:59) on the 1st and 15th of every month, 2024-01 to 2026-12.
  That is 72 slots. 70 exist upstream. `updates.20240201.1200.bz2` and
  `updates.20260915.1200.bz2` returned HTTP 404 on 2026-12-20. They are
  skipped and listed in `manifest.toml [schedule].skipped_slots`, never
  replaced by another hour, day or collector. `verify.sh` checks the schedule.
- **License:** CC BY 4.0. The RouteViews page says: "Use of the data created
  and owned by RouteViews ("RouteViews Data") is licensed under a Creative
  Commons Attribution 4.0 International License (CC BY 4.0)." Cite DOI
  10.7264/1y7v-2d90. Commercial derivative works carry the attribution line
  from https://www.routeviews.org/routeviews/licenses/. `download.sh`
  re-checks both pages on every run.

## Quantity and conversion

An MRT (RFC 6396) BGP4MP_ET record (type 17) is laid out as follows:

- a 12-byte common header `>IHHI`: timestamp_s, type, subtype, length;
- for ET records, `length` **includes** the 4-byte microsecond field;
- the body starts with a big-endian `uint32` microsecond field.

The emitted value is:

```
value = timestamp_s * 1_000_000 + usec      (uint64, little-endian)
```

That is the single microsecond instant that the two native fields jointly
encode. There is no offset, sorting, differencing or deduplication. Values run
from about 1.704e15 to 1.797e15, which is 51 significant bits.

## Record policy (same for every file)

- **All type-17 records are kept, whatever the subtype.** This covers the
  MESSAGE family (1, 4, 6, 7, 8–11) and STATE_CHANGE (0, 5). All of them are
  events stamped by the same collector clock in one stream.
  - Realized build (70 files): only subtypes 4 (19,826,951 records) and
    1 (142,316 records, in 40 of the 70 files) occur. No STATE_CHANGE
    records occur, and every record carries a BGP UPDATE message (type 2).
  - Realized subtype counts per sample are in the index (`et_subtypes`).
- **Other MRT types** (for example 16, BGP4MP with seconds only) are skipped
  and counted (`other_mrt_types_skipped`), never widened. More than 1 % of a
  file's records is fatal.
- **Fatal errors:**
  - `usec >= 1e6`;
  - a short ET body;
  - a bad BGP marker or AFI in a MESSAGE-family record;
  - a truncated record or bz2 stream;
  - any value outside `[slot − 120 s, slot + 900 + 120 s]`.
- **Ties and negative deltas** are counted (`ties`, `negative_deltas`) and
  never corrected. More than 10 negative deltas in a file is fatal. The
  realized build has 0 ties and 0 negative deltas in all 70 files: the
  collector writes messages serially, so per-file minimum deltas are
  3–121 µs. The usec field is a real clock reading: its last decimal digit is
  uniform (about 0.10 each), not a counter.
  Other MRT types skipped: none.

## Character of the data (described as it is, not filtered)

- **A bursty point process.** BGP update storms and table transfers produce
  runs of messages tens of µs apart, separated by gaps from milliseconds to
  tens of seconds.
  - Probe deltas: median 16–472 µs, p90 0.2–19 ms, p99 10–66 ms, maximum
    0.08–41 s.
  - zlib compresses the uint64 values 3.0–4.4×, xz 3.9–6.9×.
- **The message rate roughly halves from 2024 to 2026.** bz2 sizes are about
  3.7–7 MB in 2024 and 1.9–3.2 MB in 2026. Median values per file are
  301,205 (2024), 257,752 (2025) and 156,831 (2026).
- **A few slots are dominated by table-transfer bursts after peer session
  resets.** These are 2024-03-01 (19 MB), 2025-05-15 (16 MB), 2025-09-15
  (23 MB) and 2026-09-01 (11 MB). They yield 1,751,721, 830,153, 950,314
  and 599,234 values. Both effects are native and kept.
- **Realized scope:** 70 samples and 19,969,267 values, which is
  159,754,136 bytes of primary output from a 333.5 MB download. Values per
  sample range from 123,214 to 1,751,721 (median 254,689).

## Novelty and neighbours

The nearest local family on the same host is
`routeviews_rv2_rib_bgp_as_path_length_u8`. It uses a different collector
(route-views2), a different file type (RIB TABLE_DUMP_V2, not UPDATES), a
different quantity and a different width.

An early Strict v2 run (`zlsim.py gate`) on probe samples from 5 files
(1.5 MB bz2 prefixes and one full file) returned **OK**, with no clone. The
nearest neighbours were:

| Neighbour | fdist | d_bf | c_top3 |
|---|---|---|---|
| orfeo_hpc_net cumulative bytes | 0.23 | 1.58 | — |
| nist_belltest timetags | 0.32 | 0.16 | 0.16 |
| google_clusterdata2011 task-event µs | 0.34 | — | 0.68 |
| dataverse tbqkd photon timetags | 0.38 | — | — |

The probe's best depth-3 ratio was 6.9× (top operation `zl.delta_int`), with
a production gap of +0.09 %.

## Files

- `discover.sh`: how the slot list, Content-Length sizes and ETags were
  resolved (HEAD per slot). It is not part of the build path.
- `download.sh`: checks the license pages. For each file it HEADs the URL and
  fails on any ETag or size drift, then:
  - resumes with `curl -C -`, stall-bounded;
  - checks the size, the bzip2 magic and `bzip2 -t`;
  - checks that the first MRT record is type 17 inside the slot;
  - writes `SHA256SUMS`.
- `build.sh`: runs the synthetic self-test, then the build decoder
  (`bz2.open` + `struct`), in parallel and resumable per sample. It writes
  `samples/<id>/<id>/updates_YYYYMMDD_1200.u64`, per-sample stats under
  `filtered/<id>/stats/` and `index/<id>/samples.jsonl`.
- `verify.sh`: re-derives every sample with a second, independently written
  decoder and requires byte identity. That decoder uses a chunked,
  multi-stream `BZ2Decompressor`, explicit reassembly of records that span
  chunks, and `int.from_bytes`. It then checks:
  - index fields and counts;
  - min, max and SHA-256 from the stored bytes;
  - the slot window and chronological order;
  - non-degeneracy: at least 10,000 values, at least 50 % distinct, ties at
    most 20 %;
  - the schedule, the manifest totals and the 1 GB cap.
- `scripts/rv_updates.py selftest`: builds a synthetic MRT stream and checks
  both decoders against the expected values at several chunk sizes. The
  stream has records of up to 60 KB that span chunk boundaries, a two-stream
  bz2 split mid-record, skipped type-16 records, STATE_CHANGE_AS4 records and
  ties. The test also confirms that both decoders reject truncated input and
  `usec >= 1e6`.
