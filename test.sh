#!/bin/sh
set -eu
cd "$(dirname "$0")"
"${KIN:-kin}" build bin/invoice.kin
./build/invoice > build/actual.txt
diff -u expected.txt build/actual.txt

"${KIN:-kin}" build bin/import.kin
invoice='{"items":[{"name":"Pen","unitCents":245,"quantity":2}],"discountCents":25}'
printf '%s\n' "$invoice" | ./build/import --allow-stdin > build/import.txt 2> build/import.err
test ! -s build/import.err
diff -u - build/import.txt <<'EOF'
{"items":[{"name":"Pen","unitCents":245,"quantity":2,"discountCents":0}],"discountCents":25,"shipping":null}
Imported total: 465 cents
EOF

head -n 1 build/import.txt > build/normalized.json
printf '%s\n' "$invoice" | ./build/import --allow-stdin -- --format=json > build/import.txt 2> build/import.err
test ! -s build/import.err
diff -u build/normalized.json build/import.txt

for mode in cents --format=cents; do
    ./build/import --allow-stdin -- "$mode" < build/normalized.json > build/import.txt 2> build/import.err
    test ! -s build/import.err
    printf '465\n' | diff -u - build/import.txt
done

for extra in extra --format=json; do
    status=0
    ./build/import --allow-stdin -- cents "$extra" </dev/null > build/import.txt 2> build/import.err || status=$?
    test "$status" -eq 2
    test ! -s build/import.txt
    grep -q '^Usage:' build/import.err
done

status=0
printf '%s\n' '{"items":[{"name":"Pen","unitCents":"245"}]}' | ./build/import --allow-stdin > build/import.txt 2> build/import.err || status=$?
test "$status" -eq 1
test ! -s build/import.txt
printf '%s\n' 'Wrong type at /items/0/unitCents' | diff -u - build/import.err

status=0
printf '%s\n' "$invoice" | ./build/import > build/import.txt 2> build/denied.txt || status=$?
test "$status" -eq 2
test ! -s build/import.txt
grep -q -- '--allow-stdin' build/denied.txt

"${KIN:-kin}" build bin/import-file.kin
./build/import-file --allow-read=invoice=build/normalized.json -- --format=cents > build/import.txt 2> build/import.err
test ! -s build/import.err
printf '465\n' | diff -u - build/import.txt

status=0
./build/import-file > build/import.txt 2> build/denied.txt || status=$?
test "$status" -eq 2
test ! -s build/import.txt
test -s build/denied.txt
cat build/actual.txt
