# Invoice in Kin

Start with [bin/invoice.kin](bin/invoice.kin). It builds a two-item invoice, splits 3,862 cents among payers and compares two rounding policies on the same discount quote.

With `kin` and `blood` on your path, run `./test.sh` to build the commands, check the demo against [expected.txt](expected.txt) and test imports and exports. On Debian, install `g++`, `binutils` and `libre2-dev` for the native RE2 build and `openssl` for disposable test keys.

The SQLite fixtures need Python 3 with `sqlite3`. Migrations and writes also need Linux with `/proc/self/fd`.

## Cache Blood packages

Before the first offline build, run these commands individually from the **Kin compiler checkout** with Blood 0.0.30:

| Command | Needed for | Expected exit |
| --- | --- | --- |
| `blood pkg fetch` | Pinned crypto packages and native archive | 0 |
| `blood pkg add bsqlite --caps Clock,Fs,Random,Stdio --dry-run` | SQLite fixtures | 0 |
| `blood pkg add http --dry-run` | HTTP and HTTPS listeners | 3 |
| `blood pkg add tls.awslc --dry-run` | HTTPS listeners and optional Valkey cache | 3 |
| `blood pkg add redis --caps Clock,Fs,Net,Random --dry-run` | Optional Valkey cache and persistent sessions | 3 |

The last three dry runs cache the sources before reporting `authority approval required` (exit 3). Leave Kin's manifest unchanged. Kin grants the generated program the dependencies it needs. Return to the Invoice checkout to run `./test.sh` or build a listener.

## Cache public prices on loopback HTTP

The [price listener](bin/prices.kin) serves `GET /prices` on `127.0.0.1:18492`. It sorts four public products by price and stores only their SKUs and unit prices in cents. The fixed key `prices:v1:public` never includes request data. Keep customer discounts, invoices and sessions off this listener.

After caching the HTTP packages, run the [loopback test](tests/prices.py) or start the listener yourself:

```sh
kin build bin/prices.kin
python3 tests/prices.py
./build/prices --allow-http-listen=127.0.0.1:18492 \
    --allow-http-cache-read=prices@http://127.0.0.1:18492 \
    --allow-http-cache-write=prices@http://127.0.0.1:18492
```

Run `curl -i http://127.0.0.1:18492/prices` twice in another terminal. The first response shows `X-Cache: miss`. A second request within two seconds shows `hit` without extending the expiry. Restarting the listener clears the cache. If storing the fresh list fails, the listener still returns the prices with `X-Cache: uncached`.

### Share public prices across listeners with Valkey (optional)

Keep using `bin/prices.kin` for a local cache. The separate [shared listener](bin/prices-shared.kin) uses the [same public catalog](src/Billing/PublicPrices.kin) and two-second expiry on port 18493. Only this version needs Valkey. If Valkey is unavailable, the handler rebuilds the public list and returns `uncached` on a failed write. It never switches to a local store.

After caching the optional packages, inspect and build the example without connecting to a store:

```sh
kin permissions bin/prices-shared.kin
kin build bin/prices-shared.kin
```

These are the four grants for the illustrative configuration. **Do not send credentials to the example host.** Before running, replace the DNS name and cache namespace in the source and grants with your own, then rebuild. Supply `INVOICE_CACHE_PASSWORD` through the host's secret manager. The grant contains only the variable name.

```text
--allow-http-listen=127.0.0.1:18493
--allow-http-cache-read=invoice_demo_prices@http://127.0.0.1:18493
--allow-http-cache-write=invoice_demo_prices@http://127.0.0.1:18493
--allow-http-valkey=invoice_demo_prices:v1:INVOICE_CACHE_PASSWORD@rediss://prices.example.com:6379
```

Use a distinct namespace per environment. Kin prefixes the public key with `kin:invoice_demo_prices:v1:`. Increment `cacheVersion` and the grant version together if the cached JSON format changes.

## Calculate a total over loopback HTTPS

The optional [listener](bin/serve.kin) validates its routes once before opening the socket. Each request reuses the router and uses the same invoice calculator as the CLI. Kin sets `Cache-Control: no-store` on every session listener response, including errors.

`maxConnections: 4` lets the listener handle up to four HTTPS connections at once, including TLS handshakes. `maxHandlers: 2` lets a second browser use the calculator while the first saves a default. Kin processes requests for the same live session one at a time, in the order it finishes reading them.

One more request for that session can wait up to a second without occupying a handler. A third overlapping request or a wait timeout returns 503. Kin rechecks the session and CSRF proof before a waiting write runs.

Clients can reuse one HTTPS connection for up to 50 requests, including the first. Kin closes idle connections after 1.5 seconds, or sooner if a waiting client needs a slot. Kin reads cookies separately for each request and checks the Origin and CSRF proof on every write.

On Ctrl-C or SIGTERM, Kin stops accepting connections, closes unfinished uploads and handshakes, and returns 503 to queued session requests. With `drainTimeoutMs: 5000`, running handlers, responses and TLS shutdown share a five-second budget. If it expires, Kin closes the remaining sockets and waits for workers before exiting with an error. A write can still commit even if the client misses the reply.

Use synthetic data only. Blood 0.0.30's TLS integration remains unaudited. Other local processes can reach this development server without authenticating. The default demo and test suite never open a listening socket.

First [cache the HTTPS dependencies](#cache-blood-packages), then run the following commands from Invoice.

This Linux example creates a one-day identity in memory outside the checkout. OpenSSL generates the certificate and private key. Blood serves TLS 1.3. The listener checks the IP address, dates, key and file permissions before binding. Use regular files with no symlinks in their paths.

```sh
(
    set -eu
    kin build bin/serve.kin
    umask 077
    tls=$(mktemp -d /dev/shm/invoice.XXXXXXXX)
    trap 'rm -rf "$tls"' EXIT
    openssl req -new -x509 -days 1 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
        -noenc -subj /CN=invoice -addext 'subjectAltName=IP:127.0.0.1' \
        -addext 'basicConstraints=critical,CA:FALSE' -addext 'extendedKeyUsage=serverAuth' \
        -keyout "$tls/invoice.key" -out "$tls/invoice.pem"
    printf 'cert=%s/invoice.pem\n' "$tls"
    ./build/serve --allow-https-listen=invoice@127.0.0.1:8443 \
        --allow-tls-chain="invoice=$tls/invoice.pem" --allow-tls-key="invoice=$tls/invoice.key" \
        --allow-session=invoice@127.0.0.1:8443 \
        --allow-cookie-read=invoice_split_style@127.0.0.1:8443 \
        --allow-cookie-write=invoice_split_style@127.0.0.1:8443
)
```

In a second terminal in Invoice, run the printed `cert=...` line, then define these helpers with curl 7.84 or newer. They verify the loopback IP and keep a private cookie jar beside the disposable certificate. Stop the listener with Ctrl-C to remove both.

```sh
base=https://127.0.0.1:8443
jar=$(mktemp "${cert%/*}/cookies.XXXXXXXX")
invoice_curl() {
    curl -qfsS --noproxy '*' --cacert "$cert" -b "$jar" -c "$jar" -H "Origin: $base" "$@"
}
invoice_write() (
    token=$(invoice_curl -H 'X-CSRF-Token: Fetch' -o /dev/null -w '%header{x-csrf-token}' "$base/session") || exit 1
    test -n "$token" || exit 1
    printf 'X-CSRF-Token: %s\n' "$token" | invoice_curl -H @- "$@"
)
invoice_curl "$base/split"
```

Every POST, PUT, PATCH and DELETE needs exactly one `Origin: https://127.0.0.1:8443` and a CSRF proof, even for anonymous requests and empty bodies. `invoice_write` first sends `GET /session` with `X-CSRF-Token: Fetch`. It keeps the `__Host-csrf-invoice` nonce cookie and passes the returned token as a header through stdin for JSON and bodyless writes. Fetching alone creates no session.

Fetch again after the first save, rotation, logout, expiry or restart. The helper fetches before every write and never retries a write. A missing or invalid proof or origin returns 403 before routing. These checks do not authenticate the caller.

With a certificate your browser trusts, open [Split an invoice](https://127.0.0.1:8443/split). The demo splits 3,862 cents four ways: two people pay 966 cents and two pay 965. Change the total or payer count and select **Calculate split**. Use up to nine digits per field without leading zeros. Zero cents is valid, but you need at least one payer.

The [GET form](resources/views/invoices/split.kin.html) puts both fields in the URL. It never saves an invoice or moves money. `SplitQuery` validates both fields as `Option<Int>` using `$fields->validate<SplitQuery>()`. Omit `cents` to use 3,862 or `payers` to use the session default. `/split?cents=0` splits zero cents. `/split?cents=` returns 400 because neither field uses `#[EmptyAsMissing]`. Bare and duplicate keys also return 400. `planSplit()` uses the same whole-cent calculation as the CLI.

### Show the split in words

Use a dedicated cookie jar to try the one-day display preference. The first GET shows “One person pays 34 cents. 2 people pay 33 cents each.” After deletion, the same GET shows `1 × 34 cents + 2 × 33 cents`.

```sh
invoice_write -X PUT "$base/preferences/split-words"
invoice_curl "$base/split?cents=100&payers=3"
invoice_write -X DELETE "$base/preferences/split-words"
invoice_curl "$base/split?cents=100&payers=3"
```

Only PUT and DELETE change the preference. Both set the `Secure` flag. The cookie contains only `invoice_split_style=words`, never amounts, payer counts or session data. Browsers share cookies across ports on the same host. The exact grants above restrict the listener, not the browser.

### Calculate and display a JSON invoice

Send two 245-cent pens with a 25-cent discount. Expect `465` followed by a newline.

```sh
invoice_write --json '{"items":[{"name":"Pen","unitCents":245,"quantity":2}],"discountCents":25}' "$base/total"
```

Send the same invoice to `POST /invoice` for an HTML view. Open `build/invoice.html` in a browser. Select **Jump to invoice summary** to skip the line items. The `#invoice-summary` link targets the table in the saved file, so it works offline.

The summary table shows the item subtotal after line discounts, the applied invoice discount, shipping and the total due. For totals up to nine digits, the `pre` and `code` elements show a path you can copy to the invoice server, such as `/split?cents=465`.

`invoiceLine()` renders each `LineItem` as a [list item](resources/views/components/invoice-line.kin.html) with an escaped name. The [invoice view](resources/views/invoices/show.kin.html) keeps the variable-length list outside the table. Kin checks the entire table in one template, with slots inside cells and literal `scope` attributes for row and column headers.

The [layout](resources/views/layouts/app.kin.html) wraps the view in a page header and main region. `Html::document()` adds the title, language, UTF-8 charset, viewport and a static description for each page. The descriptions never include invoice details or session values. `Response::html()` serves the complete `HtmlDocument`.

Rebuild the listener after editing a template. The binary embeds the templates. Only the TLS identity files are needed at startup.

```sh
invoice_write --json '{"items":[{"name":"Pen","unitCents":245,"quantity":2}],"discountCents":25}' "$base/invoice" -o build/invoice.html
```

Both POST routes read invoice fields only from the body with `$request->validateJsonRows<Invoice>()`. Query parameters cannot supply or override them. Send `Content-Type: application/json` with an optional UTF-8 charset. After CSRF validation, missing or unsupported media types, including forms and `+json` types, return 415 for a nonempty body. Bodies over 1 MiB return 413.

Invalid invoices return 400 with a JSON array of issues. For example, `{"items":[{"name":"Pen","unitCents":false},{"name":"Book"}]}` gives `["type:/items/0/unitCents","missing:/items/1/unitCents"]`. More than 16 issues return `["limit"]`.

`JsonIssue::fromInputRows` allows row numbers and known line item fields only under `/items`. `JsonIssue::fromInput` allows exact paths for the list itself, the invoice discount and shipping. Neither exposes submitted values or unknown or duplicate key names.

Kin’s `dispatchSessionWith<SplitDefaults, SplitDefaults>` passes the listener’s read-only fallback to the route handler alongside the browser’s session. `state: new SplitDefaults(4)` creates the fallback once at startup. Saving a different count changes only that browser’s session. Deleting the session restores the shared fallback.

The router matches the path before the method and keeps session state on routing errors. An unknown path returns 404. `GET /total` returns 405 with `Allow: POST`.

### Remember a default payer count

Select **Payer defaults** from the calculator. Both pages mark the current link in bold and with `aria-current="page"`. Enter `3` and select **Save default**. The browser follows a 303 redirect back to the form showing **Default saved.** Reload the page: the notice disappears and the count stays at three. Select **Calculator** to start a new split with that count, or [split 465 cents](https://127.0.0.1:8443/split?cents=465) to see three shares of 155 cents.

The form saves a `#[Flash]` notice alongside the count. Only a successful `GET /defaults` returns `SessionReply::ConsumeFlash` to clear the notice. HEAD requests, CSRF token fetches and visits to the calculator leave it pending. The `/session` JSON endpoint uses a separate `PayerCount` record so clients cannot read or supply the notice.

Try saving `03`. The form redirects back with `03` in the input and **Use digits only, without leading zeros.** The saved count above the form stays unchanged. Correct it to `3` and save, or reload to discard the error and return to the saved count.

The [POST form](resources/views/invoices/defaults.kin.html) uses `{{ csrf }}` with `csrf: $session->csrf()`. Kin checks and removes `_token` before `$request->form()` on POST. `$fields->validate<PayerForm>()` checks the inclusive range 1 to 999,999,999. `#[Input(strict: true)]` rejects unexpected fields with a 400 response even when the count is also invalid. In that case the listener saves nothing.

For a payer count error, `FormFeedback::fromFields` uses `remember: ['payers']` to retain only that field from the form body. The template escapes the old input. Duplicate values and values over 512 bytes leave the input blank. A successful form GET consumes the feedback just like the save confirmation.

`POST /session` accepts JSON with one integer `payers` from 1 to 999,999,999. Saving through JSON or rotating the session ID discards any pending form notice. The `__Host-kin-invoice` cookie carries an opaque ID, separate from the display preference. Anonymous reads default to four without creating a session. A `payers` query field overrides the saved count for one calculation only.

```sh
(
    set -eu
    invoice_write --json '{"payers":3}' "$base/session"
    invoice_curl "$base/split?cents=465"
    invoice_write -X PUT "$base/session"
    invoice_curl "$base/session"
    invoice_write -X DELETE "$base/session"
    invoice_curl "$base/session"
)
```

The split shows three shares of 155 cents. PUT rotates the ID and keeps three payers. DELETE revokes it and restores the default of four. Sessions expire after 30 minutes idle or 12 hours total and disappear on restart. The split form stays GET-only.

## Persist a split preference across restarts (optional)

The [persistent HTTPS example](bin/split-persistent.kin) runs separately on port 8444. The original `serve` command still keeps sessions in memory. `GET /split` divides 3,862 cents among four people by default. `POST /split` with JSON `{"payers":3}` saves only the payer count (1 through 12). `DELETE /split` clears the preference. Both writes require the exact origin `https://127.0.0.1:8444` and a fresh CSRF proof: fetch it with `GET /split` and `X-CSRF-Token: Fetch`, retain the cookies and send the returned token in `X-CSRF-Token`.

After caching the HTTPS and Redis packages, inspect and build without a store or credentials:

```sh
kin permissions bin/split-persistent.kin
kin build bin/split-persistent.kin
```

Use a **dedicated standalone Valkey primary** with verified TLS and `maxmemory-policy noeviction`. Never share the price cache, even through another DNS name. Kin checks `ROLE` and `CONFIG GET maxmemory-policy` and requires `EVAL`. If storage is unavailable, requests fail with 503 rather than falling back to memory. A write may have committed even if its reply was lost.

The grants below illustrate the configuration. Replace the example endpoint and namespace in both source and grants before rebuilding. Use the disposable TLS identity described above. Supply a dedicated password and a separate CSRF key (32 random bytes in standard Base64) through the host's secret manager. Never put secret values in grants or send them to the example host.

```text
--allow-https-listen=invoice@127.0.0.1:8444
--allow-tls-chain=invoice=PATH_TO_CERTIFICATE
--allow-tls-key=invoice=PATH_TO_PRIVATE_KEY
--allow-session=split@127.0.0.1:8444
--allow-session-valkey=split:invoice_demo_split:v1:INVOICE_SESSION_PASSWORD:INVOICE_SESSION_CSRF_KEY@https://127.0.0.1:8444=rediss://sessions.example.com:6379
```

Keep the origin, session name, namespace, version and CSRF key stable across compatible replicas. For incompatible changes, drain old replicas and choose a fresh namespace or version. Never reuse a retired namespace: restoring stale sessions can undo logout.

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

## Preview a coupon action

The [coupon example](bin/coupon.kin) reads one URL-encoded form from stdin, up to 4,096 bytes. Each run starts with two 245-cent pens and a 25-cent discount. Applying `WELCOME` replaces the discount with 125 cents, leaving 365 cents due. `MEMBER` leaves 290 cents due. Clearing the discount restores the full 490 cents. Nothing is saved.

```sh
kin build bin/coupon.kin
printf '%s' 'action=apply&coupon=WELCOME' | ./build/coupon --allow-stdin
printf '%s' 'action=clear' | ./build/coupon --allow-stdin
```

`$fields->validate<ApplyCoupon | ClearCoupon>(by: 'action')` selects one strict record by its `#[Equals]` value. `apply` requires a coupon. `clear` rejects the `coupon` key even when blank. An unknown or repeated action, an extra field or an unrecognized coupon exits with status 1 and prints no total.

Pass `--json` to preview a partial change to the same starting invoice. Each command runs independently:

```sh
printf '%s' '{}' | ./build/coupon --allow-stdin -- --json
printf '%s' '{"coupon":null}' | ./build/coupon --allow-stdin -- --json
printf '%s' '{"quantity":3,"coupon":"MEMBER"}' | ./build/coupon --allow-stdin -- --json
```

`Option<?String>` distinguishes an omitted coupon (keep the discount, 465 cents due) from `null` (clear it, 490 cents due) and a code (replace it, 535 cents due for three pens with `MEMBER`). `Option<Int>` lets you omit quantity to keep two pens. An explicit quantity must be an integer from 1 to 50. `null` is invalid.

The form and JSON paths share `CouponPatch`. Both fields default to `Option::none()`, so the form can construct `new CouponPatch(coupon: Option::some(null))` to clear the discount without changing the quantity.

## Preview pickup or delivery

The [checkout example](bin/checkout.kin) reads a URL-encoded form of up to 4,096 bytes. Send one to six lines, each with a SKU and a quantity from 1 to 50. The [catalog](src/Billing/PublicPrices.kin) sets prices for `PEN`, `BOOK`, `PAD` and `ERASER`. Checkout rejects unknown SKUs and submitted prices.

Run `kin inputs bin/checkout.kin` to inspect the JSON declarations without running checkout. Use `kin inputs --no-dev bin/checkout.kin` to exclude development autoloads. With `jq`, find the validation roots declared in the checkout script:

```sh
kin inputs bin/checkout.kin | jq -r '.[] | select(.validationRoot and .file == "bin/checkout.kin") | .record'
```

This prints `Checkout`. Kin marks a record as `validationRoot` when it checks a `validate` call targeting that record. The autoloaded `App\Billing\SampleQuery` also has such a call, even though checkout never runs it. The file filter selects where the record is declared.

In the full report, follow `Checkout`’s `items[*]` to `LineInput` for the SKU normalization steps and quantity range. `LineInput` and `Address` are nested records here, so both have `validationRoot: false`. Submit a numeric index such as `items[0][sku]`, never `*`.

```sh
kin build bin/checkout.kin
billing='billing[city]=Bern&billing[postalCode]=3011'
items='items[0][sku]=+pEn+&items[0][quantity]=2&items[1][sku]=BOOK&items[1][quantity]=1'
printf '%s' "$billing&$items" | ./build/checkout --allow-stdin
printf '%s' "$billing&$items&shipping[city]=Zug&shipping[postalCode]=6300" | ./build/checkout --allow-stdin
```

Two pens at 245 cents each and one notebook at 1,299 cents total 1,789 cents for pickup. Delivery adds 350 cents, bringing the total to 2,139 cents. Billing is required in both cases.

Only SKUs use `#[TrimAscii]` and `#[UpperAscii]`. The form decodes `+` as a space, so `+pEn+` becomes `PEN` before the catalog lookup. A spaces-only SKU fails with `empty_value`. Separate rows can order the same product, but repeating `items[0][sku]` in one row is an error.

`#[Count(min: 1, max: 6)]` reserves 12 fields for `List<LineInput>` and leaves four for the two addresses. Number rows consecutively from zero. Fields can arrive in any order. A gap reports `sparse_list` on `items`; an invalid quantity points to its row, such as `items[1][quantity]`.

`Option<Address>` becomes `None` only when the whole shipping section is absent. Appending `&shipping[city]=` gives `empty_value` for `shipping[city]` and `missing` for `shipping[postalCode]`. The command exits with status 1 and prints only the field codes to stderr, without keeping submitted values.

`ValidationErrors::collect($fields->validate<Checkout>())` returns the typed order or distinguishes field errors, unexpected fields and configuration failures. Strict validation rejects `shipping.city`, `shipping[0]` and unknown fields with `Invalid checkout fields.`

## Pipe in an invoice

```sh
kin build bin/import.kin
printf '%s\n' '{"items":[{"name":"Pen","unitCents":245,"quantity":2}],"discountCents":25}' | ./build/import --allow-stdin
```

The importer reads one UTF-8 JSON invoice up to 1 MiB. On success it prints the invoice with defaults and the total to stdout, then exits with status 0. The example prints `Imported total: 465 cents`.

JSON invoices accept 0 to 4,096 items plus optional shipping. Each line, including shipping, allows up to 255 Unicode code points in its name and a quantity from 0 to 1,000,000. Unit prices and all discounts range from 0 to 999,999,999 cents. Even the largest invoice fits in a signed 64-bit total. Kin checks these bounds when decoding and encoding JSON, including on the HTTPS routes. The importer reports the failed rule and field, for example `Json::Range at /items/0/quantity`.

`Json::validateRows<Invoice>()` checks each item independently. A wrong price type in one line doesn't prevent a quantity check in another. The importer calculates a total only if the whole invoice passes. Try two invalid lines:

```sh
printf '%s\n' '{"items":[{"name":"Pen","unitCents":"245"},{"name":"Book","quantity":-1}]}' | ./build/import --allow-stdin
```

```text
Wrong type at /items/0/unitCents
Json::Range at /items/1/quantity
Missing field at /items/1/unitCents
```

Indexes start at zero. Missing fields appear when their object closes. More than 16 issues produce a single limit error. Malformed JSON, duplicate keys and unknown fields also replace earlier diagnostics. The importer never prints a partial invoice.

Choose an output format after the `--` separator. `--format=preview` is the default. `--format=json` prints only the invoice with defaults, so another command can read it. `--format=cents` prints only the integer total. This pipeline prints `465`:

```sh
printf '%s\n' '{"items":[{"name":"Pen","unitCents":245,"quantity":2}],"discountCents":25}' |
    ./build/import --allow-stdin -- --format=json |
    ./build/import --allow-stdin -- --format=cents
```

The original `--allow-stdin -- cents` shorthand still works. Use either the shorthand or one `--format=value` option. Invalid or conflicting options print usage to stderr and exit with status 2.

Invalid input or a failed read produces a diagnostic on stderr, leaves stdout empty and exits with status 1. Without `--allow-stdin`, Kin exits with status 2 before reading input. Run `kin permissions bin/import.kin` to inspect its effects. The original `./build/invoice` demo needs no input or flag.

### Find where Invoice reads JSON

Use `--sites` to find the calls that read JSON without starting the HTTPS listener. This prints the file, one-based line and column, method and concrete type for each JSON read:

```sh
kin inputs --no-dev --sites bin/serve.kin | jq -r '
  .[] | select(.kind == "json" or .kind == "request-json") |
  "\(.file):\(.line):\(.column) \(.method)<\(.type)>"'
```

The two `request-json` calls in `bin/serve.kin` read `App\Billing\Invoice` and `PayerCount`. The `json` call in `src/Billing/helpers.kin` is the importer’s `Json::validateRows<App\Billing\Invoice>`. Kin checks autoloaded code even when a handler never runs it. Use `select(.kind == "request-json")` to see only request reads.

### Check price labels before printing

`check-labels` requires a nonblank name on each label. The invoice importer and HTTPS routes still accept blank names. Send 1 to 4,096 labels with `name`, `unitCents` and an optional list of `details`:

```sh
kin build bin/check-labels.kin
printf '%s\n' '{"items":[{"name":"","unitCents":false,"details":["Blue"," \t"]}]}' | ./build/check-labels --allow-stdin
```

The checker reports all three issues on the same row to stderr and exits with status 1:

```text
Json::NotBlankAscii at /items/0/name
Wrong type at /items/0/unitCents
Json::NotBlankAscii at /items/0/details/1
```

`#[TrimAscii]` removes leading and trailing ASCII whitespace from the name and each detail before `#[MaxCodePoints(255)]` and `#[NotBlankAscii]` run. A padded 255-character name passes, but a spaces-only detail fails. A nonbreaking space counts as content. Valid input exits silently with status 0. Regular invoice imports keep the padding and count it toward the name limit.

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

## Price a quote by SKU

[catalog-quote](bin/catalog-quote.kin) prices `Q-001` at current catalog prices. Quote lines store the SKU and quantity, so changing a product price changes the next quote. Keep issued invoices separate: their recorded prices should stay fixed.

```sh
kin build bin/catalog-quote.kin
kin build bin/quote-skus.kin
kin build bin/quote-prices.kin
kin build bin/quote-lines.kin
kin build bin/quote-review.kin
kin build bin/quote-coverage.kin
kin build bin/promotion-minimums.kin
kin build bin/catalog.kin
kin build bin/catalog-usage.kin
kin build bin/catalog-audit.kin
kin build bin/catalog-promotions.kin
kin build bin/promotion-membership.kin
kin build bin/sync-promotion.kin
python3 tests/catalog.py
```

The fixture applies the [catalog migration](database/migrations/catalog/0001_create_catalog.kin) to a fresh temporary WAL database. Two pens at 245 cents and a notebook at 1,299 cents total 1,789 cents. The fixture then changes the price and checks that `PEN` and `pen` still identify different products.

`Schema::stringId('sku', maxBytes: 32)` requires 1 to 32 UTF-8 bytes. `Schema::foreignStringId('sku', 'products', 'sku')` inherits that limit.

`join(QuoteLineRelation::Product)` follows the `#[BelongsTo]` relationship from `quote_lines.sku` to `products.sku`. Two lines for `PEN` share a price but keep their own quantities and positions. The command reads up to 1,000 lines in line ID order with one `--allow-sqlite-live-read=catalog=PATH` grant. Run `kin permissions bin/catalog-quote.kin` to see the relationship and both columns.

### List products across selected quotes

```sh
./build/quote-skus --allow-sqlite-live-read=catalog=PATH -- Q-001 Q-002
```

[quote-skus](bin/quote-skus.kin) filters by up to 256 quote numbers with `whereIn`. With no numbers it prints `No matching products.` The row contains only `sku`, so `distinct()` lists each SKU once even when quantities differ across lines or quotes. `PEN` and `pen` stay separate. If more than 100 distinct SKUs match, the command fails without printing a partial list. The pricing command still counts every line.

### Page through current prices for quoted products

```sh
./build/quote-prices --allow-sqlite-live-read=catalog=PATH -- Q-001 Q-002
```

[quote-prices](bin/quote-prices.kin) joins quote lines to products and prints two distinct products per page, with a blank line between pages. Pass up to 255 quote numbers. The next page uses the last visible `products.sku` as its cursor, leaving one SQL binding for that SKU.

The query selects only the SKU and current unit price. A product can have different quantities on different lines, so including quantity would make the SKU ambiguous as a cursor. Repeated lines for `PEN` occupy one slot even at a page boundary. Each live page reads the latest committed prices.

### Page through quote lines by unit price

Run `./build/quote-lines --allow-sqlite-live-read=catalog=PATH` to see every line on `Q-001`, highest unit price first. Each line ID identifies one SKU and therefore one required product price. The [report](bin/quote-lines.kin) uses a `Cursor<Int>` with `products.unit_cents` descending and `quote_lines.id` ascending.

In the fixture, one 250-cent `PEN` line ends the first page and another starts the second. The line ID breaks the tie, so both appear once. Repricing a product between live reads can move its lines across the cursor.

### Review large quantities or high unit prices

Run `./build/quote-review --allow-sqlite-live-read=catalog=PATH` to list up to 1,000 lines on `Q-001` with at least three units or a catalog price of at least 1,000 cents per unit. The [review query](bin/quote-review.kin) puts the quote number outside `whereAnyOf` so it applies to both branches. A line that meets both conditions appears once. The full quote total stays unchanged.

### Which quote lines qualify for a promotion?

[quote-coverage](bin/quote-coverage.kin) counts eligible and ineligible lines on `Q-001` in one read transaction. It does not change prices.

```sh
./build/quote-coverage --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog
```

`whereExists` requires one promotion entry to match the line’s SKU and have a positive minimum no greater than that line’s quantity. `whereNotExists` counts the remaining lines. The [SKU index](database/migrations/catalog/0004_create_promotions.kin) supports the equality check.

In the fixture, `BOOK` qualifies twice but counts once. Its one-unit minimum cannot qualify `PEN`. Lowering the `PEN` minimum from three to two qualifies the two-pen line alone, changing the report from `eligible=1, ineligible=3` to `eligible=2, ineligible=2`.

### Check missing and zero promotion minimums

Run `./build/promotion-minimums --allow-sqlite-live-read=catalog=PATH` to audit promotion `2`. The [report](bin/promotion-minimums.kin) shows stored minimums in ascending order, then products without a matching membership (`nulls: Nulls::Last`). In the fixture, `pen` has a stored minimum of zero, which fails the eligibility check. `PEN` belongs only to promotion `1`, so it prints `not enrolled`.

The required SKU breaks ties on each two-product page. To read one page at a time, start with the first command and replace `TOKEN` in the second with the value after `Next:`. The last page omits `Next:`.

```sh
./build/promotion-minimums --allow-sqlite-live-read=catalog=PATH -- --page
./build/promotion-minimums --allow-sqlite-live-read=catalog=PATH -- --page TOKEN
```

`CursorToken::encode` and `CursorToken::decodeNullableIntStringId` preserve both parts of the `StringIdCursor<?Int>`. A missing minimum still gives a position among unenrolled products, distinct from zero at the same SKU. Tokens are readable, unsigned positions. Each invocation applies the same promotion filter and requires its own catalog read grant.

## Manage one product in a promotion

[promotion-membership](bin/promotion-membership.kin) takes a write grant for a migrated catalog. On a disposable copy where promotion `2` and product `PEN` exist but are not yet linked, attach the product, raise its minimum from three to five units, then remove that pair:

```sh
./build/promotion-membership --allow-sqlite-write=catalog=PATH -- attach 2 PEN 3
./build/promotion-membership --allow-sqlite-write=catalog=PATH -- set-minimum 2 PEN 5
./build/promotion-membership --allow-sqlite-write=catalog=PATH -- detach 2 PEN
```

`attach` and `set-minimum` accept a positive promotion ID, a case-sensitive SKU (1 to 32 UTF-8 bytes) and a minimum quantity from 1 to 1000000. `attach` rejects duplicate pairs and missing products or promotions. `detach` reports zero changes if the pair is absent.

`set-minimum` uses `updateExistingPivot()` and reports **memberships matched**. Repeating the same minimum returns 1. A missing pair returns 0 without creating a membership. All three operations use `maxChanges: 1` and leave other memberships alone. The read-only reports below use the same [relationship](src/Catalog/PromotionRelation.kin) and [assignment](src/Catalog/Assignment.kin) without a write grant.

## Add products without removing existing memberships

Append `--add-only` to [sync-promotion](bin/sync-promotion.kin) when you have only the SKUs to add. **With no mode flag, the command replaces the entire list.**

```sh
./build/sync-promotion --allow-sqlite-write=catalog=PATH --allow-sqlite-transaction-read=catalog -- 2 '["PEN","PAD"]' --add-only
```

In the fixture, `syncWithoutDetaching()` adds `PAD` with a minimum of one, keeps `PEN` at three and leaves `BOOK` in the promotion even though it was omitted. A repeat reports zero attachments and zero detachments. The command accepts 1 to 100 distinct existing SKUs and checks only the requested pairs, so the promotion can already have more than 100 members.

## Set one minimum for several products

Both modes apply the same `Assignment` record to new and existing links. Choose based on what should happen to **omitted products**:

```sh
./build/sync-promotion --allow-sqlite-write=catalog=PATH --allow-sqlite-transaction-read=catalog -- 2 '["PEN","PAD"]' --upsert-minimum 5
./build/sync-promotion --allow-sqlite-write=catalog=PATH --allow-sqlite-transaction-read=catalog -- 2 '["PEN","pen"]' --replace-minimum 3
```

Starting with `PEN` and `BOOK`, `--upsert-minimum` uses `upsertPivotValues()` to set `PEN` and `PAD` to five units while leaving `BOOK` alone. The second command uses `syncWithPivotValues()` to **remove `BOOK` and `PAD`**, set `PEN` to three and add lowercase `pen` at three. Use replacement only with the complete desired list.

Supply 1 to 100 distinct SKUs and a minimum from 1 to 1000000. Replacement also limits current memberships to 100. `Matched` counts existing links even when the minimum stays the same. Repeating either command immediately reports `Attached: 0`, `Matched: 2`, `Detached: 0`.

## Set a different minimum for each SKU

Use the plural flags with 1 to 100 JSON records. Each SKU must be distinct and each minimum must be an integer from 1 to 1000000. `#[MaxBytes(32)]` checks each decoded SKU before the transaction. `SKU-` followed by seven 🖊 characters takes exactly 32 UTF-8 bytes, whether the JSON uses literal characters or escapes. Adding one ASCII character exceeds both the JSON and SQLite limits. SQLite also rejects empty keys.

```sh
./build/sync-promotion --allow-sqlite-write=catalog=PATH --allow-sqlite-transaction-read=catalog -- 2 '[{"sku":"PEN","minimum":7},{"sku":"PAD","minimum":2}]' --upsert-minimums
./build/sync-promotion --allow-sqlite-write=catalog=PATH --allow-sqlite-transaction-read=catalog -- 2 '[{"sku":"pen","minimum":8},{"sku":"PEN","minimum":3}]' --replace-minimums
```

`upsertPivots()` keeps omitted products such as `BOOK`. **`syncPivots()` replaces the whole list**, so the second command leaves only `pen` at eight units and `PEN` at three. Each SKU travels with its own `Assignment`. A repeat counts both as matches. If a later batch fails, the transaction rolls back earlier writes too.

Both commands use `Json::validateEach<ProductMinimum>()` before writing. For example, `[{"sku":"","minimum":2},{"sku":"PAD"}]` reports `ProductError::EmptySku at /0/sku` and `Missing field at /1/minimum` together. Only rows with valid fields run the empty-SKU check. If any row fails, the whole promotion stays unchanged.

`JsonIssue::fromJson()` maps `ProductError::EmptySku` to the `sku` field. With `rows: true`, the command keeps the array index and allows only the row itself, `/sku` and `/minimum`. Unknown and duplicate keys stay out of diagnostics.

## Toggle selected products with a membership check

Pass the selected SKUs and the subset you saw attached to the promotion. Use `--expected-attached '[]'` explicitly if none were attached.

`sync-promotion` decodes the target array with `Json::decode<List<String>>($input, minCount: 1, maxCount: 100)`. The expected array can be empty and has no target-count restriction. The command decodes each array once, then uses `any()` to reject empty SKUs or keys longer than 32 UTF-8 bytes. Malformed arrays and invalid target counts exit with status 2, even if an earlier key was too long. Invalid keys alone exit with status 1 before any write.

```sh
./build/sync-promotion --allow-sqlite-write=catalog=PATH --allow-sqlite-transaction-read=catalog -- 2 '["PEN","PAD"]' --toggle --expected-attached '["PEN"]'
```

This removes `PEN` and adds `PAD` only if `PEN` is attached and `PAD` is absent. Other products such as `BOOK` stay linked. An immediate replay fails without reversing the change.

**Removal discards the membership’s minimum quantity.** Toggling `PEN` back on gives it the default of one, even if its old minimum was three. Use `set-minimum` to edit a minimum without removing the link.

The guard checks membership only. It cannot detect a changed minimum or a link that changed and changed back. If the response is lost or the commit is uncertain, inspect the stored memberships before acting. Do not automatically refresh the expectation and retry.

## Replace a promotion’s complete product list

Use the default mode only when you know the full set of SKUs that should belong to one promotion. **Omitting a SKU removes its membership.** Never use a page or a filtered report as the input.

```sh
./build/sync-promotion --allow-sqlite-write=catalog=PATH --allow-sqlite-transaction-read=catalog -- 2 '["PEN","pen","PAD"]'
```

In the disposable fixture, promotion `2` starts with `PEN` and `BOOK`. This command keeps `PEN` at its three-unit minimum, removes `BOOK` and adds `pen` and `PAD` with the database default of one unit. It reports two attachments and one detachment after commit. Reordering the same list changes nothing. Use `attach` instead when a new product needs a custom minimum.

Both grants are required. The transaction accepts 1 to 100 distinct existing SKUs, reads at most 100 current memberships and allows up to 200 changes for a full replacement. An empty array cannot clear a promotion. A missing product rolls back the replacement.

## List products eligible for each promotion

[catalog-promotions](bin/catalog-promotions.kin) lists memberships without changing quote prices. A product can belong to several promotions, and an empty promotion stays visible.

```sh
./build/catalog-promotions --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog
./build/catalog-promotions --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --eligible 250 2
./build/catalog-promotions --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --matching 250 2
```

The [promotion migration](database/migrations/catalog/0004_create_promotions.kin) makes each `(promotion_id, sku)` pair unique and indexes the reverse lookup by SKU. `BelongsToMany` names the two foreign keys in `promotion_products`, promotion first. One `with()` loads the products in binary SKU order for all selected promotions in the same snapshot.

`--eligible 250 2` checks a purchase of two units at up to 250 cents each. `where` checks the product price. `wherePivot` checks the [minimum quantity](database/migrations/catalog/0005_add_minimum_quantity.kin) for that product in that promotion. The minimum defaults to one. In the fixture, `PEN` qualifies for `WELCOME` but needs three units for `STUDY`. The filtered list sorts by price, then minimum quantity, then SKU. A promotion with no qualifying products prints `none`.

`--matching 250 2` uses `withWhereHas()` to select only promotions with qualifying products and load just those products. Only `WELCOME` appears. Increase the quantity to three and `PEN` appears under both `STUDY` and `WELCOME`.

To see the minimum for each qualifying product, run:

```sh
./build/catalog-promotions --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --requirements 250 3
```

The same SKU appears as `PEN (min 3)` under `STUDY` and `PEN (min 1)` under `WELCOME`. `#[Pivot] public Assignment $assignment;` loads the minimum from each `promotion_products` row alongside the product. The flat `Assignment` record declares only `minimum_quantity`. The loader uses both foreign keys internally.

Use integer prices from 0 to 999999999 cents and quantities from 1 to 1000000. The filters exclude nonpositive minimums. Unpaged lists allow 100 promotions and 400 memberships. A shared product counts once per promotion. The fixture compares the lists with SQLite joins and checks that a 401st match fails before any output.

For larger catalogs, append `--page` to `--requirements`:

```sh
./build/catalog-promotions --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --requirements 250 3 --page
```

Each page shows up to two matching promotions in ID order. If the last line says `After: 7`, replace `--page` with `--after 7` and keep the price and quantity unchanged. To go back, use `--before ID` with the first promotion ID on the current page. Both directions keep products in the same order.

Scoped `page()` applies `withWhereHas()` before selecting promotions. Only the visible promotions count toward the page limit of 200 matching memberships. If they exceed it, the command fails without printing a partial list or cursor.

To see when buying more units would qualify another product at the same price cap, run:

```sh
./build/catalog-promotions --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --thresholds 250 2
```

```text
NEW: eligible=0, next quantity=none
STUDY: eligible=0, next quantity=3
WELCOME: eligible=4, next quantity=none
```

`withAggregate()` counts eligible products and uses `minPivot('minimum_quantity')` to find the smallest higher quantity up to 1000000. This is the total quantity to buy, not the extra units. The query ignores missing products and returns up to 100 promotions without loading membership lists.

To count promotions without loading the products, use the same price and quantity with `--coverage`:

```sh
./build/catalog-promotions --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --coverage 250 2
```

`whereHas` counts each promotion once if **the same membership** meets both conditions. `whereDoesntHave` counts the rest in the same snapshot. In the fixture, `WELCOME` qualifies. `STUDY` does not: `PEN` needs three units and `BOOK` costs 1,299 cents. `NEW` has no products. The result is one promotion with eligible products and two without.

A missing product cannot qualify a promotion for `--coverage` or `--matching`. Once a promotion qualifies, `--matching` fails the whole report if another membership passes the quantity check but points to a missing product. `--eligible` applies that check to every promotion. The 400-membership limit applies only when loading products.

## See which quotes use each product

[catalog-usage](bin/catalog-usage.kin) lists each SKU once, including products with no matching quote lines. Use it only when the caller can see all quotes in the catalog.

```sh
./build/catalog-usage --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog
./build/catalog-usage --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --multi-unit
```

Inside `readTransaction`, `with(lines: ProductRelation::Lines, maxRows: 400)` follows the `HasMany` relationship back from products to quote lines. Kin reads up to 100 products in SKU order, then loads their lines in one query in the same snapshot. Each list follows ascending line ID, even when quote numbers sort differently. For example, the fixture prints `PEN: Q-009 × 4, Q-001 × 2, Q-001 × 1`.

`--multi-unit` applies `where('quantity', '>=', 2)->orderByDesc('quantity')` to the related lines. Each product shows its largest quantities first, with ties in ascending line ID order. A product with only single-unit lines still appears as `none`.

The 400-line limit counts matching lines across all products. With 200 multi-unit lines each for `01` and `1`, a single-unit line for `BOOK` puts only the unfiltered report over the limit. Raising that line to two units makes both commands exit with status 1 and no partial output. Run `kin permissions bin/catalog-usage.kin` to inspect the filters, ordering and limits.

### Count quote lines and sum units without loading them

```sh
./build/catalog-usage --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --counts
./build/catalog-usage --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --units
./build/catalog-usage --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --flags
```

`withCount` returns two counts per SKU in one SQLite statement. `total` counts every quote line and `multiUnit` counts lines with at least two units. The fixture prints `PEN: total=5, multi-unit=4` because two lines on the same quote count separately. An unused product prints `PAD: total=0, multi-unit=0`.

`--units` uses `withAggregate` to pair the line count with the sum of `quantity`. The five PEN lines request 5, 4, 4, 2 and 1 units, so the report prints `PEN: lines=5, units=16`. For an unused product, `PAD: lines=0, units=none` preserves SQLite's null sum.

`--flags` uses `withExists` to check for single-unit and multi-unit lines independently. `PEN: single=yes, multi=yes` means different lines match each condition. An unused SKU stays in the report with both flags set to `no`.

Only products count toward the 100-row limit. The fixture compares all three reports with a SQLite `LEFT JOIN` and checks that 100 products with 1,000 quote lines succeed. A 101st product fails before any output.

### Rank products by quoted demand

```sh
./build/catalog-usage --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --demand
```

`--demand` applies `having('units', '>=', 2)` to the sum across quote lines. Two single-unit lines qualify even though neither appears in `--multi-unit`. Products with no lines have a null sum and drop out.

The report sorts by units descending, then line count descending, then SKU in ascending binary order. In the fixture, `PAD` has two one-unit lines, so it ranks ahead of `01` and `1`, each with one two-unit line. Only matching products count toward the limit. More than 100 matches fail the report rather than returning the first 100.

### Read one page of quote lines by product

Use `--page` to see the first two products with all their lines. Pass the last SKU to `--after` for the next page or the first SKU to `--before` for the preceding page. Both directions display SKUs in ascending order. The fixture starts with distinct SKUs `01` and `1`:

```sh
./build/catalog-usage --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --page
./build/catalog-usage --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --after 1
./build/catalog-usage --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog -- --before BOOK
```

An `After:` or `Before:` line gives the position to continue in that direction. Each invocation reads one fresh snapshot. `$tx->page` with a final `with()` loads lines only for the two visible products. They share a limit of 998 lines, leaving two rows for the products in the 1,000-row budget. Kin checks for one more product without charging its rows or bytes. A 999th visible line fails the page without printing a partial report.

## Audit proposed discounts by quote line

[catalog-audit](bin/catalog-audit.kin) checks every quote line against current prices. The [discount migration](database/migrations/catalog/0003_create_line_discounts.kin) stores proposed discounts by line ID. They do not change the gross prices in `catalog-quote`.

```sh
./build/catalog-audit --allow-sqlite-live-read=catalog=PATH --allow-sqlite-read-scope=catalog
```

The command writes one JSON object per line in SKU and line ID order. Two pens at 250 cents each can absorb a 500-cent discount. Discounts of 300 and 201 cents together exceed that line's value:

```json
{"sku":"PEN","quote":"Q-001","lineId":2,"grossCents":500,"discountCents":501,"overDiscounted":true}
```

Nested `with()` loads up to 100 products, 200 lines and 700 discounts in one snapshot. These limits apply across the report. Exceeding any limit fails before output. Lines without discounts count as zero, and products without lines produce no output. Run `kin permissions bin/catalog-audit.kin` to see the three queries and the `lines.discounts` path.

## Browse the catalog by SKU or price

[catalog](bin/catalog.kin) reads two products per page from the same WAL database. A blank line separates pages. Use `--backward` to start at the end and visit earlier pages, keeping each page in ascending order.

```sh
./build/catalog --allow-sqlite-live-read=catalog=PATH
./build/catalog --allow-sqlite-live-read=catalog=PATH -- --backward
./build/catalog --allow-sqlite-live-read=catalog=PATH -- --price
./build/catalog --allow-sqlite-live-read=catalog=PATH -- --price --backward
```

By default, `StringPage<Product>` supplies a `?String` position for the next page. SKUs compare byte for byte, so `01` and `1` stay distinct. `--price` uses the [price index](database/migrations/catalog/0002_index_product_prices.kin) and a `StringIdCursor<Int>` holding both cents and SKU. That keeps equal prices in SKU order across page boundaries. Both modes pass `next` to `after:` or `previous` to `before:` until the position is null. Each live read sees the latest committed data, so repricing during a walk can move a product between pages.

## Read a SQLite snapshot

[import-sqlite](bin/import-sqlite.kin) uses `Query::table('invoice_lines')->where('invoice_number', $number)` to read up to 1,000 lines for `INV-001`. Kin checks the filter and `InvoiceLine` fields against the billing migrations at compile time, without opening a database. The row names match SQLite exactly, so the importer maps `unit_cents` and `discount_cents` to the `LineItem` fields `unitCents` and `discountCents`. Run this from the project root:

```sh
kin build bin/import-sqlite.kin
kin build bin/customer-lines.kin
kin build bin/billing-notes.kin
kin build bin/discount-report.kin
python3 tests/sqlite.py
```

Run `kin migrate plan billing` to inspect the [invoice lines table and index](database/migrations/billing/0001_create_invoice_lines.kin) offline. The [fixture](tests/sqlite.py) creates a fresh, empty SQLite database in WAL mode in a private directory under `build/`. It runs `kin migrate status billing` with a live-read grant, then `kin migrate apply billing` with a separate `--allow-sqlite-migrate=billing=PATH` grant and checks that status changed from `pending` to `applied`.

The fixture inserts sample lines, makes a standalone backup and grants the importer read access only to that backup. `Sqlite::scalar` sums `discount_cents` for `INV-001`. The notebook and its 75-cent discount belong to another invoice. Two pens at 245 cents each, one 25-cent line discount and a 120-cent eraser give:

```text
Recorded line discounts: 25 cents
Imported total: 585 cents
```

The scalar reports the recorded discounts. `LineItem` still applies each discount once when calculating the total. Zero is a valid sum. No matching lines give `null`, and a sum outside the signed 64-bit range gives `SqliteFailure::Overflow`. Both errors stop the import before it prints either amount.

For your own snapshot with the same schema, run `./build/import-sqlite --allow-sqlite-read=billing=PATH`. Use a standalone SQLite backup in a trusted directory, never a live database. Kin reads it once at launch. Missing or invalid grants exit with status 2. No matching lines, a decoding error or more than 1,000 matching lines exit with status 1 without printing a partial total.

### Match lines to customers without a foreign key

Run `./build/customer-lines --allow-sqlite-read=billing=PATH` on the snapshot. Imported lines can arrive before their [invoice headers](database/migrations/billing/0002_create_invoice_headers.kin), so `invoice_lines.invoice_number` has an index but no foreign key. The [report](bin/customer-lines.kin) uses `lookup` to match that column to the `invoice_headers.number` primary key.

The fixture has two matching lines for `INV-001`, no header for `INV-002` and only a lowercase `inv-003` header for `INV-003`. Only exact matches appear:

```text
INV-001: Acorn: Eraser
INV-001: Acorn: Pen
```

Each matching line counts toward the 1,000-row limit. The importer and discount report still include lines without headers. Run `kin permissions bin/customer-lines.kin` to inspect the `lookup` and its columns.

### Page through invoices with optional billing notes

Run `./build/billing-notes --allow-sqlite-read=billing=PATH`. The [report](bin/billing-notes.kin) uses the same indexed lookup, then `distinct()` collapses repeated lines into one row per invoice. The required header number serves as the cursor for pages of two invoices.

The `leftJoin` uses `onValue('invoice_notes.kind', 'billing')` to match at most one [note per invoice and kind](database/migrations/billing/0003_create_invoice_notes.kin). The body is a `?String`, so a shipping-only invoice and an invoice without notes both stay visible. After the fixture adds the two missing headers, the report prints:

```text
INV-001: Acorn: Net 30
INV-002: Birch: No billing note

INV-003: Cedar: No billing note
```

### Compare discounts across invoices

Run `./build/discount-report --allow-sqlite-read=billing=PATH` on the same snapshot. The [report](bin/discount-report.kin) groups lines by invoice number, counts each line once regardless of quantity and sums its recorded discounts. `orderByDesc('cents')` puts the largest discounts first. Kin breaks ties by ascending invoice number, even though the fixture inserts `INV-003` before `INV-002`:

```text
INV-002: lines: 1, discount: 75 cents
INV-003: lines: 2, discount: 75 cents
INV-001: lines: 2, discount: 25 cents
```

To compare only invoices with at least two lines, run `./build/discount-report --allow-sqlite-read=billing=PATH -- --multi-line`. The report applies `having('lines', '>=', $minimum)` after grouping, so it keeps `INV-003` and `INV-001` with their full discounts and skips `INV-002`. Two units on one line still count as one line.

When no invoices match, the report prints `No invoices.` by default or `No multi-line invoices.` with `--multi-line`. The limit of 100 applies to matching invoices. A 101st match or an overflowing sum stops the report before it prints any rows.

## Renumber a draft in SQLite

Run [renumber-draft](bin/renumber-draft.kin) against a [disposable fixture](tests/renumber.py) from the project root:

```sh
kin build bin/renumber-draft.kin
kin build bin/draft-discounts.kin
python3 tests/renumber.py
```

`Sqlite::execute` takes `Query::table('drafts')->where('number', $old)->update(number: $new)`. Kin checks the filter and assignment against the [drafts migration](database/migrations/drafts/0001_create_drafts.kin). The update leaves the discount and revision unchanged.

The fixture applies the migration to a fresh SQLite database in write-ahead logging (WAL) mode in a private directory under `build/`. It adds a test-only `lines` table, grants `--allow-sqlite-write=drafts=PATH` only to the writer and removes the directory afterward.

Changing `DRAFT-001` to `DRAFT-003` also updates its lines through `ON UPDATE CASCADE`. With three lines, the four changes exceed `maxChanges: 3`, so Kin rolls back the entire update. The fixture removes one line and tries again. The command prints `Drafts renumbered: 1` because only the draft counts toward the reported total. Running it again finds no matching draft and reports zero. If Kin cannot confirm a commit, check the stored numbers before retrying.

### Page through draft discounts

Run `./build/draft-discounts --allow-sqlite-read=drafts=PATH` on a standalone backup of the drafts database. The [report](bin/draft-discounts.kin) reads two drafts per page, largest discount first. Within each discount it lists drafts by ascending ID. Every page reads the same snapshot.

The [third drafts migration](database/migrations/drafts/0003_index_draft_discounts.kin) adds `drafts_by_discount` with `[Schema::desc('discount_cents'), 'id']`. The query keeps both directions explicit. The report includes the draft number as text, so Kin uses its general cursor query rather than the fixed-width optimization.

The fixture puts three 50-cent drafts across two pages. The first page ends at ID zero. Passing `$page->next` back to `Sqlite::page` as `after:` picks up the third 50-cent draft, then moves to the 25-cent drafts even though their IDs start below zero. The report stops when the cursor is null.

Run `./build/draft-discounts --allow-sqlite-read=drafts=PATH -- --backward` to start at the end. The first call uses `before: null`. Each following call passes `$page->previous` as `before:` until it is null. A blank line separates pages. Within each page, discounts still descend and tied IDs ascend. With five drafts, you see rows 4–5, then 2–3, then 1.

Run `./build/draft-discounts --allow-sqlite-read=drafts=PATH -- --history` to see how often each draft changed and whether an adjustment ever set its discount to zero. `withAggregate` pairs `count()` with a filtered `exists()`. For example, `Draft 2: 50 cents, changes=2, cleared=yes` records a reset followed by a new discount. A zero discount with no adjustments shows `cleared=no`. This report uses numeric IDs so Kin can page through the discount index with fixed-width rows.

## Edit a draft discount over loopback HTTPS

The optional [draft server](bin/draft-server.kin) accepts one named POST route, `drafts.discount`. Run the [disposable test](tests/draft-server.py) on Linux with port 8444 free and [all four cache steps complete](#cache-blood-packages). It creates a temporary TLS identity and a private WAL database under `/dev/shm`, verifies the certificate, then stops the server and removes both.

```sh
kin build bin/draft-server.kin
python3 tests/draft-server.py
```

The test applies the [drafts migrations](database/migrations/drafts) to a fresh, empty WAL database, separate from the renumbering example. Only the migration command gets the migration grant. The fixture adds a test-only preview table and index to exercise cascading updates.

The test sends `POST /drafts/DRAFT-001/discount` with `Origin: https://127.0.0.1:8444`, `Content-Type: application/json` and `{"discountCents":25,"expectedRevision":3}`. The handler uses `Query::table` for all three statements. It updates only the requested draft at the expected revision, reads the pending row on the same connection and inserts its ID, revision and discount into `discount_adjustments`. Only after both writes commit does the route return 204. The draft and adjustment now agree on revision 4 and 25 cents off.

The insert omits `source`, so SQLite supplies the database’s own default. The [second migration](database/migrations/drafts/0002_add_adjustment_source.kin) sets it to `unspecified`. A conflicting edit leaves the existing adjustment’s explicit `import` source intact.

The two writes share `maxChanges: 2`. A cascading preview update would make three changes, so the transaction rolls back. A conflicting adjustment also rolls back the draft update and returns 409. A stale or missing draft returns 409 before the insert. A busy writer returns 503. Check the stored revision and adjustment before retrying a lost response.

The pending read does not spend a change. If SQLite returns text instead of integer cents, the typed read fails, the route returns 500 and the update rolls back. This read requires `Effect::HttpSqliteTransactionRead` and its own grant. Neither a CLI transaction grant nor an independent HTTP read grant works here.

The fixture supplies these four database grants alongside the HTTPS listener and identity grants. All three route grants must match the same origin, method and route name:

```text
--allow-sqlite-write=drafts=PATH
--allow-http-sqlite-write=drafts@https://127.0.0.1:8444#POST:drafts.discount
--allow-http-sqlite-write-scope=drafts@https://127.0.0.1:8444#POST:drafts.discount
--allow-http-sqlite-transaction-read=drafts@https://127.0.0.1:8444#POST:drafts.discount
```

**Origin checks do not authenticate callers.** Use synthetic data on private loopback only. Other local processes can submit edits.

## Record a payment and receipt together

[record-payment](bin/record-payment.kin) marks `INV-001` paid and inserts receipt `PAY-001` in one `Sqlite::transaction`. `InvoiceRelation::Receipts->create()` uses the `HasMany` relationship to fill `receipts.invoice_id` from the invoice ID. The [receipt row](src/Billing/Receipt.kin) supplies only the reference. The transaction shares one `maxChanges: 2` budget across both writes. The two reads see pending changes on the same connection and consume none of that budget.

The [sixth migration](database/migrations/payments/0006_add_payment_time.kin) adds a nullable `paid_at` instant. Pass the processor's payment time with `Z` or a known offset. Omit `--paid-at` if the time is unknown. The command stores `NULL` in that case and never reads the system clock.

```sh
./build/record-payment --allow-sqlite-write=payments=PATH --allow-sqlite-transaction-read=payments \
  -- --paid-at 2024-03-01T00:15:00.123456+01:00
```

`$tx->one<PaymentInvoice>` reads the invoice ID, updated `paid` flag and `paid_at` before commit. The [row](src/Billing/PaymentInvoice.kin) rejects flags other than 0 and 1. The command checks the timestamp against the supplied instant, then verifies that exactly one receipt matches the invoice and reference. The example above stores `2024-02-29T23:15:00.123456Z` as UTC Unix microseconds. A failed receipt insert rolls back both the flag and timestamp. Run the [disposable WAL fixture](tests/payment.py) from the project root:

```sh
kin build bin/record-payment.kin
kin build bin/record-payout.kin
kin build bin/payout-report.kin
kin build bin/create-pickup.kin
kin build bin/outstanding.kin
kin build bin/invoice-pages.kin
kin build bin/payment-report.kin
kin build bin/deliveries.kin
python3 tests/payment.py
```

Both the CLI and HTTP fixtures apply the [payments migrations](database/migrations/payments) to a fresh, empty WAL database. Run `kin migrate plan payments` to inspect them. Invoice numbers and receipt references are unique. `paid` accepts only integers 0 and 1. Each receipt must reference an existing invoice ID, and deleting an invoice with receipts fails so its payment history survives. The [fixture](tests/payment_fixture.py) enables foreign keys on every Python connection. Only the migration command gets `--allow-sqlite-migrate=payments=PATH`.

The [second migration](database/migrations/payments/0002_add_receipt_source.kin) adds `receipts.source` without changing the first migration. Existing receipts and new receipts from `record-payment` read as `unspecified` because the command omits the column. The fixture supplies `import` for an imported receipt and checks that changing its reference preserves its source. An explicit `NULL` fails instead of selecting the default.

The fixture grants `--allow-sqlite-write=payments=PATH` and `--allow-sqlite-transaction-read=payments`. The second grant names the writer and takes no path. Neither grant works alone, and a snapshot grant cannot replace the transaction read grant.

The fixture first assigns `PAY-001` to another invoice. The insert fails, and the closure deliberately handles that error by returning `Ok(0)`. Kin still reports the constraint failure to the caller and rolls back the paid flag. Next, an existing receipt for `INV-001` makes the new receipt exceed `maxRows: 1`. Kin returns `TransactionFailure::Read` and rolls back both writes.

With the conflicts removed, both writes commit and the command prints `Receipts recorded: 1`. A repeat attempt finds no outstanding invoice and aborts before inserting another receipt. The fixture checks both tables and removes the temporary database. No payment service is involved.

## Record a processor payout in exact cents

On a migrated demo database with a paid `INV-001`, pass the processor’s gross amount and fee as quoted decimal strings in major currency units:

```sh
./build/record-payout --allow-sqlite-write=payments=PATH --allow-sqlite-transaction-read=payments \
  -- INV-001 '{"gross":"19.9","fee":"0.310"}'
```

The [payout command](bin/record-payout.kin) reads both amounts back in the same transaction, verifies them and prints `Gross: 19.90, fee: 0.31, net: 19.59` after commit. It records one payout per paid invoice. The gross must be positive and the fee must be between zero and the gross.

The [eighth migration](database/migrations/payments/0008_create_payouts.kin) uses `Schema::decimal` with precision 12 and scale 2. SQLite stores 1,990 and 31 integer cents. Kin adds or removes trailing zeros exactly, rejects fractional cents such as `19.905`, and refuses values above `9999999999.99`. The invoice calculator still works in integer cents.

## Compare payouts by processor fee

```sh
./build/payout-report --allow-sqlite-live-read=payments=PATH --allow-sqlite-read-scope=payments -- 20.25
```

The [report](bin/payout-report.kin) reads overall gross, fees, net and the smallest and largest gross payouts in one read transaction. It then lists up to 100 fee groups from the same snapshot. Omit the minimum to see all groups. The minimum filters only the groups, so the overall figures stay the same.

For example, two payouts of `19.90` and `0.35` with the same `0.31` fee qualify together at `20.25`. At `20.26` the group disappears. Both the scalar and grouped queries use `sum<Decimal>`, `min<Decimal>` and `max<Decimal>`. A total can exceed the precision of one payout. The `having` threshold must fit signed 64-bit cents exactly: `20.250` works and `20.251` fails without rounding.

## Check billing and shipping destinations together

[create-pickup](bin/create-pickup.kin) creates a billing address, an unpaid `INV-PICKUP` invoice and a delivery in one transaction. `$tx->insertGetId()` returns the address and invoice IDs from two typed inserts. A `HasMany` relationship uses the invoice ID as the parent and the address ID for billing. The command prints all three IDs only after commit. It needs only `--allow-sqlite-write=payments=PATH` on a migrated demo database. The [payment fixture](tests/payment.py) checks the links and repeats the command to verify that a duplicate invoice rolls back the new address.

[deliveries](bin/deliveries.kin) lists up to 100 deliveries by ID. The [fourth payments migration](database/migrations/payments/0004_create_deliveries.kin) links each delivery to an invoice and uses two foreign keys into `addresses`. The demo stores only labels, not postal details.

```sh
./build/deliveries --allow-sqlite-live-read=payments=PATH --allow-sqlite-read-scope=payments
```

```text
Delivery 3 (invoice 42): bill to Office, ship to Depot
Delivery 4 (invoice 17): bill to Office, pickup
Delivery 5 (invoice 17): bill to Depot, ship to Office
Delivery 6 (invoice 42): bill to Office, ship to Office
```

Two chained `with()` calls load billing and shipping independently in one snapshot. A null `shipping_id` means pickup, even when every delivery has a billing address. Run `kin permissions bin/deliveries.kin` to see the two paths. The [payment fixture](tests/payment.py) checks pickup, swapped and shared addresses, and rejection of a 101st delivery before any output.

To check signature requirements and outcomes for up to 100 deliveries, run:

```sh
./build/deliveries --allow-sqlite-live-read=payments=PATH --allow-sqlite-read-scope=payments -- --signatures
```

The [fifth payments migration](database/migrations/payments/0005_add_delivery_signatures.kin) adds `signature_required` (`Bool`, default `false`) and `signature_received` (`?Bool`). Existing deliveries read as `optional, unrecorded`. `create-pickup` explicitly requires a signature but leaves the outcome unrecorded. A recorded `false` means `not received`; `true` means `received`.

SQLite shows `BLOB` affinity to prevent automatic conversions. The constraints accept only integer 0 and 1, plus `NULL` for the outcome. Text `'1'`, real `1.0` and binary data fail the check.

To see the latest delivery for each of up to 100 invoices, run:

```sh
./build/deliveries --allow-sqlite-live-read=payments=PATH --allow-sqlite-read-scope=payments -- --latest
```

`withScalar` selects the delivery ID and shipping address ID in one statement. Both queries match the invoice and take the row with the highest delivery ID. A missing delivery ID means `no delivery`. A delivery with a null shipping address means `pickup`, even if an earlier delivery shipped to an address. The fixture checks that delivery 103 stays a pickup after delivery 6 shipped to Office.

To count deliveries billed to Office but not shipped there, run:

```sh
./build/deliveries --allow-sqlite-live-read=payments=PATH --allow-sqlite-read-scope=payments -- --billed-not-shipped Office
```

The example prints `Deliveries: 2`: delivery 3 ships to Depot and delivery 4 is a pickup. `whereHas` requires a matching billing label. `whereDoesntHave` excludes any matching shipping label, even on a different address ID. Both comparisons are case-sensitive. SQLite counts the matches in one statement without loading address records, so the list's 100-delivery limit does not apply.

To export just the shipments going to Depot, run:

```sh
./build/deliveries --allow-sqlite-live-read=payments=PATH --allow-sqlite-read-scope=payments -- --ship-to Depot
```

```json
{"deliveryId":3,"invoiceId":42,"addressId":2,"label":"Depot"}
```

`withWhereHas` filters deliveries by shipping label before applying the 100-match limit, then loads those addresses in the same snapshot. Pickups and missing addresses do not match. Each JSON line includes the address ID because labels can repeat. No matches produce no output. A 101st match fails the export before it prints anything.

## Page through payments and due dates

[invoice-pages](bin/invoice-pages.kin) prints two invoices at a time. Start with `paid` for the newest payments or `due` for the earliest unpaid deadlines. Add `before` to start at the other end. When the page prints `after:` or `before:`, pass that direction and the token to continue. The last page has no token.

```sh
./build/invoice-pages --allow-sqlite-live-read=payments=PATH -- paid
./build/invoice-pages --allow-sqlite-live-read=payments=PATH -- paid after TOKEN
./build/invoice-pages --allow-sqlite-live-read=payments=PATH -- due before
./build/invoice-pages --allow-sqlite-live-read=payments=PATH -- due before TOKEN
```

`paid` sorts by `paid_at` descending, unknown times last, then by descending invoice ID. `CursorToken::decodeNullableInstant` restores a `Cursor<?Instant>` with microsecond precision. An unknown time and the Unix epoch are distinct positions.

The [seventh migration](database/migrations/payments/0007_create_invoice_due_dates.kin) stores at most one deadline per invoice, leaving existing invoices unscheduled. `due` joins scheduled invoices, excludes paid ones and orders by date then deadline ID. `CursorToken::decodeDate` restores a `Cursor<Date>` even when several invoices fall due on the same day.

Both views keep the same row order inside a backward page. Tokens are readable, unsigned positions and cannot be exchanged between views. Each live read reapplies the filter, so a payment or deadline change between calls can move an invoice across the cursor.

## List outstanding invoices without a writer grant

[outstanding](bin/outstanding.kin) prints unpaid invoice numbers in ascending database ID order. `Sqlite::livePage` reads 25 at a time using `Query::table('invoices')->where('paid', 0)->orderBy('id')`. The row includes both `number` and the `id` declared by `Schema::id` in the payments migration. The first read starts with a null cursor. Each subsequent read passes `$page->next` as `after:` until it is null, even if the final page is full. Zero is a valid cursor.

The [payment fixture](#record-a-payment-and-receipt-together) runs it with `--allow-sqlite-live-read=payments=PATH` against the same local WAL database. While another connection holds an uncommitted payment, the list still shows `INV-001`. After `record-payment` commits, the list is empty.

Before sending reminders, check for unpaid invoices that already have receipts from specific sources:

```sh
./build/outstanding --allow-sqlite-live-read=payments=PATH -- import bank
```

`whereIn('source', $sources)` matches either source. `whereExists` checks only receipts linked to the current invoice, so two matching receipts still produce one invoice number. Without source arguments the command lists all unpaid invoices, including those without receipts. The filter accepts up to 254 sources, leaving two SQLite bindings for the paid flag and page cursor. `kin permissions bin/outstanding.kin` lists `receipts` under `subqueryTables` for the filtered read. Both paths use the same live-read grant.

Each page sees the commits available when it starts. A newly outstanding invoice at or below the last ID can be missed. The command prints each page as it goes, so check the exit status before treating the list as complete. Kin permits only `SELECT` with this grant, but SQLite may need writable files for locking and shared memory. Use a [snapshot](#read-a-sqlite-snapshot) for read-only files.

## Serve payment status over loopback HTTP

The optional [payment server](bin/payment-server.kin) uses a request-local `SqliteReader` without sessions or writer access. Use synthetic data only. Any local process can read the demo invoice over plain HTTP. With the `http` and `bsqlite` packages cached as described above, run the [disposable WAL test](tests/payment-server.py) on a free port 8080:

```sh
kin build bin/payment-server.kin
python3 tests/payment-server.py
```

Both this listener and the [signed HTTPS listener](bin/signed-samples.kin) set `reuseReaders: true`. Kin opens one SQLite reader for each of the two handlers before binding the port. If either open fails, the server exits without serving requests, including `/health`. Shutdown closes both readers after active work finishes.

The test starts the listener with these four grants, then stops it and removes the database. To run it yourself with a private local WAL database matching the fixture, replace `PATH`:

```sh
./build/payment-server --allow-http-listen=127.0.0.1:8080 \
    --allow-sqlite-live-read=payments=PATH \
    --allow-http-sqlite-read=payments@http://127.0.0.1:8080 \
    --allow-http-sqlite-read-scope=payments@http://127.0.0.1:8080
```

Kin checks each `Query::table` read against the payments migrations when compiling the listener. Each independent read gets a fresh snapshot on the reused SQLite connection. `GET /invoices/INV-001/status` uses `$db->liveOne<PaymentInvoice>` and returns only the boolean paid flag, never the database ID. It returns `{"paid":false}` until the payment commits. The next request sees `{"paid":true}` even on the same connection. `GET /health` returns 204 without querying SQLite.

`GET /invoices/INV-001/report` reads the paid flag and up to 100 ordered receipt references in one `$db->readTransaction` snapshot. The fixture returns `{"status":"unpaid","receipts":[]}` before commit and `{"status":"paid","receipts":["PAY-001","PAY-003"]}` afterward. Both invoice routes expose only `INV-001` and return 404 if it is missing.

Both HTTP database grants must match the database name, scheme, address and port exactly. The CLI read scope below cannot replace the HTTP scope grant.

### Follow public sample links

`GET /samples` on the same loopback server lists two published invoice sample titles at a time in ascending sample ID order. The [third payments migration](database/migrations/payments/0003_create_invoice_samples.kin) creates a separate, initially empty table. Samples default to unpublished. The HTTP fixture seeds synthetic examples and checks this first response:

```json
{"titles":["Books","Pens"],"links":["/samples?after=MTppOjA"]}
```

Follow an `after` link for the next page or a `before` link for the previous one. An empty page has no links. Repeated, mixed, bare, empty, malformed, oversized or wrong-type cursor fields return HTTP 400.

Both sample servers validate the query with [SampleQuery](src/Billing/SampleQuery.kin). `#[AtMostOne('before', 'after', group: 'pagination')]` allows neither cursor on the first page and rejects both together before decoding a token, verifying a signature or reading SQLite. Each server still checks the selected token separately.

**Cursor tokens are unsigned and readable.** `MTppOjA` represents public sample ID zero. Anyone can change the position. Both queries require `published = 1` on every request, even for a previously issued link. Neither query reads invoices or receipts. Keep sample IDs and published titles suitable for public display.

### Verify signed sample links over HTTPS

The separate [signed sample server](bin/signed-samples.kin) serves `GET /samples` on loopback port 8445. It returns the same titles and relative links as the HTTP example, but accepts only signed cursors. Run the [disposable HTTPS test](tests/signed-samples.py) on Linux with OpenSSL, [all four cache steps complete](#cache-blood-packages) and port 8445 free:

```sh
kin build bin/signed-samples.kin
python3 tests/signed-samples.py
```

The test generates a temporary TLS identity and WAL database in `/dev/shm`. It passes a separate random signing key through the listener's `SAMPLE_CURSOR_KEY` environment variable. `kin permissions bin/signed-samples.kin` shows the separate signing and verification grants for `GET samples.index`.

Each signature binds the route, direction, `samples.id.asc.v1` purpose and `published=1` scope. Changing an `after` link to `before`, editing the position or supplying an unsigned token returns HTTP 400 before the database read. **The signature leaves the ID readable and grants no access.** Both directions still filter for published samples. Links have no expiry: restarting with the same key preserves them, while rotating the key invalidates them.

## Read payment status and receipts together

[payment-report](bin/payment-report.kin) reads `INV-001` and up to 100 ordered receipt references in one `leftJoin` statement. The final `select` maps `invoices.paid` and `receipts.reference` to `PaymentLine`. An invoice without receipts yields one row with a null reference, so the report prints `Receipts: none`. A missing invoice yields no rows and the command reports `Invoice not found.`

Pass one source after `--` to list only receipts from that source:

```sh
./build/payment-report --allow-sqlite-live-read=payments=PATH --allow-sqlite-read-scope=payments -- import
```

`onValue('receipts.source', $source)` adds the source check to the foreign-key join. If the invoice has only bank receipts, the import report still shows its payment status and `Receipts: none`. A `where` on the receipt source would hide the invoice. Omit the source to list all receipts.

Run `kin permissions bin/payment-report.kin` and `kin permissions bin/record-payment.kin` to compare the left and inner joins. Each lists both tables and the keys declared by the [payments migration](database/migrations/payments/0001_create_payments.kin). Neither join needs a separate grant.

The [payment fixture](#record-a-payment-and-receipt-together) supplies `--allow-sqlite-live-read=payments=PATH` to open the WAL database and `--allow-sqlite-read-scope=payments` to hold the snapshot. No writer grant is needed. While a payment is pending, the report shows `unpaid` and `Receipts: none`. After commit it prints:

```text
INV-001: paid
Receipts: PAY-001
```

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

The [payment schedule](bin/invoice.kin) decodes `issued_on` as a `Date`, `cutoff` as a `TimeOfDay` and `sent_at` as an `Instant`. `plusMonthsClamped(1)` makes the January 31 invoice due February 29. Encoding the schedule drops the cutoff’s `.000` fraction and converts only the send time to UTC:

```json
{"issued_on":"2024-01-31","cutoff":"17:00:00","sent_at":"2024-02-28T23:45:00.125Z"}
```

The payment link lasts 30 minutes. The input `2024-02-29T00:45:00.125+01:00` falls on February 28 in UTC. Adding a `Duration` of 1,800 seconds gives 00:15:00.125 UTC on February 29. Expiring the link leaves the invoice deadline unchanged.

The offline preview and `check-payment-link` share the named route `invoices.show` (`/invoices/{id}`). `Router::url()` fills the `id` segment and uses the fixed `https://pay.example` origin. Only the preview adds a query. `Query::fromFields()` takes the calculated cents and original send time, encoding the `+` in `+01:00` as `%2B`. The preview reads the fields back with `$request->query()` and shows 400 if they differ from the originals. These fields are editable previews. A payment service should look up the amount and expiry from its own records.

The [offline HTTP preview](src/Billing/helpers.kin) builds a `HEAD` request for that URL and a simulated `200` response with no body. It reads `Cache-Control: no-store` using a lowercase header lookup. Kin validates both records locally. The status does not establish that the link is live or that anyone paid.

The [CLI](bin/invoice.kin) injects [PaymentPreview](src/Billing/PaymentPreview.kin) into `previewPaymentLink`. Its `#[Provide(CachePolicy::class, NoStore::class, when: PaymentPreview::class)]` supplies [NoStore](src/Billing/NoStore.kin) only to that constructor. Another consumer would need its own binding or a default. The [payment server](bin/payment-server.kin) and [signed sample server](bin/signed-samples.kin) each use a default binding instead, so Kin injects [CachePolicy](src/Billing/CachePolicy.kin) directly into `handle` per request. Database and cursor permissions still require explicit grants.

The catalog uses `keyBy()` because each SKU must identify one product. A second `PEN` at index 3 conflicts with the original at index 1. Kin reports both zero-based indexes and rejects the catalog instead of overwriting the price.

`sortBy()` creates a price list without changing the source catalog. The pen and eraser both cost 245 cents, so they appear in their original order, pen first.

The JSON import example decodes an `Invoice` and its `LineItem` records, then prints the full JSON and the calculated total. A 245-cent pen with a 25-cent invoice discount totals 220 cents. Omit `quantity` to use 1. Quoting `unitCents` as `"245"` instead of `245` rejects the invoice and identifies `/items/0/unitCents`.

[`SplitRequest`](src/Billing/SplitRequest.kin) uses `#[Validate]` to require at least one payer. Both `create()` and `with()` return a `Result`. The example rejects a zero-payer update, then uses the original request to split the same amount two ways. Creating a request with −1 payers fails the same check.

The [payment label reader](src/Billing/reconciliation.kin) decodes unpadded Base64URL before checking UTF-8. `SU5WLTAwNyDCtyBDYWbDqQ` reads as `INV-007 · Café`. `_w` decodes to the byte `ff`, which cannot stand alone in UTF-8. `_x` fails earlier because its unused bits are nonzero.

`groupBy()` lists incoming payments by exact memo in first-seen order. The four `INV-007` entries keep their original order, including the pending payment. Reconciliation credits a transfer only when its memo contains exactly one invoice reference. Memos with multiple references stay unallocated.

Run `kin bindings bin/invoice.kin` to see the `review` group that Kin supplies to `paymentsFor` through `#[Tag('review')] List<PaymentReviewRule> $rules`. [PendingPayment](src/Billing/PendingPayment.kin) flags the pending `INV-007` entry and [AmbiguousReference](src/Billing/AmbiguousReference.kin) flags the 1,200-cent batch naming two invoices. The rules run in declaration order and only report issues. Replacing the provider's list with `[]` silences both notices and leaves `INV-007` settled at 3,862 cents. Removing the provider entirely is a compile error.

The [weekly settlement report](src/Billing/Settlement.kin) reads a newest-first processor export for the four credited payments. `#[JsonName]` maps `settled_on` and `amount_cents` to Kin fields. Only `Settlement` opts into `#[AllowExtraFields]` to skip processor metadata such as `method`; invoice imports stay strict.

The processor owns the optional `receipt` object or array. `JsonSubtree` preserves up to 1 MiB per receipt, including whitespace, key order, escapes and number spelling. The report prints the sample receipt verbatim after the weekly totals. It uses only the integer `amount_cents` (0 to 999,999,999) for arithmetic, never the receipt's `9.650e0`.

The report checks `any()` before `every()` so an empty export shows `Receipts: none`. One of the four sample payments has a receipt, so coverage is `partial`. Coverage is `complete` when every payment in a nonempty export has a receipt.

The JSON decoder validates `settled_on` as a `Date` before the report runs. The report sorts by ISO date and groups by Monday with `startOfWeek()`. February 29, March 1 and Sunday March 3 contribute 2,897 cents to the week of February 26. Monday March 4 starts a new week with 965 cents. Together they account for all 3,862 cents.

`Regex->split()` reads stored statuses separated by commas or semicolons. In `unpaid,;SETTLED;settled`, the second field is missing and the third fails the case-sensitive status check.
