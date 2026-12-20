#!/usr/bin/env bash
# Documentation of how lan_files.tsv was resolved (2026-12-20). Not run by the
# pipeline; download.sh uses the committed lan_files.tsv.
#
# 1. `git ls-remote` pins the main commit.
# 2. A depth-1 blobless clone lists the data/lan tree (path + git blob SHA-1)
#    without fetching any blob. GIT_NO_LAZY_FETCH=1 prevents lazy blob fetches
#    (`git ls-tree -l` would otherwise fetch every blob to report sizes).
# 3. One HEAD request per file on the commit-pinned raw URL gives the size.
#    (The GitHub REST tree API is an alternative but is rate-limited for
#    anonymous use.)
set -euo pipefail

COMMIT="${1:-0e81f74d480689a83f6e1e90835c1eb6f7aa0de2}"
WORK="${WORK:-/tmp/autocollect/github_esta_csgo_lan_player_health_timeline_u8/discover}"
mkdir -p "$WORK"
cd "$WORK"

git ls-remote https://github.com/pnxenopoulos/esta.git refs/heads/main
export GIT_NO_LAZY_FETCH=1
[ -d esta_meta ] || git clone -q --depth 1 --filter=blob:none --no-checkout \
  https://github.com/pnxenopoulos/esta.git esta_meta
test "$(git -C esta_meta rev-parse HEAD)" = "$COMMIT"
git -C esta_meta ls-tree -r HEAD data/lan > lan_tree.txt
wc -l lan_tree.txt   # expect 680

mkdir -p hdr
awk '{n=$4; sub("data/lan/","",n); print n}' lan_tree.txt |
  xargs -P 16 -I{} sh -c "curl -sS -I -L --retry 3 --max-time 60 \
    'https://raw.githubusercontent.com/pnxenopoulos/esta/$COMMIT/data/lan/{}' > hdr/{}.h"

python3 - <<'PY'
import re
rows = []
for line in open("lan_tree.txt"):
    _mode, _typ, sha, path = line.split()
    name = path.split("/")[-1]
    head = open(f"hdr/{name}.h").read()
    size = int(re.findall(r"(?im)^content-length:\s*(\d+)", head)[-1])
    rows.append((name, size, sha))
with open("lan_files.tsv", "w") as f:
    f.write("file\tsize_bytes\tgit_blob_sha1\n")
    for r in rows:
        f.write("%s\t%d\t%s\n" % r)
print("files", len(rows), "bytes", sum(r[1] for r in rows))
PY
