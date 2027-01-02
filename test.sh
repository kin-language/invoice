#!/bin/sh
set -eu
cd "$(dirname "$0")"
"${KIN:-kin}" build bin/invoice.kin
./build/invoice > build/actual.txt
diff -u expected.txt build/actual.txt

# Check the optional listeners without binding a port or fetching server packages.
"${KIN:-kin}" check bin/prices.kin
"${KIN:-kin}" check bin/prices-shared.kin
"${KIN:-kin}" check bin/serve.kin
"${KIN:-kin}" check bin/split-persistent.kin
"${KIN:-kin}" check bin/payment-server.kin
"${KIN:-kin}" check bin/signed-samples.kin
"${KIN:-kin}" check bin/draft-server.kin

"${KIN:-kin}" build bin/catalog-quote.kin
"${KIN:-kin}" build bin/quote-skus.kin
"${KIN:-kin}" build bin/quote-prices.kin
"${KIN:-kin}" build bin/quote-lines.kin
"${KIN:-kin}" build bin/quote-review.kin
"${KIN:-kin}" build bin/quote-coverage.kin
"${KIN:-kin}" build bin/promotion-minimums.kin
"${KIN:-kin}" build bin/catalog.kin
"${KIN:-kin}" build bin/catalog-usage.kin
"${KIN:-kin}" build bin/catalog-audit.kin
"${KIN:-kin}" build bin/catalog-promotions.kin
"${KIN:-kin}" build bin/promotion-membership.kin
"${KIN:-kin}" build bin/sync-promotion.kin
python3 tests/catalog.py
"${KIN:-kin}" build bin/import-sqlite.kin
"${KIN:-kin}" build bin/customer-lines.kin
"${KIN:-kin}" build bin/billing-notes.kin
"${KIN:-kin}" build bin/discount-report.kin
python3 tests/sqlite.py
"${KIN:-kin}" build bin/renumber-draft.kin
"${KIN:-kin}" build bin/draft-discounts.kin
python3 tests/renumber.py
"${KIN:-kin}" build bin/record-payment.kin
"${KIN:-kin}" build bin/record-payout.kin
"${KIN:-kin}" build bin/payout-report.kin
"${KIN:-kin}" build bin/create-pickup.kin
"${KIN:-kin}" build bin/outstanding.kin
"${KIN:-kin}" build bin/invoice-pages.kin
"${KIN:-kin}" build bin/payment-report.kin
"${KIN:-kin}" build bin/deliveries.kin
python3 tests/payment.py

"${KIN:-kin}" build bin/check-payment-link.kin
# Exercise launch checks offline. Never grant the requested method and origin.
for grant in --allow-http=GET@https://pay.example --allow-http=HEAD@https://other.example; do
    status=0
    ./build/check-payment-link "$grant" > build/link.txt 2> build/link.err || status=$?
    test "$status" -eq 2
    test ! -s build/link.txt
    test -s build/link.err
done

"${KIN:-kin}" build bin/check-invoice-access.kin
bearer=--allow-http-bearer=INVOICE_API_TOKEN:GET@https://billing.example
# With an empty environment, credential validation stops before DNS.
status=0
env -i ./build/check-invoice-access "$bearer" > build/access.txt 2> build/access.err || status=$?
test "$status" -eq 1
test ! -s build/access.txt
printf 'Invoice credential unavailable.\n' | cmp - build/access.err
status=0
env -i ./build/check-invoice-access --allow-http=GET@https://billing.example \
    --allow-secret=INVOICE_API_TOKEN > build/access.txt 2> build/access.err || status=$?
test "$status" -eq 2
test ! -s build/access.txt
test -s build/access.err

"${KIN:-kin}" build bin/payment-reference.kin
./build/payment-reference --allow-random > build/reference.txt 2> build/reference.err
test ! -s build/reference.err
test "$(wc -c < build/reference.txt)" -eq 41
grep -Eq '^PAY-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$' build/reference.txt
status=0
./build/payment-reference > build/reference.txt 2> build/reference.err || status=$?
test "$status" -eq 2
test ! -s build/reference.txt
test -s build/reference.err

"${KIN:-kin}" build bin/payment-window.kin
./build/payment-window --allow-wall-clock --allow-monotonic-clock > build/window.txt
grep -Eq '^Starts: .+Z$' build/window.txt
grep -Eq '^Expires: .+Z$' build/window.txt
grep -Eq '^Calculation: [0-9]+ us$' build/window.txt
for grant in --allow-wall-clock --allow-monotonic-clock; do
    status=0
    ./build/payment-window "$grant" > build/window.txt 2> build/window.err || status=$?
    test "$status" -eq 2
    test ! -s build/window.txt
    test -s build/window.err
done

"${KIN:-kin}" build bin/coupon.kin
printf '%s' 'action=apply&coupon=WELCOME' | ./build/coupon --allow-stdin > build/coupon.txt
printf 'Preview total: 365 cents\n' | cmp - build/coupon.txt
printf '%s' 'action=clear' | ./build/coupon --allow-stdin > build/coupon.txt
printf 'Preview total: 490 cents\n' | cmp - build/coupon.txt
for form in 'action=apply' 'action=apply&coupon=UNKNOWN' 'action=clear&coupon=' \
    'action=clear&coupon=WELCOME' 'action=apply&action=clear&coupon=MEMBER' 'action=other'; do
    status=0
    printf '%s' "$form" | ./build/coupon --allow-stdin > build/coupon.txt 2> build/coupon.err || status=$?
    test "$status" -eq 1
    test ! -s build/coupon.txt
    test -s build/coupon.err
done

patch_total() {
    printf '%s' "$1" | ./build/coupon --allow-stdin -- --json > build/coupon.txt
    printf 'Preview total: %s cents\n' "$2" | cmp - build/coupon.txt
}
patch_total '{}' 465
patch_total '{"coupon":null}' 490
patch_total '{"coupon":"WELCOME"}' 365
patch_total '{"quantity":3}' 710
patch_total '{"quantity":1,"coupon":"MEMBER"}' 45
patch_total '{"quantity":50,"coupon":null}' 12250
for patch in '{"quantity":null}' '{"quantity":0}' '{"quantity":51}' '{"coupon":"UNKNOWN"}' '{"couopn":null}'; do
    status=0
    printf '%s' "$patch" | ./build/coupon --allow-stdin -- --json > build/coupon.txt 2> build/coupon.err || status=$?
    test "$status" -eq 1
    test ! -s build/coupon.txt
    test -s build/coupon.err
done

"${KIN:-kin}" build bin/checkout.kin
billing='billing[city]=Bern&billing[postalCode]=3011'
pens='items[0][sku]=PEN&items[0][quantity]=2'
book='items[1][sku]=BOOK&items[1][quantity]=1'
printf '%s' "$billing&$pens" | ./build/checkout --allow-stdin > build/checkout.txt
printf 'Checkout total: 490 cents\n' | cmp - build/checkout.txt
printf '%s' "$billing&$book&$pens&shipping%5Bcity%5D=Zug&shipping%5BpostalCode%5D=6300" | ./build/checkout --allow-stdin > build/checkout.txt
printf 'Checkout total: 2139 cents\n' | cmp - build/checkout.txt
printf '%s' "$billing&$pens&items[1][sku]=+pEn+&items[1][quantity]=3" | ./build/checkout --allow-stdin > build/checkout.txt
printf 'Checkout total: 1225 cents\n' | cmp - build/checkout.txt
reject_checkout() {
    status=0
    printf '%s' "$1" | ./build/checkout --allow-stdin > build/checkout.txt 2> build/checkout.err || status=$?
    test "$status" -eq 1
    test ! -s build/checkout.txt
    grep -Fq "$2" build/checkout.err
}
reject_checkout "$billing" '"items":"too_few_items"'
reject_checkout "$billing&$book" '"items":"sparse_list"'
reject_checkout "$billing&items[0][sku]=++&items[0][quantity]=1" '"items[0][sku]":"empty_value"'
reject_checkout "$billing&$pens&items[0][sku]=pen" '"items[0][sku]":"duplicate"'
reject_checkout "$billing&$pens&items[1][sku]=BOOK" '"items[1][quantity]":"missing"'
printf '%s\n' '{"items[1][quantity]":"missing"}' | cmp - build/checkout.err
reject_checkout "$billing&$pens&items[0][unitCents]=1" 'Invalid checkout fields.'
reject_checkout "$billing&$pens&items[1][sku]=UNKNOWN&items[1][quantity]=1" 'items[1][sku]'
for field in 'shipping[city]' 'shipping[city]=' 'shipping[city]=Zug'; do
    reject_checkout "$billing&$pens&$field" '"shipping[postalCode]":"missing"'
done

"${KIN:-kin}" build bin/import.kin
"${KIN:-kin}" build bin/check-labels.kin
python3 tests/invoice_json.py
invoice='{"items":[{"name":"Pen","unitCents":245,"quantity":2}],"discountCents":25}'
printf '%s\n' "$invoice" | ./build/import --allow-stdin > build/import.txt 2> build/import.err
test ! -s build/import.err
diff -u - build/import.txt <<'EOF'
{"items":[{"name":"Pen","unitCents":245,"quantity":2,"discountCents":0}],"discountCents":25,"shipping":null}
Imported total: 465 cents
EOF

"${KIN:-kin}" build bin/import-env.kin
printf '%s\n' "$invoice" | env -i ./build/import-env --allow-stdin --allow-env=INVOICE_FORMAT > build/env.txt
diff -u build/import.txt build/env.txt
printf '%s\n' "$invoice" | env -i INVOICE_FORMAT=cents ./build/import-env --allow-stdin --allow-env=INVOICE_FORMAT > build/env.txt
printf '465\n' | diff -u - build/env.txt
for format in '' csv; do
    status=0
    env -i INVOICE_FORMAT="$format" ./build/import-env --allow-stdin --allow-env=INVOICE_FORMAT </dev/null > build/env.txt 2> build/env.err || status=$?
    test "$status" -eq 1
    test ! -s build/env.txt
    grep -q '^Invalid INVOICE_FORMAT' build/env.err
done
status=0
env -i INVOICE_FORMAT=cents ./build/import-env --allow-stdin </dev/null > build/env.txt 2> build/env.err || status=$?
test "$status" -eq 2
test ! -s build/env.txt
test -s build/env.err

"${KIN:-kin}" build bin/payment-ready.kin
grant=--allow-secret=INVOICE_PAYMENT_TOKEN
env -i INVOICE_PAYMENT_TOKEN=synthetic ./build/payment-ready "$grant" > build/ready.txt 2> build/ready.err
test ! -s build/ready.txt
test ! -s build/ready.err

for assignment in '' INVOICE_PAYMENT_TOKEN= "INVOICE_PAYMENT_TOKEN=$(printf '%04097d' 1)"; do
    status=0
    env -i ${assignment:+"$assignment"} ./build/payment-ready "$grant" > build/ready.txt 2> build/ready.err || status=$?
    test "$status" -eq 1
    test ! -s build/ready.txt
    printf 'Payment credential unavailable.\n' | cmp - build/ready.err
done

status=0
env -i INVOICE_PAYMENT_TOKEN=synthetic ./build/payment-ready --allow-env=INVOICE_PAYMENT_TOKEN > build/ready.txt 2> build/ready.err || status=$?
test "$status" -eq 2
test ! -s build/ready.txt
test -s build/ready.err
if grep -q synthetic build/ready.err; then exit 1; fi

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

"${KIN:-kin}" build bin/archive.kin
"${KIN:-kin}" build bin/latest.kin
"${KIN:-kin}" build bin/save-receipt.kin
"${KIN:-kin}" build bin/receipt-sha256.kin
"${KIN:-kin}" build bin/enroll-reviewer.kin
"${KIN:-kin}" build bin/check-reviewer.kin
"${KIN:-kin}" build bin/encrypt-receipt.kin
"${KIN:-kin}" build bin/decrypt-receipt.kin
out=$(mktemp -d build/export.XXXXXX)
trap 'rm -rf "$out"' EXIT
printf '%s' 'demo-reviewer' | ./build/enroll-reviewer --allow-stdin-password \
    --allow-password-hash --allow-create=reviewer="$out/reviewer.phc" > "$out/stdout" 2> "$out/error"
test ! -s "$out/stdout"
test ! -s "$out/error"
check_reviewer() {
    ./build/check-reviewer --allow-stdin-password --allow-password-verify \
        --allow-read=reviewer="$out/reviewer.phc" > "$out/stdout" 2> "$out/error"
}
printf '%s' 'demo-reviewer' | check_reviewer
printf 'Reviewer verified.\n' | cmp - "$out/stdout"
test ! -s "$out/error"
status=0
printf '%s\n' 'demo-reviewer' | check_reviewer || status=$?
test "$status" -eq 1
test ! -s "$out/stdout"
test ! -s "$out/error"

printf '\000\377\200\r\n' > "$out/scan"
(
    key=$(openssl rand -base64 32)
    RECEIPT_KEY="$key" ./build/encrypt-receipt --allow-stdin-bytes --allow-stdout-bytes \
        --allow-encrypt=RECEIPT_KEY < "$out/scan" > "$out/envelope"
    RECEIPT_KEY="$key" ./build/decrypt-receipt --allow-stdin-bytes --allow-stdout-bytes \
        --allow-decrypt=RECEIPT_KEY < "$out/envelope" > "$out/plain"
    cmp "$out/scan" "$out/plain"
    status=0
    RECEIPT_KEY="$(openssl rand -base64 32)" ./build/decrypt-receipt --allow-stdin-bytes --allow-stdout-bytes \
        --allow-decrypt=RECEIPT_KEY < "$out/envelope" > "$out/stdout" 2> "$out/error" || status=$?
    test "$status" -eq 1
    test ! -s "$out/stdout"
    test ! -s "$out/error"
)

receipt="--allow-create-bytes=receipt=$out/receipt"
./build/save-receipt --allow-stdin-bytes "$receipt" < "$out/scan" > "$out/stdout" 2> "$out/error"
test ! -s "$out/stdout"
test ! -s "$out/error"
status=0
printf 'replacement' | ./build/save-receipt --allow-stdin-bytes "$receipt" 2> "$out/error" || status=$?
test "$status" -eq 1
grep -q 'already exists' "$out/error"
cmp "$out/scan" "$out/receipt"

./build/receipt-sha256 --allow-read-bytes=receipt="$out/receipt" > "$out/stdout" 2> "$out/error"
test ! -s "$out/error"
printf '%s\n' '6171db06a1c89b1ff8ab77e479d5df976ccd88a7b63567b4b18f413649e12ff3' | cmp - "$out/stdout"
status=0
./build/receipt-sha256 --allow-read=receipt="$out/receipt" > "$out/stdout" 2> "$out/error" || status=$?
test "$status" -eq 2
test ! -s "$out/stdout"
test -s "$out/error"

status=0
head -c 1048577 /dev/zero | ./build/save-receipt --allow-stdin-bytes --allow-create-bytes=receipt="$out/oversized" 2> "$out/error" || status=$?
test "$status" -eq 1
grep -q 'exceeds 1 MiB' "$out/error"
test ! -e "$out/oversized"

printf '%s\n' "$invoice" | ./build/archive --allow-stdin --allow-create=archive="$out/archive.json"
status=0
printf '{}\n' | ./build/archive --allow-stdin --allow-create=archive="$out/archive.json" 2> "$out/error" || status=$?
test "$status" -eq 1
grep -q 'already exists' "$out/error"
diff -u build/normalized.json "$out/archive.json"

printf '{}\n' | ./build/latest --allow-stdin --allow-replace=latest="$out/latest.json"
./build/latest --allow-stdin --allow-replace=latest="$out/latest.json" < "$out/archive.json"
status=0
printf 'bad input\n' | ./build/latest --allow-stdin --allow-replace=latest="$out/latest.json" 2> "$out/error" || status=$?
test "$status" -eq 1
diff -u build/normalized.json "$out/latest.json"

for command in archive latest; do
    status=0
    ./build/"$command" --allow-stdin < build/normalized.json > "$out/stdout" 2> "$out/error" || status=$?
    test "$status" -eq 2
    test ! -s "$out/stdout"
    test -s "$out/error"
done
cat build/actual.txt
