# PhysioNet Tappy keystroke hold times, uint16: development report

## Outcome

`physionet_tappy_keystroke_hold_time_u16` is accepted on the first judge pass, with 0 repair cycles used.

The family is per-keystroke **key hold time**: the press-to-release duration of each key. It was logged by the Tappy Windows app while participants with and without Parkinson's disease typed normally on their own PCs. It is stored as little-endian `uint16` counts of 0.1 ms.

- **Novelty:** `new_quantity`.
  - Keystroke dynamics appear nowhere in the local or downstream corpus.
  - The nearest relatives are other human event-duration series, such as the Holter RR intervals in `physionet_rr_healthy_holter_intervals_u16`, and the f32 pointer traces.
- **Strict v2:** verdict OK.
  - Best depth-3 ratio 2.70, top op `zl.tokenize_numeric_sorted`, production gap -0.54%.
  - Nearest family is `tr_train:air_no2`: fdist 0.193, d_bf 0.028, c_top3 0.181. It is not a clone.
  - No redundant, sibling, fill or interleave warnings.

## Source and rights

- **Source:** PhysioNet "Tappy Keystroke Data" v1.0.0, DOI 10.13026/C2K08D, published 2017-10-20 by W. R. Adams.
  - `Archived-Data.zip`: 89,176,393 B, sha256 `d5fb5506…e580`.
  - The ZIP's hash must also appear in the pinned `SHA256SUMS.txt` (167 B, sha256 `87b669ca…`).
  - physionet.org redirects (302) to the anonymous `physionet-open` S3 bucket.
- **Rights:** the project page states "Access Policy: Anyone can access the files, as long as they conform to the terms of the specified license. License: Open Data Commons Attribution License v1.0".
  - `download.sh` saves the page and fails unless the licence name, the access sentence and the DOI are all present.
  - Attribution: Adams 2017 (PhysioNet; PLOS ONE 12(11): e0188226) and Goldberger et al. 2000.
- **Safety:**
  - The data are de-identified: random 10-character user keys, and no typed text or key identity.
  - `Archived-users.zip` (birth year, gender, diagnosis, medication) is never downloaded.
  - `contains_sensitive_data = true` is declared.

## Shape and conversion

- **Natural record:** one per-user monthly log, `Tappy Data/<UserKey>_<YYMM>.txt`, which is tab-separated with 8 fields per keystroke. One file is one sample; files are never concatenated or split.
- **Field:** HoldTime (column 5, `dddd.d` ms). Its digits are concatenated into an integer count of 0.1 ms, so there is no float path or rescale. Latency, flight, hand, direction, date and time are used only to validate lines.
- **Line policy, applied identically by build and verify:** a line is dropped unless all of these hold:
  - exactly 8 fields;
  - the key equals the file key;
  - the date is a valid day inside the file's YYMM, and the time is valid;
  - hand is L, R or S, and direction's second letter equals hand;
  - hold, latency and flight are all `dddd.d`.
- **Value drops:** holds of 0 or above 6553.5 ms are then dropped as well.
- **Skipped members:** files with fewer than 1,000 valid holds (199 members) and files with fewer than 16 distinct holds (2 members on 64 Hz timers: `4GUYFBZMK9_1702` with 8 distinct values and `CPSM4LIXDS_1702` with 13) produce no sample.
- **Timer lattice:** each sample's PC timer lattice is disclosed per sample in the index (`timer_lattice`, `lattice_fractions`).

| Lattice class | Files | Holds |
|---|---:|---:|
| 15.625 ms | 11 | 204,266 |
| 7.8125 ms | 2 | 34,071 |
| 3.906 ms | 113 | 1,417,550 |
| 1.953 ms | 161 | 2,772,887 |
| 0.977 ms | 25 | 1,424,843 |
| finer than 0.977 ms | 109 | 3,360,727 |

## Accepted output

- Series `keystroke_hold_time_0p1ms_u16`, `uint16` little-endian, role primary, `native_numeric`.
- **Samples:** 421 of 622 members, covering 165 users.
- **Primary values:** 9,214,344.
- **Primary bytes:** 18,428,688.
- **Values per sample:** minimum 1,007, median 8,620, maximum 414,784.
- **Values:**
  - Global minimum is 10 (1.0 ms) and maximum is 62,969 (6,296.9 ms); 390 holds are above 1 s.
  - There are 2,120 distinct values, and global entropy is 6.27 bits.
  - Per-sample median holds run from 58.6 to 220.7 ms, with a median of 109.4 ms.
- **Top values (0.1 ms units):** 781 (646,071 occurrences), 938 (496,964), 1094 (394,109), 625 (348,576) and 859 (347,707).
- **Dropped lines in emitted members:** 14,045 zero holds, 1,426 malformed lines and 20 holds above 6553.5 ms, 0.168% of lines in total.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself. It passed in 52 s and verified 421 samples and 9,214,344 values. build.sh reads only the local pinned ZIP.
- **Bytes:**
  - I decoded 8 random samples with `struct '<H'`. Values are plausible hold durations on 0.1 ms grids with timer-step multiples. The worst-case mode fraction is 0.477 and the minimum distinct count is 18.
  - My own naive float parse of `LA6KW35OXK_1607` matched its sample exactly (14,857 values). For `6WBXSDG5BB_1702` the only difference was one line the strict policy treats as malformed.
- **Homogeneity:**
  - Windowed lattice fractions inside the largest "finer" files change over time; for example, `G6OE5CXQPY_1702` has 1.953 ms adherence from 0.57 to 1.00 by window. That fits Windows dynamic timer resolution within one logging process, not separate instruments.
  - The coarse lattices are sub-lattices of the same 0.1 ms grid, with the same unit and magnitude band.
  - This is consistent with the accepted `physionet_ctu_uhb_ctg_fhr_u16`, which disclosed mixed sub-lattices per sample.
- **Zero holds:** they cluster in the 15.625 ms files (about 2.1% of their lines), consistent with sub-tick presses. Dropping them is a disclosed policy affecting 0.15% of lines overall.
- **Rights:** I read the saved project page myself; the ODC-By 1.0 open-access statement covers the files. No credential strings appear in any script.
- **Novelty:** `novelty.py` matches only the physionet.org host. The terms and the type, instrument and archive each return 0 hits locally and downstream.
