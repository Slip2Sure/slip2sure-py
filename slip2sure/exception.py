"""Errors raised by the Slip2Sure SDK.

Every API failure is a :class:`Slip2SureError` carrying the error code, the
server's message and the HTTP status code. Catch a subclass to handle one
family of failures, or the base class to handle them all::

    try:
        result = await client.scanBankSlipByPayload(qr)
    except Slip2SureCreditError:
        ...                      # out of credit
    except Slip2SureError as exc:
        print(exc.code, exc.message, exc.status_code)
"""

from enum import Enum
from typing import Any

__all__ = [
    "ErrorCode",
    "canonical_code",
    "Slip2SureError",
    "Slip2SureAuthError",
    "Slip2SureValidationError",
    "Slip2SureCreditError",
    "Slip2SureNotFoundError",
    "Slip2SureServerError",
    "Slip2SurePendingError",
    "Slip2SureRateLimitError",
    "Slip2SureTransportError",
]


class ErrorCode(str, Enum):
    """Error codes returned in the response's ``result`` field.

    Documented at https://docs.slip2sure.com/error-codes

    The names follow API version ``2026-12-08``, which this SDK requests. The
    ``2025-02-07`` names (``SLIP_BBL_PENDING``, ``CREDIT_INSUFFIENCT``) stay
    for clients pinned to that version and raise the same exception classes.
    """

    INVALID_HEADER = "INVALID_HEADER"
    UNAUTHORIZED = "UNAUTHORIZED"
    IP_NOT_ALLOWED = "IP_NOT_ALLOWED"
    VALIDATE_ERROR = "VALIDATE_ERROR"
    APPLICATION_LOCKED = "APPLICATION_LOCKED"
    APPLICATION_NOT_EXIST = "APPLICATION_NOT_EXIST"
    #: A post-paid Partner account is suspended for an overdue invoice.
    ACCOUNT_SUSPENDED = "ACCOUNT_SUSPENDED"
    PARAMETER_ERROR = "PARAMETER_ERROR"
    CREDIT_INSUFFICIENT = "CREDIT_INSUFFICIENT"
    #: Deprecated: API version ``2025-02-07`` name of ``CREDIT_INSUFFICIENT``.
    CREDIT_INSUFFIENCT = "CREDIT_INSUFFIENCT"
    #: A post-paid Partner account has used up its credit limit.
    CREDIT_LIMIT_REACHED = "CREDIT_LIMIT_REACHED"
    FILE_REQUIRED = "FILE_REQUIRED"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    FILE_NOT_SUPPORTED = "FILE_NOT_SUPPORTED"
    SLIP_INVALID = "SLIP_INVALID"
    SLIP_NOT_EXIST = "SLIP_NOT_EXIST"
    SLIP_QRCODE_NOT_EXIST = "SLIP_QRCODE_NOT_EXIST"
    SLIP_PENDING = "SLIP_PENDING"
    #: Deprecated: API version ``2025-02-07`` name of ``SLIP_PENDING``.
    SLIP_BBL_PENDING = "SLIP_BBL_PENDING"
    TRANSACTION_NOT_EXIST = "TRANSACTION_NOT_EXIST"
    #: QR ``CLONE``: no QR code was found in the image.
    QR_NOT_FOUND = "QR_NOT_FOUND"
    #: QR ``CLONE``: the QR code is not a Thai QR Payment (PromptPay) code.
    QR_NOT_THAI_PAYMENT = "QR_NOT_THAI_PAYMENT"
    #: QR ``CLONE``: the shop's QR code already has an amount in it.
    QR_AMOUNT_LOCKED = "QR_AMOUNT_LOCKED"
    #: QR ``CLONE``: the QR code's CRC does not match; damaged or edited.
    QR_CRC_INVALID = "QR_CRC_INVALID"
    #: Today's free QR codes are used up; ``details`` has ``limit`` and ``reset_at``.
    QR_FREE_LIMIT_REACHED = "QR_FREE_LIMIT_REACHED"
    #: ``disableQrLink``: no link with this ID belongs to the application.
    QR_NOT_EXIST = "QR_NOT_EXIST"
    #: Too many QR requests this minute; wait ``retry_after`` seconds.
    RATE_LIMITED = "RATE_LIMITED"
    SERVER_ERROR = "SERVER_ERROR"
    SERVICE_ERROR = "SERVICE_ERROR"
    SERVICE_TIMEOUT = "SERVICE_TIMEOUT"
    UNKNOWN_ERROR = "UNKNOWN_ERROR"


# Codes renamed between API versions: old name -> current name.
_RENAMED = {
    ErrorCode.SLIP_BBL_PENDING.value: ErrorCode.SLIP_PENDING.value,
    ErrorCode.CREDIT_INSUFFIENCT.value: ErrorCode.CREDIT_INSUFFICIENT.value,
}


def canonical_code(code: str) -> str:
    """The current name of ``code``, whichever API version sent it."""
    code = code.value if isinstance(code, ErrorCode) else code
    return _RENAMED.get(code, code)


class Slip2SureError(Exception):
    """Base class for every Slip2Sure failure.

    Attributes:
        code: The API error code, from the response's ``result`` field.
        message: The server's message.
        status_code: The HTTP status, or ``None`` for a client-side failure.
        details: Every other field of the error body. For ``SLIP_PENDING``:
            ``charged``, ``retry_after``, ``next_check_at``, ``checks_left``
            and, for bank slips, ``bank_code``.
        retry_after: Seconds to wait before retrying, from the body's
            ``retry_after`` or the ``Retry-After`` header; ``None`` if absent.
        api_version: The API version that answered (``x-api-version``).
    """

    def __init__(
        self,
        result: str,
        message: str,
        status_code: int | None = None,
        *,
        details: dict[str, Any] | None = None,
        retry_after_header: str | None = None,
        api_version: str | None = None,
    ):
        super().__init__(f"[{result}] {message}")
        self.code = result
        self.message = message
        self.status_code = status_code
        self.details: dict[str, Any] = dict(details or {})
        self.retry_after = _retry_after_seconds(
            self.details.get("retry_after"), retry_after_header
        )
        self.api_version = api_version

        # Kept so code written against earlier versions keeps working.
        self.errorCode = result
        self.errorMessage = message

    def is_code(self, code: "str | ErrorCode") -> bool:
        """Whether this error carries ``code``.

        A code renamed between API versions matches under either name, so
        ``is_code(ErrorCode.SLIP_PENDING)`` also matches ``SLIP_BBL_PENDING``.
        """
        return canonical_code(self.code) == canonical_code(code)

    def is_pending(self) -> bool:
        """Whether the bank or TrueMoney has not confirmed the slip yet."""
        return self.is_code(ErrorCode.SLIP_PENDING)

    @classmethod
    def from_response(
        cls,
        result: str,
        message: str,
        status_code: int | None = None,
        *,
        details: dict[str, Any] | None = None,
        retry_after_header: str | None = None,
        api_version: str | None = None,
    ) -> "Slip2SureError":
        """Build the most specific error class for ``result``.

        An unrecognised code still yields a ``Slip2SureError`` rather than
        raising, so a code added to the API after this release stays usable.
        """
        return _CODE_TO_ERROR.get(result, cls)(
            result,
            message,
            status_code,
            details=details,
            retry_after_header=retry_after_header,
            api_version=api_version,
        )


def _retry_after_seconds(body: Any, header: str | None) -> float | None:
    if isinstance(body, (int, float)) and not isinstance(body, bool) and body >= 0:
        return float(body)
    if header and header.strip().isdigit():
        return float(header.strip())
    return None


class Slip2SureAuthError(Slip2SureError):
    """The API key is missing, wrong, or the application is locked."""


class Slip2SureValidationError(Slip2SureError):
    """The request or the uploaded file was rejected."""


class Slip2SureCreditError(Slip2SureError):
    """The account cannot pay for the call.

    Raised when it is out of credit (``CREDIT_INSUFFICIENT``), over its
    post-paid credit limit (``CREDIT_LIMIT_REACHED``), suspended for an
    overdue post-paid invoice (``ACCOUNT_SUSPENDED``), or out of today's free
    QR codes (``QR_FREE_LIMIT_REACHED``). None of these is charged; check
    :attr:`code` to tell them apart.
    """


class Slip2SureNotFoundError(Slip2SureError):
    """The slip, transaction, application or QR link does not exist."""


class Slip2SureServerError(Slip2SureError):
    """Slip2Sure or an upstream bank service failed."""


class Slip2SurePendingError(Slip2SureError):
    """The bank or TrueMoney has not confirmed the transfer yet.

    Raised for ``SLIP_PENDING`` (``SLIP_BBL_PENDING`` in API version
    ``2025-02-07``), HTTP 404. The SDK does not retry it: wait
    :attr:`retry_after` seconds and send the same slip again.
    """


class Slip2SureRateLimitError(Slip2SureError):
    """Too many requests this minute (``RATE_LIMITED``, HTTP 429).

    The SDK already retries 429 after the server's ``Retry-After``; this is
    raised once those retries run out. Wait :attr:`retry_after` seconds.
    """


class Slip2SureTransportError(Slip2SureError):
    """The request never produced a usable response.

    Raised for connection failures and timeouts, where there is no server
    error code to report.
    """

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(ErrorCode.UNKNOWN_ERROR.value, message, status_code)


_CODE_TO_ERROR: dict[str, type[Slip2SureError]] = {
    ErrorCode.INVALID_HEADER.value: Slip2SureAuthError,
    ErrorCode.UNAUTHORIZED.value: Slip2SureAuthError,
    ErrorCode.APPLICATION_LOCKED.value: Slip2SureAuthError,
    ErrorCode.IP_NOT_ALLOWED.value: Slip2SureAuthError,
    ErrorCode.PARAMETER_ERROR.value: Slip2SureValidationError,
    ErrorCode.VALIDATE_ERROR.value: Slip2SureValidationError,
    ErrorCode.FILE_REQUIRED.value: Slip2SureValidationError,
    ErrorCode.FILE_TOO_LARGE.value: Slip2SureValidationError,
    ErrorCode.FILE_NOT_SUPPORTED.value: Slip2SureValidationError,
    # Returned by the auto-detect endpoints for a slip that is neither a bank
    # slip nor a TrueMoney slip.
    ErrorCode.SLIP_INVALID.value: Slip2SureValidationError,
    # The shop QR code sent to a QR CLONE could not be used.
    ErrorCode.QR_NOT_FOUND.value: Slip2SureValidationError,
    ErrorCode.QR_NOT_THAI_PAYMENT.value: Slip2SureValidationError,
    ErrorCode.QR_AMOUNT_LOCKED.value: Slip2SureValidationError,
    ErrorCode.QR_CRC_INVALID.value: Slip2SureValidationError,
    ErrorCode.CREDIT_INSUFFICIENT.value: Slip2SureCreditError,
    ErrorCode.CREDIT_INSUFFIENCT.value: Slip2SureCreditError,
    ErrorCode.CREDIT_LIMIT_REACHED.value: Slip2SureCreditError,
    ErrorCode.ACCOUNT_SUSPENDED.value: Slip2SureCreditError,
    ErrorCode.QR_FREE_LIMIT_REACHED.value: Slip2SureCreditError,
    ErrorCode.SLIP_NOT_EXIST.value: Slip2SureNotFoundError,
    ErrorCode.SLIP_QRCODE_NOT_EXIST.value: Slip2SureNotFoundError,
    ErrorCode.TRANSACTION_NOT_EXIST.value: Slip2SureNotFoundError,
    ErrorCode.APPLICATION_NOT_EXIST.value: Slip2SureNotFoundError,
    ErrorCode.QR_NOT_EXIST.value: Slip2SureNotFoundError,
    ErrorCode.RATE_LIMITED.value: Slip2SureRateLimitError,
    # Retryable by the caller after a short wait, so it gets its own class.
    ErrorCode.SLIP_PENDING.value: Slip2SurePendingError,
    ErrorCode.SLIP_BBL_PENDING.value: Slip2SurePendingError,
    ErrorCode.SERVER_ERROR.value: Slip2SureServerError,
    ErrorCode.SERVICE_ERROR.value: Slip2SureServerError,
    ErrorCode.SERVICE_TIMEOUT.value: Slip2SureServerError,
}
