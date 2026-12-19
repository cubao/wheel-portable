#!/bin/sh
set -eu
# Run from the checkout with the built wheel and optional offline dependencies.
wheel=$(basename "$1")
dir=$(cd "$(dirname "$1")" && pwd)
project=$(cd "${2:-../notshapely}" && pwd)
case "$wheel" in
 *musllinux_1_2_x86_64.whl) platform=amd64; image=python:3.12-alpine ;;
 *manylinux*_x86_64.whl) platform=amd64; image=quay.io/pypa/manylinux_2_28_x86_64 ;;
 *manylinux*_aarch64.whl) platform=arm64; image=quay.io/pypa/manylinux_2_28_aarch64 ;;
 *) exit 2 ;;
esac
docker run --rm --platform "linux/$platform" -v "$dir:/w:ro" -v "$project:/project:ro" \
  -e "WHEEL=$wheel" -e PIP_NO_INDEX "${IMAGE:-$image}" sh -ec '
  if command -v auditwheel >/dev/null; then auditwheel show "/w/$WHEEL"; fi
  export PATH=/opt/python/cp312-cp312/bin:$PATH
  python -m pip install --find-links=/w --find-links=/w/deps "/w/$WHEEL" pytest shapely
  cd /tmp
  python -c "import notshapely as n; assert n.Point(1,2).x==1; assert n.extras.Flatbush.load([(1,2)]).search((1,2))==[0]"
  python -m pytest -p no:cacheprovider -q /project/tests
'
