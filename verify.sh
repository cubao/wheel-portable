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
  case "$WHEEL" in
    notshapely-*) python -c "import notshapely as n; assert n.Point(1,2).x==1; assert n.extras.Flatbush.load([(1,2)]).search((1,2))==[0]" ;;
    pybind11_geobuf-*) python -c "import pybind11_geobuf as g, pathlib, os; assert os.access(pathlib.Path(g.__file__).with_name(\"pbf_decoder\"),os.X_OK)" ;;
  esac
  mkdir -p /tmp/check/build
  cp -R /project/tests /tmp/check/
  for item in data pyproject.toml docs scripts benchmarks reference src README.md; do
    if [ -e "/project/$item" ]; then cp -R "/project/$item" /tmp/check/; fi
  done
  python -m pytest -p no:cacheprovider -q /tmp/check/tests
'
