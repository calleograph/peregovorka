#!/usr/bin/env bash
# release-section.sh <тег> <заголовок раздела> <файл с разделом>: дописать раздел («## Linux …», «## macOS …») в описание выпуска desktop-vX.Y.Z
# и привести название выпуска к набору платформ, которые в нём есть. Workflow Linux и macOS пишут в одно описание почти одновременно:
# чтение и запись не атомарны, поэтому раздел проверяется повторно и дописывается заново, если его затёрла другая запись.
set -euo pipefail
tag="$1"; head="$2"; section="$3"
v="${tag#desktop-v}"
for i in 1 2 3 4 5; do
  gh release view "$tag" --json body --jq .body > body.md
  if ! grep -q "^## $head" body.md; then
    cat body.md "$section" > new.md
    parts=("Windows"); grep -q "^## Linux" new.md && parts+=("Linux"); grep -q "^## macOS" new.md && parts+=("macOS")
    case ${#parts[@]} in 1) p="${parts[0]}" ;; 2) p="${parts[0]} и ${parts[1]}" ;; *) p="${parts[0]}, ${parts[1]} и ${parts[2]}" ;; esac
    gh release edit "$tag" --notes-file new.md --title "Peregovorka для $p $v"
  fi
  sleep $((15 + RANDOM % 15))
  gh release view "$tag" --json body --jq .body | grep -q "^## $head" && { echo "раздел «$head» в описании выпуска $tag"; exit 0; }
done
echo "::error::раздел «$head» не удержался в описании выпуска $tag"; exit 1
