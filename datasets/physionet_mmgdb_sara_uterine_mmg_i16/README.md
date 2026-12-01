# PhysioNet MMG Database: SARA uterine magnetomyography, int16 codes

This recipe collects the stored signed-16-bit WFDB codes of all 25 uterine
magnetomyography (MMG) recordings in the PhysioNet MMG Database v1.0.0
(DOI 10.13026/C2ZW95). The recordings come from the 151-channel SARA (SQUID
Array for Reproductive Assessment) system at UAMS, Little Rock, placed over
the abdomen of women at term (37-40 weeks). One sample is one complete
recording: a channel-major `[nsig, frames]` int16 array with nsig = 147 or
148 channels and 20,160 to 35,520 frames at 32 Hz (10.5 to 18.5 minutes).

- Source: <https://physionet.org/content/mmgdb/1.0.0/>, files from
  `https://physionet.org/files/mmgdb/1.0.0/`. The physionet-open S3 mirror
  has no `mmgdb` prefix (it returned 404 on 2026-11-30).
- License: Open Data Commons Attribution License v1.0 (ODC-By-1.0). The
  project page states it together with the policy "Anyone can access the
  files, as long as they conform to the terms of the specified license".
  Cite Escalona-Vargas et al., PLoS ONE 10(10), 2015 (PMC4624716), the
  dataset DOI, and PhysioNet.
- Output: one primary series, `mmgdb_sara_uterine_mmg_codes_i16`. It holds 25
  samples, 112,921,920 int16 values and 225,843,840 bytes. The median sample
  has 4,830,720 values; the smallest has 2,983,680 and the largest 5,256,960.

## Run

```bash
bash staging/physionet_mmgdb_sara_uterine_mmg_i16/download.sh   # ~226 MB
bash staging/physionet_mmgdb_sara_uterine_mmg_i16/build.sh
bash staging/physionet_mmgdb_sara_uterine_mmg_i16/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/physionet_mmgdb_sara_uterine_mmg_i16/`.

## What the codes are (and are not)

According to the project page, the original 250 Hz SARA data went through
these steps before publication:

1. downsampled to 32 Hz;
2. band-pass filtered at 0.1-1 Hz, to suppress maternal and fetal cardiac
   signals;
3. notch filtered at 0.25-0.35 Hz, to suppress maternal breathing;
4. segments with maternal movement removed;
5. converted to WFDB with PhysioToolkit's `mat2wfdb`.

So the int16 values are **not instrument ADC codes**. They are the published
requantization of filtered floating-point signals. `mat2wfdb` gives each
channel its own gain and baseline so that the channel spans the int16 range.
Codes reach +-32767, and physical pT = (code - baseline) / gain. Header gains
range from 0.7 to 73,000 codes/pT, and most per-record means fall between
8,000 and 32,000. A channel with a very small gain, such as 0.7 codes/pT in
211_37w2d or 2.2 in 235_39w0d, had a huge physical excursion, most likely an
artifact or a bad sensor. Its codes still span the full int16 range. These
channels are kept and listed in each index row as `low_gain_channels`
(gain < 100 codes/pT). The gain and baseline of every channel are recorded as
index metadata only. The codes are never converted to pT.

Since movement segments were removed, a recording may contain splice points
where the kept segments were joined. The source does not mark them, and this
recipe does not try to detect them.

## Source layout

Each recording is a pair `<id>_<GA>.hea` + `.dat`, for example `202_38w0d`.
The `.dat` holds `nsig` frame-interleaved format-16 little-endian signals.
Channel labels follow the SARA naming: `MRQ3`, `MRQ2`, ..., `MLA2`.
24 recordings have 148 signals. `237_40w2d` has 147, because `MRC2` is
missing. The scripts read `nsig` from each header and never hardcode it.
Header comments carry clinical fields: cervical dilation, days to delivery,
race, BMI and gestation. None of them is emitted.

`RECORDS` also lists `sensorpositions`. That record holds 3 "frames" of
149-channel sensor coordinates in cm, which is geometry, not signal, so it is
excluded and not even downloaded. The two figure PNGs are not downloaded
either.

## What the scripts do

- `download.sh` fetches `SHA256SUMS.txt` and checks it against a pinned
  hash. It then fetches `RECORDS` and the 25 `.hea`/`.dat` pairs with
  resumable, stall-detecting curl, and checks each file against
  `SHA256SUMS.txt` as soon as it arrives. A bad file is deleted, so a re-run
  fetches it again. The script also fetches the project page and fails if
  the page no longer states the ODC-By 1.0 license and the open access
  policy. Finally `scripts/validate_download.py` re-checks every checksum,
  parses every header, requires `.dat size == nsig * frames * 2`, checks the
  pinned totals (25 recordings, 225,843,840 bytes, 763,200 frames), and
  writes `download_inventory.json`.
- `build.sh` (`scripts/mmg_build.py`, with `scripts/mmg_common.py`) uses
  only local files. For each recording it checks the 16-bit WFDB checksum of
  every channel and computes per-channel statistics. It then writes the
  codes channel-major and unchanged as little-endian int16 to
  `samples/physionet_mmgdb_sara_uterine_mmg_i16/mmgdb_sara_uterine_mmg_codes_i16/<record>.bin`.
  It also writes `index/.../samples.jsonl` and
  `filtered/.../ingest_stats.json`, which holds per-channel min, max,
  distinct count, change count, gain, baseline and degeneracy.
- `verify.sh` (`scripts/mmg_verify.py`) shares no code with the build. It
  re-hashes the sources, re-parses the headers with regular expressions,
  re-decodes with `struct '<h'`, and re-checks the checksums. It then
  re-derives every sample byte and every index field and compares them. It
  rejects extra files, duplicates, constant samples and a degenerate
  majority, and checks the manifest `sample_count` and `total_size_bytes`.

The header initial-value field is written as `0` by `mat2wfdb` for every
signal, even though the first sample is not 0, so it is not checked.

## Missing values and degeneracy

Nothing is dropped, clipped or imputed. WFDB's `-32768` invalid-sample code
and the `+-32767` full-scale codes are kept and counted per sample
(`invalid_count`, `pos_full_scale_count`, `neg_full_scale_count`).

A channel counts as degenerate if it has fewer than 32 distinct codes,
changes value on fewer than 5% of steps, or has more than 50% of its codes at
the rails. Degenerate channels are kept and listed per sample in
`degenerate_channels`. Build and verify both fail if any recording has more
than 10% degenerate channels. A 59 KB to 3 MB range probe of two recordings
found no flat channels: all channels had thousands of distinct codes and
over 97% value changes.

Realized (build 2026-11-30): 3,699 channels in total, **0 degenerate**. The
fewest distinct codes on any channel is 1,772 (median 16,152). No `-32768`
codes occur. Every channel has min -32767 and max +32767, with 2 to 4
full-scale codes per channel (median 2): `mat2wfdb` scaled each channel so
that its peak absolute excursion lands exactly on the rail. Values do not
saturate. Three channels have gain below 100 codes/pT: `211_37w2d` MLP3
(48.9) and MLJ3 (0.65), and `235_39w0d` MRC2 (2.25). They hold 3,626, 2,935
and 16,591 distinct codes, so they are not flat. Their small gain means one
huge excursion compressed the rest of the channel into a narrower code
range.

## Novelty

This is the first magnetomyography family in the corpus, and the first
uterine magnetic-field material. The nearest accepted families are:

- `physionet_tpehg_ehg_i16`: uterine activity too, but as *electrical*
  surface potentials, unfiltered, 20 Hz, per-channel samples;
- `openneuro_ds003483_vectorview_meg_mag_i16`: SQUID magnetometry too, but of
  the brain, at 1 kHz, after MaxFilter tSSS, per-channel samples.

These signals differ: they are 0.1-1 Hz band-limited, sampled at 32 Hz, and
scaled to full int16 range per channel. The compression risk is that very
smooth signals may look like other smooth families. `zlsim` decides.
