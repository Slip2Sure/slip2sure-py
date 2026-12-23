# Slip2Sure Python
SDK for integrating with the [Slip2Sure](https://slip2sure.com) slip verification service. (Python)

For the full API documentation, see:
- [API documentation index](https://app.slip2sure.com/user/api/docs)
- [Authentication](https://app.slip2sure.com/user/api/docs/authenticate) — Application API Key vs User API Token
- [TrueMoney slip](https://app.slip2sure.com/user/api/docs/truemoney/by-image)
- Bank slip — [by payload](https://app.slip2sure.com/user/api/docs/bankslip/by-payload), [by image](https://app.slip2sure.com/user/api/docs/bankslip/by-image), [by base64](https://app.slip2sure.com/user/api/docs/bankslip/by-base64)
- [Transactions](https://app.slip2sure.com/user/api/docs/transaction/get-all-transaction)
- [Credit balance](https://app.slip2sure.com/user/api/docs/user/credit-remaining)
- [Application management](https://app.slip2sure.com/user/api/docs/application/get-all-application)
- [Error codes](https://app.slip2sure.com/user/api/docs/errorcode)

## Install
```sh
pip install slip2sure
```

Requires Python 3.10 or newer; tested on 3.10 through 3.14. Ships type
annotations (PEP 561), so type checkers pick them up with no stubs needed.

## Example
### Truemoney
```py
import asyncio
from slip2sure import Slip2SureAPI

async def main():
    async with Slip2SureAPI("YOUR_API_KEY") as client:
        # You can use Flask or FastAPI to receive the body
        with open("FILE_PATH", "rb") as f:
            result = await client.scanTruemoneySlip(f.read())

        print(result.info.amount, result.info.paid_at)

asyncio.run(main())
```

### Bank Slip
```py
import asyncio
from slip2sure import Slip2SureAPI

async def main():
    async with Slip2SureAPI("YOUR_API_KEY") as client:
        result = await client.scanBankSlipByPayload("YOUR_QR_CODE")
        print(result.info.amount, result.info.sender.displayName)

asyncio.run(main())
```

The client holds one `aiohttp` session across calls, so keep a single instance
alive rather than building one per request. Use it as an async context manager,
or call `await client.close()` when you are done.

## Endpoints

Every method is available in camelCase, matching earlier releases, and in
snake_case for PEP 8 style. `scanTruemoneySlip` and `scan_truemoney_slip` are
the same function.

### Slip verification — needs the Application API Key

| Method | API |
| --- | --- |
| `scanTruemoneySlip(file)` | `POST /truemoney/v3/verifyByFile` |
| `scanTruemoneySlipV1(file)` | `POST /truemoney/v1/verify` (deprecated) |
| `scanBankSlipByPayload(payload)` | `POST /bank/v0/verifyByPayload` |
| `scanBankSlipByFile(file)` | `POST /bank/v0/verifyByFile` |
| `scanBankSlipByBase64(encoded)` | `POST /bank/v0/verifyByBase64` |
| `scanBankSlipByImage(file)` | same, base64 encoding the image for you |
| `scanSlipByPayload(payload)` | `POST /slip/v1/verifyByPayload` (auto-detect bank or TrueMoney) |
| `scanSlipByFile(file)` | `POST /slip/v1/verifyByFile` (auto-detect) |
| `scanSlipByBase64(encoded)` | `POST /slip/v1/verifyByBase64` (auto-detect) |
| `scanSlipByImage(file)` | same, base64 encoding the image for you |
| `getAllTransactions(...)` | `GET /transaction/getAllTransactions` |
| `generateQr(type, data, ...)` | `POST /qr/v1/generate` |
| `generateQrPng(type, data, ...)` | same, returning the PNG file |
| `disableQrLink(id)` | `DELETE /qr/v1/:id` |

### Account and management — needs the User API Token

| Method | API |
| --- | --- |
| `getUserCredit()` | `GET /user/credit` |
| `getApplications()` | `GET /management/application` |
| `getApplication(app_id)` | `GET /management/application/:id` |
| `createApplication(name, description, whitelist_ips)` | `POST /management/application` |
| `updateApplication(app_id, name, description, whitelist_ips)` | `PUT /management/application/:id` |
| `deleteApplication(app_id)` | `DELETE /management/application/:id` |
| `getApplicationApiKey(app_id)` | `GET /management/application/:id/api_key` |
| `rotateApplicationApiKey(app_id)` | `POST /management/application/:id/api_key/rotate` |

The two credentials are different things: the Application API Key verifies
slips, and the User API Token manages applications and reads your credit.
Configure both if you use both.

```py
client = Slip2SureAPI("YOUR_API_KEY", user_api_token="YOUR_USER_API_TOKEN")
```

### Auto-detect slip

When you do not know whether a customer sent a bank slip or a TrueMoney Wallet
slip, let the server decide. It reads the slip's QR code and returns a
`Slip2SureSlip` whose `kind` says what it found: `"bank"` or `"truemoney"`.
`info` then has the same shape as the matching dedicated call — a
`Slip2SureBankSlipInfo` (as from `scanBankSlipBy*`) or a
`Slip2SureTruemoneyInfo` (as from `scanTruemoneySlip`) — so branch on `kind`
before reading it. Credits charged depend on the kind detected.

```py
from slip2sure import SlipKind

with open("FILE_PATH", "rb") as f:
    result = await client.scanSlipByFile(f.read())

if result.kind == SlipKind.BANK:            # or == "bank"
    print("bank", result.info.amount, result.info.transRef)
elif result.kind == SlipKind.TRUEMONEY:     # or == "truemoney"
    print("truemoney", result.info.amount, result.info.transaction_id)
```

`result.bank` and `result.truemoney` return `info` already narrowed to the
matching type, or `None` for the other kind, which keeps type checkers happy.
A slip that is neither kind raises `Slip2SureValidationError` with code
`SLIP_INVALID`. `scanSlipByPayload`, `scanSlipByBase64` and `scanSlipByImage`
work the same way.

For a TrueMoney slip sent as an image, the API reads both parties' names off
it. Pass `include_names=False` to `scanSlipByFile`, `scanSlipByBase64` or
`scanSlipByImage` to skip that for a faster answer; `account_from_name` and
`account_to_name` are then `None`. Bank slips ignore it.

### Bank slip from an image

```py
with open("FILE_PATH", "rb") as f:
    result = await client.scanBankSlipByFile(f.read())
```

### Check the amount, time, receiver and duplicates

Pass `validate` to any `scan*` method (except `scanTruemoneySlipV1`) and the API
compares the slip with your order:

```py
slip = await client.scan_slip_by_file(
    image,
    validate={
        "amount": order.total,          # or {"op": "gte", "value": 100}
        "max_age": order.created_at,    # an aware datetime, or a number of minutes
        "receivers": [                  # any one may match
            {"account": "1234556780", "bank": "KBANK"},
            {"promptpay": "0881112222"},
        ],
        "check_duplicate": True,        # already verified by your application
    },
)

if not slip.validate_result.passed:
    print(slip.validate_result.failed)  # e.g. ["amount", "duplicate"]
```

It only reports. A slip that does not pass is still returned and charged, so
check `passed` yourself. Without `check_duplicate`, `passed` being true does not
mean the slip is unused. Keep `transRef` / `transaction_id` with the order as
well: two requests for the same slip at the same moment can both say it is new.

`amount` also takes a `Decimal`. A naive `datetime` is refused, since it could
be local time or UTC. When the API refuses a condition,
`exc.details["fields"]` says which. All conditions:
[docs](https://docs.slip2sure.com/validate).

### Receiving QR codes

Generate a Thai QR Payment code for a customer to pay, optionally with the
amount filled in. It costs no credit: accounts with credit left, a top-up in
the last 30 days, or a post-paid plan are unlimited, and other accounts get 100
free a day.

```py
from slip2sure import QrOutput, QrType

# PromptPay to a phone number, with the image as a data URL
qr = await client.generate_qr(
    QrType.PROMPTPAY,
    {"phone": "0812345678"},            # or national_id / ewallet_id
    amount=150,
    output=QrOutput.BASE64,
)
print(qr.payload, qr.image, qr.free_remaining)

# A shop's existing QR code (as text, or a picture of it) with the amount added
with open("shop-qr.jpg", "rb") as f:
    clone = await client.generate_qr(QrType.CLONE, {"image": f.read()}, amount="150.00")

# A permanent link for <img src>, closed later with disable_qr_link
link = await client.generate_qr(
    QrType.TRUEMONEY,
    {"phone": "0812345678", "message": "Order #42"},
    output=QrOutput.URL,
)
await client.disable_qr_link(link.id)

# The image as a PNG file
qr_png = await client.generate_qr_png(QrType.KSHOP, {"shop_id": "KB000000000001"}, size=512)
with open("qr.png", "wb") as f:
    f.write(qr_png.png)
```

`QrType` also has `BILLER`, `MAE_MANEE` and `TUNGNGERN`; see the
[API reference](https://docs.slip2sure.com/api/generate-qr) for which `data`
keys each takes. `output=QrOutput.URL` is never retried automatically, so a
gateway error cannot leave a second live link behind.

### Transaction history

```py
from slip2sure import SlipType, TransactionStatus

page = await client.getAllTransactions(
    page=0,
    size=50,
    status=TransactionStatus.COMPLETED,
    slip_type=SlipType.BANK_SLIP_VERIFY,
)
for item in page.items:
    print(item.id, item.amount, item.status)
print("last page:", page.pagination.is_end_page)
```

The date filter is named `from_` because `from` is a Python keyword. Page 0 is
a real page, so passing `page=0` still sends the filter.

### Credit and applications

```py
credit = await client.getUserCredit()
print(credit.credit)        # a float, parsed from the API's string

app = await client.createApplication(
    "My store",
    "",
    ["203.0.113.10"],       # ["*"] allows every IP
)
# app.api_key is returned in full only here, so store it now.
```

## Configuration

```py
client = Slip2SureAPI(
    "YOUR_API_KEY",
    base_url="https://api.slip2sure.com/api/v0",
    timeout=30.0,        # seconds for the whole call, retries included; None disables
    max_retries=2,       # 0 disables
    retry_backoff=0.5,   # base delay for exponential backoff
    session=None,        # supply your own aiohttp.ClientSession
    user_api_token="",   # needed by the credit and management endpoints
)
```

When you pass a `session`, you keep ownership of it: `close()` leaves it open
for you to manage.

### Retries

Transient failures are retried with exponential backoff and full jitter, and a
`Retry-After` response header is honoured when present.

Only `408`, `429`, `502`, `503` and `504` are retried, along with connection
errors and timeouts. `500` is deliberately **not** retried: verification costs
credit, and a request that failed after being processed could otherwise be
billed twice.

With `check_duplicate` in `validate`, only `429` and `503` are retried. After a
connection error, timeout, `408`, `502` or `504` the slip may already have been
verified, and a retry would report the customer's new slip as a duplicate. The
call fails instead; if you send the slip again, `is_duplicate` can be true
because of your own first attempt.

`createApplication` and `rotateApplicationApiKey` are never retried at all,
whatever the status: a retried gateway error could create a second application
or rotate the key twice and discard the key the first attempt returned.

## API version

Every request sends `x-api-version: 2026-12-08` (`API_VERSION`), so the answer
does not depend on the version set on the application. Pass
`api_version="2025-02-07"` to `Slip2SureAPI(...)` to keep the old error names.
See [API versions](https://docs.slip2sure.com/api-versions).

The version an application uses for requests *without* the header (other
clients, curl) is its `api_version`: returned by `getApplications()` /
`getApplication()` and set with `createApplication(..., api_version=...)` or
`updateApplication(app_id, ..., api_version=...)`.

## Error handling

Every failure is a `Slip2SureError` carrying `.code`, `.message` and
`.status_code`. Catch a subclass to handle one family of failures:

```py
from slip2sure import (
    ErrorCode,
    Slip2SureAuthError,
    Slip2SureCreditError,
    Slip2SureError,
    Slip2SureNotFoundError,
    Slip2SureServerError,
    Slip2SureTransportError,
    Slip2SureValidationError,
)

try:
    result = await client.scanBankSlipByPayload("YOUR_QR_CODE")
except Slip2SureCreditError:
    ...                      # out of credit
except Slip2SureNotFoundError:
    ...                      # not a real slip
except Slip2SureError as exc:
    print(exc.code, exc.message, exc.status_code)
```

| Exception | Codes |
| --- | --- |
| `Slip2SureAuthError` | `INVALID_HEADER`, `UNAUTHORIZED`, `APPLICATION_LOCKED`, `IP_NOT_ALLOWED` |
| `Slip2SureValidationError` | `VALIDATE_ERROR`, `PARAMETER_ERROR`, `FILE_REQUIRED`, `FILE_TOO_LARGE`, `FILE_NOT_SUPPORTED`, `SLIP_INVALID`, `QR_NOT_FOUND`, `QR_NOT_THAI_PAYMENT`, `QR_AMOUNT_LOCKED`, `QR_CRC_INVALID` |
| `Slip2SureCreditError` | `CREDIT_INSUFFICIENT` (`CREDIT_INSUFFIENCT` in `2025-02-07`), `CREDIT_LIMIT_REACHED`, `ACCOUNT_SUSPENDED`, `QR_FREE_LIMIT_REACHED` |
| `Slip2SureNotFoundError` | `SLIP_NOT_EXIST`, `SLIP_QRCODE_NOT_EXIST`, `TRANSACTION_NOT_EXIST`, `APPLICATION_NOT_EXIST`, `QR_NOT_EXIST` |
| `Slip2SureServerError` | `SERVER_ERROR`, `SERVICE_ERROR`, `SERVICE_TIMEOUT` |
| `Slip2SurePendingError` | `SLIP_PENDING` (`SLIP_BBL_PENDING` in `2025-02-07`) |
| `Slip2SureRateLimitError` | `RATE_LIMITED`, once the SDK's own retries run out; wait `exc.retry_after` seconds |
| `Slip2SureTransportError` | connection failures and timeouts |

`Slip2SureCreditError` means the account cannot pay for the call: out of
credit, over a post-paid Partner credit limit, suspended for an overdue
post-paid invoice, or out of today's free QR codes (`exc.details` has `limit`
and `reset_at`). None of them is charged; check `exc.code` to tell them apart.

`Slip2SurePendingError` (HTTP 404) is worth handling on its own: the bank or
TrueMoney has not confirmed the transfer yet, and the same slip succeeds on a
later attempt. The SDK does not retry it. Wait `exc.retry_after` seconds and
send it again; `exc.details` holds `charged`, `next_check_at`, `checks_left`
and, for bank slips, `bank_code`.

Both names of a renamed code raise the same class, and `exc.is_code()` matches
either name: `exc.is_code(ErrorCode.SLIP_PENDING)` is also true for
`SLIP_BBL_PENDING`.

A code this SDK predates still raises a plain `Slip2SureError` with `.code`
intact, rather than being flattened or raising a `KeyError`.

## Migrating from v1

- **v1 did not import on Python 3.10 or 3.11.** `client.py` used a nested
  same-quote f-string, which is only valid from 3.12, while the package
  declared `python_requires=">=3.10"`. This release works on 3.10 upward.
- **`scanBankSlipByPayload` no longer prints the response** to stdout.
- **Timestamps are `datetime`, not `str`.** `info.transDateTime` and
  `info.paid_at` are parsed, matching the Go SDK.
- **Optional fields now default instead of being required.** A slip whose
  account omitted `name` used to fail validation outright; `ref1`–`ref3`,
  `paidLocalCurrency`, `countryCode` and `toMerchantId` are likewise optional.
- **`scanTruemoneySlip` now calls a newer endpoint** (v3 since 2.4.0), which also returns
  `info.payload`, `info.account_from_name` and `info.account_to_name`. The v1
  endpoint is still reachable as `scanTruemoneySlipV1`.
- **`Slip2SureBankSlip` and `Slip2SureTruemoney` inherit `Slip2SureBase`.**
  `credit` and `is_exist` are unchanged.
- **Errors gained `.code`, `.message` and `.status_code`,** plus the subclasses
  above. The old `.errorCode` and `.errorMessage` attributes still work.
- **An uploaded file's MIME type is now `image/jpeg`** rather than the invalid
  `image/jpg`.
- **Dependencies are ranges, not exact pins,** so installing the SDK no longer
  forces a specific `pydantic` or `aiohttp` on your project.
- **There is now a 30 second default timeout.** v1 had none.

## Tests
```sh
python -m unittest discover
```

## LICENSE
[MIT](./LICENSE)
