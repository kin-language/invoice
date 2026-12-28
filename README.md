# Invoice in Kin

Start with [bin/invoice.kin](bin/invoice.kin). It builds a two-item invoice, splits 3,862 cents among payers and compares two rounding policies on the same discount quote.

The [billing code](src/Billing) lives in the `App\Billing` namespace. Kin reads the local PSR-4 mapping in `composer.json` directly.

The catalog uses `keyBy()` because each SKU must identify one product. A second `PEN` at index 3 conflicts with the original at index 1. Kin reports both zero-based indexes and rejects the catalog instead of overwriting the price.

`sortBy()` creates a price list without changing the source catalog. The pen and eraser both cost 245 cents, so they appear in their original order, pen first.

The JSON import example decodes an `Invoice` and its `LineItem` records, then prints the full JSON and the calculated total. A 245-cent pen with a 25-cent invoice discount totals 220 cents. Omit `quantity` to use 1. Quoting `unitCents` as `"245"` instead of `245` rejects the invoice and identifies `/items/0/unitCents`.

[`SplitRequest`](src/Billing/SplitRequest.kin) uses `#[Validate]` to require at least one payer. Both `create()` and `with()` return a `Result`. The example rejects a zero-payer update, then uses the original request to split the same amount two ways. Creating a request with −1 payers fails the same check.

`groupBy()` lists incoming payments by exact memo in first-seen order. The four `INV-007` entries keep their original order, including the pending payment. Reconciliation credits a transfer only when its memo contains exactly one invoice reference. Memos with multiple references stay unallocated.

`Regex->split()` reads stored statuses separated by commas or semicolons. In `unpaid,;SETTLED;settled`, the second field is missing and the third fails the case-sensitive status check.

On Debian, install `g++`, `binutils` and `libre2-dev` for the native RE2 build.

With `kin` and `blood` on your path, run `./test.sh` to build the native app and compare its output with [expected.txt](expected.txt).
