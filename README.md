# Invoice in Kin

Start with [bin/invoice.kin](bin/invoice.kin). It builds a two-item invoice, splits 3,862 cents among payers and compares two rounding policies on the same discount quote.

With `kin` and `blood` on your path, run `./test.sh` to build the commands, check the demo against [expected.txt](expected.txt) and test imports and exports. On Debian, install `g++`, `binutils` and `libre2-dev` for the native RE2 build and `openssl` for disposable test keys.

## Calculate a total over loopback

The optional [listener](bin/serve.kin) validates its routes once before opening the socket. Each request reuses the router, creates its own `NoStore` middleware and uses the same invoice calculator as the CLI.

Use synthetic data only. Other local processes can reach this unauthenticated development server. The default demo and test suite never open a listening socket.

With Blood 0.0.26, run `blood pkg add http --dry-run` from the Kin compiler checkout once to populate the package cache. The dry run may report that adding the dependency requires authority approval. Kin supplies the grants for its frozen server build. Then run these commands from Invoice:

```sh
kin build bin/serve.kin
./build/serve --allow-http-listen=127.0.0.1:8080 \
    --allow-cookie-read=invoice_split_style@127.0.0.1:8080 \
    --allow-cookie-write=invoice_split_style@127.0.0.1:8080
```

Open [Split an invoice](http://127.0.0.1:8080/split) in a browser. The demo splits 3,862 cents four ways: two people pay 966 cents and two pay 965. Change the total or payer count and select **Calculate split**. Use up to nine digits per field without leading zeros. Zero cents is valid, but you need at least one payer.

The [GET form](resources/views/invoices/split.kin.html) puts both fields in the URL. It never saves an invoice or moves money. `formQuery()` reads the submitted values, `single()` rejects duplicates and `planSplit()` uses the same whole-cent calculation as the CLI.

### Show the split in words

In a second terminal, use a dedicated cookie jar to try the one-day display preference. The first GET shows “One person pays 34 cents. 2 people pay 33 cents each.” After deletion, the same GET shows `1 × 34 cents + 2 × 33 cents`.

```sh
base=http://127.0.0.1:8080
jar=build/split.cookies
curl --noproxy '*' -c "$jar" -X PUT "$base/preferences/split-words"
curl --noproxy '*' -b "$jar" "$base/split?cents=100&payers=3"
curl --noproxy '*' -b "$jar" -c "$jar" -X DELETE "$base/preferences/split-words"
curl --noproxy '*' -b "$jar" "$base/split?cents=100&payers=3"
```

Only PUT and DELETE change the preference. The listener stores only `invoice_split_style=words`, never amounts, payer counts or session data. Browsers share cookies across ports on the same host. The exact grants above restrict the listener, not the browser.

### Calculate and display a JSON invoice

In a second terminal, send two 245-cent pens with a 25-cent discount. Expect `465` followed by a newline.

```sh
curl --noproxy '*' --json '{"items":[{"name":"Pen","unitCents":245,"quantity":2}],"discountCents":25}' http://127.0.0.1:8080/total
```

Send the same invoice to `POST /invoice` for an HTML view. Open `build/invoice.html` in a browser to see the line totals after item discounts, the applied invoice discount, shipping and the total due.

`invoiceLine()` takes a `LineItem` and renders a [row](resources/views/components/invoice-line.kin.html) with an escaped name. The [invoice view](resources/views/invoices/show.kin.html) combines those `Html` fragments with the totals. The [layout](resources/views/layouts/app.kin.html) wraps the view in a page header and main region. `Html::document()` adds the title, language, UTF-8 charset and viewport, and `Response::html()` serves the complete `HtmlDocument`.

Rebuild the listener after editing a template. The binary embeds the templates and needs no file access at runtime.

```sh
curl --noproxy '*' --json '{"items":[{"name":"Pen","unitCents":245,"quantity":2}],"discountCents":25}' http://127.0.0.1:8080/invoice -o build/invoice.html
```

Both POST routes read invoice fields only from the body with `$request->json<Invoice>()`. Query parameters cannot supply or override them. Send `Content-Type: application/json` with an optional UTF-8 charset. Missing or unsupported media types, including forms and `+json` types, return 415 for a nonempty body. Invalid invoices return 400. Bodies over 1 MiB return 413. Press Ctrl-C in the first terminal to stop the listener.

Kin’s `Router` matches the path before the method. An unknown path returns 404. `GET /total` returns 405 with `Allow: POST`. Only a matched route runs the `NoStore` middleware, which sets `Cache-Control: no-store` on totals and input errors.

## Inspect an optional HTTPS link check

The default demo stays offline. `check-payment-link` builds a `HEAD` request for `https://pay.example/invoices/INV-007` without credentials, a body or query fields. The reserved `.example` destination has no live payment service.

Inspect the policy and build without sending anything. This command and the full test suite require libcurl with HTTPS and asynchronous DNS (`libcurl4-openssl-dev` on Debian).

```sh
kin permissions bin/check-payment-link.kin
kin build bin/check-payment-link.kin
```

The exact grant `--allow-http=HEAD@https://pay.example` permits `HEAD` on **all paths** at that origin. Granting it allows a network attempt with a three-second timeout and a 1 KiB response body limit. The command prints the HTTP status and exits 0 only for 2xx. It does not follow redirects or confirm payment. The tests never supply the matching grant.

## Inspect bearer access offline

`check-invoice-access` uses `Client::sendBearer` for `GET https://billing.example/invoices/INV-007`. The example below clears the environment so Kin rejects the missing credential before DNS. Expect `Invoice credential unavailable.` on stderr and exit 1. Do not supply a real token.

```sh
kin permissions bin/check-invoice-access.kin
kin build bin/check-invoice-access.kin
env -i ./build/check-invoice-access --allow-http-bearer=INVOICE_API_TOKEN:GET@https://billing.example
```

The grant names the credential, method and origin. Kin binds `INVOICE_API_TOKEN` to this one origin, including its port, but the grant covers every path there. Ordinary HTTP and secret grants cannot substitute for it. The command limits responses to 64 KiB, prints only the HTTP status, and exits 0 only for 2xx. It never retries anonymously.

## Try a reviewer password check

This standalone Argon2id example uses a disposable synthetic password. It does not restrict access to any invoice command or approve an invoice.

```sh
kin build bin/enroll-reviewer.kin
kin build bin/check-reviewer.kin
(
    set -eu
    demo=$(mktemp -d)
    trap 'rm -rf "$demo"' EXIT
    printf '%s' 'demo-reviewer' | ./build/enroll-reviewer --allow-stdin-password \
        --allow-password-hash --allow-create=reviewer="$demo/reviewer.phc"
    printf '%s' 'demo-reviewer' | ./build/check-reviewer --allow-stdin-password \
        --allow-password-verify --allow-read=reviewer="$demo/reviewer.phc"
)
```

Enrollment silently creates a new record and refuses to overwrite it. The read-only check prints `Reviewer verified.` on a match and flags older supported records for refresh without rewriting them. A mismatch exits 1 silently. `printf` avoids adding a newline, which would change the password.

## Save a receipt attachment

```sh
kin build bin/save-receipt.kin
./build/save-receipt --allow-stdin-bytes --allow-create-bytes=receipt=INV-007.pdf < scan.pdf
```

Use a trusted directory. The command saves 1 byte through 1 MiB exactly as received, without checking the file format. It creates the file atomically and never overwrites an existing receipt. Success is silent. Empty or oversized input and file errors exit 1. Missing or incorrect grants exit 2. Text grants cannot substitute for the two binary grants.

## Encrypt a synthetic receipt

Both commands use the fixed context `demo:INV-007:receipt`. The reader knows which tenant, invoice and field to expect independently of the envelope. A different context or key fails with status 1 and no plaintext. This binding does not prevent replay of an older receipt for the same invoice.

```bash
kin build bin/encrypt-receipt.kin
kin build bin/decrypt-receipt.kin
(
    set -euo pipefail
    key=$(openssl rand -base64 32)
    printf 'Sample receipt\n' |
        RECEIPT_KEY="$key" ./build/encrypt-receipt --allow-stdin-bytes --allow-stdout-bytes --allow-encrypt=RECEIPT_KEY |
        RECEIPT_KEY="$key" ./build/decrypt-receipt --allow-stdin-bytes --allow-stdout-bytes --allow-decrypt=RECEIPT_KEY |
        cmp - <(printf 'Sample receipt\n')
)
```

Run this example in Bash. A successful comparison is silent. The subshell discards the one-time key on exit. Use synthetic data only. Both commands require redirected binary output, and neither has permission to perform the other operation.

## Check a saved receipt

```sh
kin build bin/receipt-sha256.kin
./build/receipt-sha256 --allow-read-bytes=receipt=INV-007.pdf
```

Compare the printed SHA-256 checksum with a trusted copy to spot changes. The command hashes the exact file bytes and prints one lowercase hex line. It accepts the same 1-byte to 1-MiB range as `save-receipt`. Hashing needs no secret or signing grant. A checksum alone cannot authenticate the sender.

## Generate a public payment reference

```sh
kin build bin/payment-reference.kin
./build/payment-reference --allow-random
```

Each run prints `PAY-` followed by a lowercase UUID v4. This public label grants no access and is separate from the `INV-007` invoice numbers used for reconciliation. Only this command needs `--allow-random`. If the random source fails, the command exits with status 1 without printing a reference.

## Preview a payment window starting now

```sh
kin build bin/payment-window.kin
./build/payment-window --allow-wall-clock --allow-monotonic-clock
```

`Clock::now()` sets the start of a 30-minute window. `Clock::tick()` and `elapsedSince()` measure the expiry calculation in whole microseconds, which can be zero. The preview prints both timestamps in UTC and sends no link. Only this command needs the two clock grants.

## Pipe in an invoice

```sh
kin build bin/import.kin
printf '%s\n' '{"items":[{"name":"Pen","unitCents":245,"quantity":2}],"discountCents":25}' | ./build/import --allow-stdin
```

The importer reads one UTF-8 JSON invoice up to 1 MiB. On success it prints the invoice with defaults and the total to stdout, then exits with status 0. The example prints `Imported total: 465 cents`.

Choose an output format after the `--` separator. `--format=preview` is the default. `--format=json` prints only the invoice with defaults, so another command can read it. `--format=cents` prints only the integer total. This pipeline prints `465`:

```sh
printf '%s\n' '{"items":[{"name":"Pen","unitCents":245,"quantity":2}],"discountCents":25}' |
    ./build/import --allow-stdin -- --format=json |
    ./build/import --allow-stdin -- --format=cents
```

The original `--allow-stdin -- cents` shorthand still works. Use either the shorthand or one `--format=value` option. Invalid or conflicting options print usage to stderr and exit with status 2.

Invalid input or a failed read produces a diagnostic on stderr, leaves stdout empty and exits with status 1. Without `--allow-stdin`, Kin exits with status 2 before reading input. Run `kin permissions bin/import.kin` to inspect its effects. The original `./build/invoice` demo needs no input or flag.

## Configure the output for a pipeline

`import-env` reads the output format from `INVOICE_FORMAT` instead of command-line options. This example prints `465`:

```sh
kin build bin/import-env.kin
printf '%s\n' '{"items":[{"name":"Pen","unitCents":245,"quantity":2}],"discountCents":25}' |
    INVOICE_FORMAT=cents ./build/import-env --allow-stdin --allow-env=INVOICE_FORMAT
```

Only an unset variable defaults to `preview`. Set it to `preview`, `json` or `cents`. Empty, unsupported, invalid UTF-8 or over-32-byte values exit with status 1. The named grant is required even when unset. Omitting it exits with status 2.

## Check payment credential readiness

`payment-ready` checks for 1 to 4,096 bytes in `INVOICE_PAYMENT_TOKEN`. It does not authenticate, contact a payment service or print the credential. No other command needs this grant. Try it with an isolated synthetic value:

```sh
kin build bin/payment-ready.kin
env -i INVOICE_PAYMENT_TOKEN=synthetic ./build/payment-ready --allow-secret=INVOICE_PAYMENT_TOKEN
```

Success is silent (status 0). Missing, empty and oversized values produce the same diagnostic on stderr (status 1). A missing or incorrect grant exits with status 2. `--allow-env` cannot substitute for `--allow-secret`.

## Read a saved invoice

`import-file` accepts the same formats and 1 MiB limit without requesting stdin. Grant the input named `invoice` a trusted regular file. After `./test.sh`, this example reads the saved invoice and prints `465`:

```sh
./build/import-file --allow-read=invoice=build/normalized.json -- --format=cents
```

To build just this command, run `kin build bin/import-file.kin`. Replace `build/normalized.json` with your file path, relative to the launch directory or absolute. A missing or incorrect grant exits with status 2. Invalid invoice data exits with status 1.

## Save an invoice atomically

Both export commands read one invoice from stdin and save normalized JSON with defaults. `archive` creates a new file and refuses to overwrite it. `latest` creates or atomically replaces the destination. Try both in a fresh directory after `./test.sh`:

```sh
out=$(mktemp -d build/invoices.XXXXXX)
./build/archive --allow-stdin --allow-create=archive="$out/007.json" < build/normalized.json
./build/latest --allow-stdin --allow-replace=latest="$out/latest.json" < "$out/007.json"
```

Use a trusted directory. The two grants are not interchangeable. Success is silent. Invalid invoices, input or output over 1 MiB, and write failures exit with status 1. Missing or incorrect grants exit with status 2. The demo and import commands need no write grants.

## What the demo covers

The [billing code](src/Billing) lives in the `App\Billing` namespace. Kin reads the local PSR-4 mapping in `composer.json` directly.

The [payment deadline](src/Billing/helpers.kin) falls one calendar month after issue. `Date::plusMonthsClamped()` uses the last day of a shorter month, so the January 31, 2024 invoice is due February 29 at 17:00:00. `TimeOfDay` holds the cutoff without consulting a clock or assuming a timezone.

The payment link lasts 30 minutes. `Instant::parse()` reads the explicit `+01:00` offset, so the send time is 23:45:00.125 UTC on February 28. Adding a `Duration` of 1,800 seconds gives 00:15:00.125 UTC on February 29. Expiring the link leaves the invoice deadline unchanged.

The offline preview and `check-payment-link` share the named route `invoices.show` (`/invoices/{id}`). `Router::url()` fills the `id` segment and uses the fixed `https://pay.example` origin. Only the preview adds a query. `Query::fromFields()` takes the calculated cents and original send time, encoding the `+` in `+01:00` as `%2B`. The preview reads the fields back with `$request->query()` and shows 400 if they differ from the originals. These fields are editable previews. A payment service should look up the amount and expiry from its own records.

The [offline HTTP preview](src/Billing/helpers.kin) builds a `HEAD` request for that URL and a simulated `200` response with no body. It reads `Cache-Control: no-store` using a lowercase header lookup. Kin validates both records locally. The status does not establish that the link is live or that anyone paid.

The catalog uses `keyBy()` because each SKU must identify one product. A second `PEN` at index 3 conflicts with the original at index 1. Kin reports both zero-based indexes and rejects the catalog instead of overwriting the price.

`sortBy()` creates a price list without changing the source catalog. The pen and eraser both cost 245 cents, so they appear in their original order, pen first.

The JSON import example decodes an `Invoice` and its `LineItem` records, then prints the full JSON and the calculated total. A 245-cent pen with a 25-cent invoice discount totals 220 cents. Omit `quantity` to use 1. Quoting `unitCents` as `"245"` instead of `245` rejects the invoice and identifies `/items/0/unitCents`.

[`SplitRequest`](src/Billing/SplitRequest.kin) uses `#[Validate]` to require at least one payer. Both `create()` and `with()` return a `Result`. The example rejects a zero-payer update, then uses the original request to split the same amount two ways. Creating a request with −1 payers fails the same check.

The [payment label reader](src/Billing/reconciliation.kin) decodes unpadded Base64URL before checking UTF-8. `SU5WLTAwNyDCtyBDYWbDqQ` reads as `INV-007 · Café`. `_w` decodes to the byte `ff`, which cannot stand alone in UTF-8. `_x` fails earlier because its unused bits are nonzero.

`groupBy()` lists incoming payments by exact memo in first-seen order. The four `INV-007` entries keep their original order, including the pending payment. Reconciliation credits a transfer only when its memo contains exactly one invoice reference. Memos with multiple references stay unallocated.

`Regex->split()` reads stored statuses separated by commas or semicolons. In `unpaid,;SETTLED;settled`, the second field is missing and the third fails the case-sensitive status check.
