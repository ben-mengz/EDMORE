#!/usr/bin/env bash
# Copies MicDive, the voice control (/talk), from a checkout of its repository into client/packages/micdive:
#   scripts/sync-micdive.sh ../micdive
# Change the code there, not in the copy. Only package.json and PROVENANCE.md are written here.
set -euo pipefail
source=$(cd "$1" && pwd)
target=$(cd "$(dirname "$0")/.." && pwd)/client/packages/micdive
[ -z "$(git -C "$source" status --porcelain)" ] || { echo "$source has uncommitted changes" >&2; exit 1; }
rm -rf "$target" && mkdir -p "$target"
git -C "$source" archive HEAD LICENSE NOTICE dsh src | tar -x -C "$target"
rm "$target/dsh/cordis.patch.yml" "$target/dsh/test.mjs"
node - "$source/package.json" "$target/package.json" <<'JS'
const { readFileSync, writeFileSync } = require('node:fs')
const [from, to] = process.argv.slice(2)
const { version, license, repository, exports, main, edmore } = JSON.parse(readFileSync(from, 'utf8'))
writeFileSync(to, JSON.stringify({ name: '@edmore/micdive', version, private: true, type: 'module', license, repository, main, exports, edmore }, null, 2) + '\n')
JS
cat > "$target/PROVENANCE.md" <<MD
# MicDive: voice control (\`/talk\`)

Unchanged copy of \`dsh/\` and \`src/\` of MicDive (Apache-2.0, see LICENSE), commit
$(git -C "$source" rev-parse HEAD), made with \`scripts/sync-micdive.sh\`. Only \`package.json\` is EDMORE's own.

It is built on [MiniSkydive](https://github.com/MiG-NJU/MiniSkydive) (Nie et al., Apache-2.0, commit 5af5911). NOTICE lists
everything it uses. Not a product of OpenAI or the MiniSkydive authors; Skydive is a product of OpenAI.
MD
