#!/usr/bin/env bash
# Run from the repository root as a regular user on Linux.
set -euo pipefail
test -f tests/helpers/retry_driver.py
if [[ $EUID -eq 0 ]]; then
    echo "Run the fixture as a regular user." >&2
    exit 1
fi
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD:$PWD/tests"
unset PYTHONOPTIMIZE
source_dir="$(dirname "$0")"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
export TMPDIR="$work"
cp "$source_dir"/*.py "$work/"
patch --batch --fuzz=0 -s -o "$work/driver.py" tests/helpers/retry_driver.py < "$source_dir/driver.patch"

if [[ $# -eq 0 ]]; then
    python3 "$work/faults.py"
    python3 "$work/matrix.py"
    exit 0
fi
if [[ $# -ne 1 || $1 != history ]]; then
    echo "Usage: bash $0 [history]" >&2
    exit 2
fi

old=d1d2258f10e73444352de7691cd051ec8bc4c37c
mkdir "$work"/{old,prior,only,replacement,change2,oldpkg,newpkg,changed,higher}
git archive "$old" tools scripts deployment quadlet README.md bundle.py rpms.py deploy.sh build-bundle.sh |
    tar -x -C "$work/old"
python3 "$work/build_media.py" old
python3 "$work/build_media.py" new
unpack_rpm() {
    rpm2cpio "$1" | (cd "$2" && cpio -id --quiet --no-absolute-filenames)
}
unpack_rpm "$work"/prior/*worker*.rpm "$work/prior"
unpack_rpm "$work"/prior/*tools*.rpm "$work/oldpkg"
unpack_rpm "$work"/only/*tools*.rpm "$work/newpkg"
unpack_rpm "$work"/replacement/*rpm "$work/changed"
unpack_rpm "$work"/change2/*rpm "$work/higher"
run_phase() {
    python3 "$work/journey.py" "$1"
}
run_phase old
run_phase continue
for phase in pre post; do
    if run_phase "$phase"; then
        echo "Expected simulated process death during $phase" >&2
        exit 1
    else
        test "$?" -eq 99
    fi
done
run_phase finish
run_phase old
run_phase upgrade
