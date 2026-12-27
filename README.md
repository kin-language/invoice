# Invoice in Kin

Start with [bin/invoice.kin](bin/invoice.kin). It builds a two-item invoice, splits 3,862 cents among payers and compares two rounding policies on the same discount quote.

The [billing code](src/Billing) lives in the `App\Billing` namespace. Kin reads the local PSR-4 mapping in `composer.json` directly.

Payment reconciliation uses RE2 to match references such as `INV-007`. On Debian, install `g++`, `binutils` and `libre2-dev` for the native build.

With `kin` and `blood` on your path, run `./test.sh` to build the native app and compare its output with [expected.txt](expected.txt).
