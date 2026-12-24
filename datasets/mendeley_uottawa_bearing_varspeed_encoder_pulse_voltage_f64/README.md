# uOttawa variable-speed bearing rig: incremental shaft-encoder pulse voltage (float64)

Source: Huang, H. & Baddour, N., *Bearing Vibration Data under Time-varying
Rotational Speed Conditions*, Mendeley Data, version 2,
doi:[10.17632/v43hmbwxpm.2](https://doi.org/10.17632/v43hmbwxpm.2), licensed
CC BY 4.0. Associated article: Huang & Baddour (2018), *Data in Brief* 21,
1745-1749, doi:10.1016/j.dib.2018.11.019.

## What is collected

Each of the 60 `.mat` files holds two 2,000,000 x 1 double vectors, 10 s at
200 kHz:

- `Channel_1`: accelerometer vibration. **Not collected.** Bearing vibration
  on a dense ADC lattice is already in the corpus and would be a Strict v2
  clone.
- `Channel_2`: the output voltage of the 1024-CPR incremental shaft encoder.
  **This is the only primary series.**

The encoder signal is a two-level square pulse train. The low state sits near
0.04 V and the high state near 4.2 V, with edge overshoot or ramp samples and a
few ADC codes of noise. Its frequency follows the speed profile of the
recording. All values lie on one affine ADC lattice, offset + k x
0.0003287743 V, and none round-trips through float32. Float64 is therefore the
native width.

Scope: all 60 recordings. They cover 5 health conditions (H healthy, I inner
race, O outer race, B ball, C combined) x 4 speed profiles (A increasing,
B decreasing, C increasing then decreasing, D decreasing then increasing) x
3 trials. There is one sample per recording, so 60 samples x 16,000,000 B =
960,000,000 B.

| series | samples | values | bytes |
|---|---|---|---|
| `encoder_pulse_voltage_channel2_f64` | 60 | 120,000,000 | 960,000,000 |

## Pipeline

- `download.sh` fetches the dataset API JSON (licence, DOI, per-file sha256)
  and the whole-dataset zip (799,407,431 B). The zip comes from
  `public-api/zip/v43hmbwxpm/download/2`, which 302-redirects to a presigned S3
  URL that expires after about 300 s. The script therefore re-resolves the URL
  on every attempt and resumes the `.part` file with an explicit `Range`. On
  each response it checks for HTTP 206, the exact Content-Range and the pinned
  ETag. After the transfer, `scripts/uottawa.py validate-download` checks:
  - the API identity and licence;
  - the 60 pinned names, sizes and sha256 in `scripts/members.tsv`;
  - the zip size and central directory;
  - for every member: inflate plus CRC, publisher sha256, and the MAT v5
    header.

  The per-file `public-files` URLs are Cloudflare-challenged and are not used.
- `build.sh` runs a synthetic MAT-in-zip decoder self-test. It then reads each
  member in place from the zip and checks its sha256. It selects the
  variable named `Channel_2`, which must be double [2000000, 1] miDOUBLE, and
  writes its bytes unchanged as `<stem>.f64`. Finally it writes
  `index/<id>/samples.jsonl`, with health, speed profile, trial, min/max from
  the stored float64, state changes and sha256.
- `verify.sh` uses its own zip central-directory reader, raw inflate and MAT
  walker. It byte-compares every sample and recomputes the statistics. It
  rejects any sample that is not a two-level encoder signal: for example a
  swapped vibration channel, an off-lattice sample, a constant or duplicate
  sample, or one where a single value fills at least 80%. It also checks the
  manifest totals.

## Notes

- The download is about 1.7x the collected bytes after inflation. Roughly half
  of every MAT file is the excluded accelerometer channel. There is no
  per-file or per-variable projection (per-file URLs are blocked, and members
  are deflate streams).
- Nearest corpus family by vocabulary:
  `dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64`, an absolute
  encoder whose voltage is a once-per-revolution 0-5 V sawtooth. This recipe is
  an incremental encoder's two-level pulse train at 200 kHz, which is a
  different waveform and statistics (zlib about 4x on the probe file).
