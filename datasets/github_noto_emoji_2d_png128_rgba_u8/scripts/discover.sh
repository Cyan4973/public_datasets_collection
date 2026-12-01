#!/usr/bin/env bash
# Documentation of how scripts/files.tsv and scripts/excluded.tsv were frozen
# (2026-11-30, selection rule added 2026-12-01). Not part of download/build/
# verify. Uses a blobless clone, so only commits and trees are transferred
# (no PNG blobs, no GitHub API).
# Do NOT pass `-l` to git ls-tree here: sizes force a lazy fetch of every blob.
#
# Selection, in order:
#   1. hyphen-named copies (emoji_*-*.png duplicates of emoji_u*.png blobs)
#      -> excluded, reason hyphen_named_copy
#   2. emoji_u* files whose git blob equals an earlier (name order) file
#      -> excluded, reason duplicate_blob_alias
#   3. skin-tone recolourings (same precedent as the accepted
#      github_fluentui_emoji_3d_render_rgba_u8, which drops tone variants):
#      MOD = {1f3fb..1f3ff}; base(name) = codepoints with every MOD removed.
#      (a) keep every blob-unique file without a MOD codepoint;
#      (b) for each base with no file kept by (a), keep the first file in
#          name order (tone-only shapes, e.g. emoji_u1f3fb.png, mixed-tone
#          couples);
#      (c) all other blob-unique files -> excluded, reason skin_tone_variant,
#          same_as = the kept file of the same base.
set -euo pipefail

COMMIT="99701e07d3d1fe1bdbcdb14964547f0fd592966f"
WORK="${1:-/tmp/autocollect/github_noto_emoji_2d_png128_rgba_u8/discover}"
OUT="${2:-$WORK}"
mkdir -p "$WORK" "$OUT"
cd "$WORK"
[ -d noto ] || git clone --quiet --filter=blob:none --no-checkout https://github.com/googlefonts/noto-emoji.git noto
git -C noto ls-tree "$COMMIT" 2D/png/128/ > ls128.txt          # 3,787 blobs
python3 -I - "$OUT" <<'EOF'
import sys
out = sys.argv[1]
MOD = {"1f3fb", "1f3fc", "1f3fd", "1f3fe", "1f3ff"}
def cps(name):
    return name[len("emoji_u"):-len(".png")].split("_")
def base(name):
    return "_".join(c for c in cps(name) if c not in MOD)
rows = []
for line in open("ls128.txt"):
    meta, path = line.rstrip("\n").split("\t")
    rows.append((path.rsplit("/", 1)[1], meta.split()[2]))
first, unique, excluded = {}, [], []
for name, blob in sorted(r for r in rows if r[0].startswith("emoji_u")):
    if blob in first:
        excluded.append((name, blob, "duplicate_blob_alias", first[blob]))
    else:
        first[blob] = name
        unique.append((name, blob))
for name, blob in rows:
    if not name.startswith("emoji_u"):
        excluded.append((name, blob, "hyphen_named_copy", first[blob]))
kept_by_base = {}
for name, blob in unique:                       # (a) modifier-free
    if not MOD.intersection(cps(name)):
        kept_by_base[base(name)] = name
for name, blob in unique:                       # (b) first file of tone-only bases
    kept_by_base.setdefault(base(name), name)
kept_names = set(kept_by_base.values())
keep = []
for name, blob in unique:
    if name in kept_names:
        keep.append((name, blob))
    else:                                       # (c)
        excluded.append((name, blob, "skin_tone_variant", kept_by_base[base(name)]))
with open(f"{out}/files.tsv", "w") as f:
    f.writelines(f"{n}\t{b}\n" for n, b in keep)
with open(f"{out}/excluded.tsv", "w") as f:
    f.write("name\tgit_blob_sha1\treason\tsame_as\n")
    f.writelines("\t".join(r) + "\n" for r in sorted(excluded))
reps = sorted(n for n, _ in keep if MOD.intersection(cps(n)))
print(f"blob_unique={len(unique)} kept={len(keep)} excluded={len(excluded)} tone_only_representatives={len(reps)}")
# blob_unique=3728 kept=1711 excluded=2076 tone_only_representatives=13
EOF
git -C noto ls-tree "$COMMIT" README.md 2D/svg/LICENSE
