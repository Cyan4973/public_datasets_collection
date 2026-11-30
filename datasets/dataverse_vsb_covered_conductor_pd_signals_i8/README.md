# VSB-TUO covered-conductor partial-discharge signals (int8)

Native signed 8-bit ADC codes from VSB-TU Ostrava's contact galvanic
partial-discharge (PD) sensor on 22 kV covered-conductor overhead lines, from
Harvard Dataverse [doi:10.7910/DVN/JYJJ5W](https://doi.org/10.7910/DVN/JYJJ5W)
("Terabyte-Scale Dataset for Partial Discharge Detection in Covered Conductors
via Contact Galvanic Method", Klein et al.). The Kaggle "VSB Power Line Fault
Detection" competition used about 3% of this material. The A/D converter
samples at 40 MS/s with 8 bits. One measurement signal is one phase over one
50 Hz cycle: 20 ms, 800,000 values. It holds the coupled line-voltage sine plus
HF PD pulses, corona and noise.

## License

The pinned Dataverse version 1.1 (released 2026-04-02) is **CC BY 4.0**. The
version JSON reads `license = {name: "CC BY 4.0", uri:
http://creativecommons.org/licenses/by/4.0}`, has no terms of use or access,
and every file has `restricted = false`. Version 1.0 (2026-03-27) was CC BY-NC
4.0 with the same 18 datafiles (same ids and MD5s). `download.sh` checks that
the version is 1.1 and the license is CC BY 4.0, and aborts otherwise.
Attribution: cite the DOI above.

## Scope and selection

The deposit holds 16 `partN_M_X.tar.gz` archives of about 24 GB each (386 GB
in total) plus `feature_vector.csv` and `train_set.tab`. Each archive is an
outer gzip around a GNU tar whose members are `partN_M_X/<measID>_<phase>.bin.gz`.
Each member gunzips to exactly 800,000 raw int8 bytes.

The recipe takes **the same fixed prefix, bytes 0-9,999,999, of every one of
the 16 parts**. Members inside a tar may cluster by station, so the selection
spreads across all parts rather than reading deeper into a few. It keeps every
complete signal member in each prefix, 32-38 per part. The 3 MB probe of
part1_1_A held 8 complete members. Realized output: 564 signals (32-38 per part), 451,200,000 bytes of int8. There is no selection by class, amplitude or content.

`feature_vector.csv` (192.7 MB, MD5-pinned) is downloaded only to attach each
signal's class `annotation` (0-6) as index metadata. Classes do not split or
merge the family: every signal is the same sensor, ADC, sample rate, record
length and unit.

## Files

- `sources.tsv`: the 16 pinned parts (datafile id, full size, Dataverse MD5)
  from the version 1.1 JSON.
- `download.sh`: version and license check, then a ranged prefix of each part
  (`curl --range`, HTTP 206 required, `--max-filesize` guard, stall-based
  abort, resume by requesting only the missing range). Each request
  re-resolves the access API's 303 redirect to a fresh presigned S3 URL; the
  presigned URL is never pinned. It then fetches `feature_vector.csv`
  (resumable, size and MD5 checked). Each prefix must have the exact length
  and must decode to at least 10 CRC-valid 800,000-byte members.
- `build.sh` → `scripts/vsb_tar.py build`: a `zlib.decompressobj(31)` inflate
  of the truncated outer gzip and a hand-written 512-byte header walk (header
  checksums, GNU long names, pax skip). It drops the trailing partial member,
  the directory entry and any member not named `<measID>_<phase>.bin.gz`. Each
  member is `gzip.decompress`ed (CRC and size checked) and its 800,000 bytes
  are written unchanged. A repeated (measID, phase) or a byte-identical signal
  is fatal. It also writes `filtered/<id>/members.tsv` (per-signal stats: rail
  counts, percentiles, H0, 50 Hz fundamental amplitude) and
  `build_summary.json`.
- `verify.sh` → `scripts/verify_samples.py`: re-decodes the prefixes with the
  stdlib `tarfile` stream reader (independent of the build's walker). The
  sample set must equal the complete-member set, byte for byte. It checks
  index and manifest consistency, uniqueness, and degeneracy (at least 16
  distinct codes, no code covering over half the record, 50 Hz fundamental of
  at least 2 codes). It reports the rail share.
- `members.sha256.tsv`: pins the sha256 of every
  kept member. A prefix of the full archive cannot be checked against the
  Dataverse MD5, so these per-member hashes are the content pin.

## Output

- `samples/<id>/vsb_pd_line_voltage_i8/<part>__<measID>_<phase>.bin`: 800,000
  int8 values each.
- `index/<id>/samples.jsonl`: the standard fields plus `min`, `max`, `sha256`,
  `part_file`, `source_member`, `meas_id`, `phase`, `annotation`.

## Known characteristics

- Rail values: the ADC rails are -128 and +127. In the realized build, 75 of
  564 signals (13%) touch a near-rail code (-128 or >= 122; 71 signals hit
  -128 and 56 hit +127) during large PD or interference pulses, but this is
  only 2.03e-5 of all values. They are kept. The build and verify logs report
  the share of signals and values affected.
- Gain spread: the sine amplitude depends on per-station coupling. The
  realized 50 Hz fundamental amplitude is 14.9 / 16.1 / 19.0 / 21.8 / 31.4
  codes (min / p10 / median / p90 / max), so most signals use only about
  +/-30 codes outside pulses. `members.tsv` logs the amplitude of every signal.
- Per-measurement selection: each measID in the prefixes appears with only
  one phase (564 distinct measIDs; phases 1/2/3 = 179/191/194). Members are
  not in measID order inside a tar (they look shuffled), and the deposit holds
  about 1.35 million signals (feature_vector.csv lists 452k measIDs, almost
  all with 3 phases), so a 564-signal draw is expected to contain at most one
  same-measID pair; none occurred.
  Class annotations in the kept set are 0: 552, 1: 7, 2: 3, 3: 1, 5: 1, close
  to the full deposit (1,353,997 signals: 98.4% class 0, 1.0% class 1,
  0.5% class 2, the rest under 0.1% each).
- Per-signal order-0 entropy is 5.13-7.04 bits (median 5.46).
