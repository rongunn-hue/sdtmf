#!/bin/sh
# usage: sh c/tests/run.sh   (from the repository root). Generates Python reference data, builds the C core with ASan/UBSan, runs the test.
set -e
H=$(cd "$(dirname "$0")/.." && pwd)
T=${TMPDIR:-/tmp}/sdtmf_test.$$
mkdir -p "$T"
python3 "$H/tests/gen_ref.py" "$T/ref"
gcc -g -O1 -fsanitize=address,undefined -Wall -Wextra -o "$T/t" "$H/tests/sdtmf_host_test.c" "$H/src/sdtmf.c" -lm
"$T/t" "$T/ref"
rm -rf "$T"
