#!/bin/sh
set -eu
cd "$(dirname "$0")"
"${KIN:-kin}" build bin/invoice.kin
./build/invoice > build/actual.txt
diff -u expected.txt build/actual.txt
cat build/actual.txt
