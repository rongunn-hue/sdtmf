#!/bin/sh
# usage: sh tests/sdtmf/run.sh   (from the project dir). Generates Python reference data, builds the C core with ASan/UBSan, runs the test.
set -e
H=$(cd "$(dirname "$0")/../.." && pwd)
T=${TMPDIR:-/tmp}/sdtmf_test.$$
mkdir -p "$T"
python3 "$H/tests/sdtmf/gen_ref.py" "$T/ref"
gcc -g -O1 -fsanitize=address,undefined -Wall -Wextra $SDTMF_FLAGS -o "$T/t" "$H/tests/sdtmf/sdtmf_host_test.c" "$H/src/sdtmf/sdtmf.c" -lm
"$T/t" "$T/ref"
rm -rf "$T"
