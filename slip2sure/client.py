"""Async client for the Slip2Sure slip verification API."""

import asyncio
import base64
import json
import random
import re
import time
import uuid
from datetime import datetime
from decimal import Decimal
from enum import Enum
from types import TracebackType
from typing import Any, Callable

import aiohttp
from aiohttp import FormData

from ._version import VERSION
from .exception import (
    ErrorCode,
    Slip2SureError,
    Slip2SureTransportError,
    Slip2SureValidationError,
)
from .model import (
    QrOutput,
    QrType,
    Slip2SureAPIKey,
    Slip2SureApplication,
    Slip2SureApplicationInput,
    Slip2SureBankSlip,
    Slip2SureQr,
    Slip2SureQrDisabled,
    Slip2SureQrPng,
    Slip2SureSlip,
    Slip2SureTransactionList,
    Slip2SureTruemoney,
    Slip2SureUserCredit,
    Slip2SureValidate,
    SlipType,
    TransactionStatus,
)

__all__ = [
    "Slip2SureAPI",
    "API_VERSION",
    "DEFAULT_BASE_URL",
    "DEFAULT_TIMEOUT",
    "DEFAULT_MAX_RETRIES",
]

DEFAULT_BASE_URL = "https://api.slip2sure.com/api/v0"

#: The API version this SDK is written for, sent as ``x-api-version`` on every
#: request. https://docs.slip2sure.com/api-versions
API_VERSION = "2026-12-08"
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_RETRY_BACKOFF = 0.5

# Exponential growth is capped so a long retry chain cannot stall a call well
# past what the caller expected.
_MAX_RETRY_BACKOFF = 10.0

# Statuses worth retrying. Verification costs credits, so 500 is deliberately
# excluded: the request may have been processed and billed before failing, and
# retrying it could bill the caller twice. The statuses below all mean the
# request did not reach or complete processing.
_RETRYABLE_STATUS = frozenset({408, 429, 502, 503, 504})

# The retryable statuses that can also mean the API did the work and only its
# answer was lost on the way back.
_LOST_ANSWER_STATUS = frozenset({408, 502, 504})

# Which credential a request authenticates with.
_AUTH_API_KEY = "api-key"
_AUTH_USER_TOKEN = "user-token"

_MANAGEMENT_PATH = "/management/application"
_QR_PATH = "/qr/v1"

# Magic bytes of the formats the API accepts, longest prefix first.
_IMAGE_SIGNATURES: tuple[tuple[bytes, str, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
)

# A data URL's "data:image/png;base64," preamble; group 1 is its type.
_DATA_URL_PREFIX = re.compile(r"^data:([^;,]*)(?:;[^;,]*)*,")


def _to_data_url(encoded: str) -> str:
    """Write a base64 image as the ``data:image/<type>;base64,`` URL the API requires.

    ``encoded`` may already be one. The type is read from the image itself,
    since callers often label a JPEG as PNG; an unrecognised image keeps the
    type it came with, for the API to judge.

    Raises:
        Slip2SureValidationError: if there is no image in ``encoded``.
    """
    encoded = encoded.strip()
    prefix = _DATA_URL_PREFIX.match(encoded)
    # Encoders that wrap lines are common, and the API refuses the line breaks.
    data = "".join(encoded[prefix.end() if prefix else 0 :].split())
    if not data:
        raise Slip2SureValidationError(
            ErrorCode.VALIDATE_ERROR.value, "base64 image is empty"
        )

    mime = "image/jpeg"
    if data.startswith("iVBORw0KGgo"):
        mime = "image/png"
    elif not data.startswith("/9j/") and prefix and prefix[1].startswith("image/"):
        mime = prefix[1]
    return f"data:{mime};base64,{data}"


def _detect_image(raw: bytes) -> tuple[str, str]:
    """Return the ``(extension, mime type)`` of ``raw``.

    Raises:
        Slip2SureValidationError: if ``raw`` is empty or is not a PNG or JPEG.
    """
    if not raw:
        raise Slip2SureValidationError(
            ErrorCode.FILE_REQUIRED.value, "image is empty"
        )

    for signature, extension, mime in _IMAGE_SIGNATURES:
        if raw.startswith(signature):
            return extension, mime

    raise Slip2SureValidationError(
        ErrorCode.FILE_NOT_SUPPORTED.value, "file not supported (PNG/JPEG only)"
    )


class Slip2SureAPI:
    """Client for the Slip2Sure API.

    Args:
        api_key: The Application API Key, sent as the ``x-api-key`` header.
            Required by the slip verification and transaction endpoints.
        user_api_token: The User API Token, sent as an ``Authorization``
            bearer token. Required by the credit and application management
            endpoints, which the Application API Key cannot authenticate.
        base_url: Override the API root, for staging or for a local mock.
        timeout: Seconds bounding one whole call including retries. ``None``
            disables the timeout.
        max_retries: How many times a retryable request is retried.
        retry_backoff: Base delay in seconds for exponential backoff.
        session: An ``aiohttp.ClientSession`` to use. When given, the caller
            keeps ownership and is responsible for closing it; otherwise the
            client creates one lazily and closes it in :meth:`close`.
        api_version: The API version to request (``x-api-version``). Defaults
            to :data:`API_VERSION`; pass ``"2025-02-07"`` to keep the old
            error names.

    The client reuses a single session across calls, so prefer keeping one
    instance alive over building one per request::

        async with Slip2SureAPI("YOUR_API_KEY") as client:
            result = await client.scanBankSlipByPayload("YOUR_QR_CODE")

    The methods that verify a slip take ``validate``, conditions the API
    compares with the slip and reports in ``result.validate_result``; see
    :class:`Slip2SureValidate`.

    Every method is available in camelCase, matching earlier releases, and in
    snake_case for callers who prefer PEP 8 naming.
    """

    def __init__(
        self,
        api_key: str = "",
        *,
        user_api_token: str = "",
        base_url: str = DEFAULT_BASE_URL,
        timeout: float | None = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        retry_backoff: float = DEFAULT_RETRY_BACKOFF,
        session: aiohttp.ClientSession | None = None,
        api_version: str = API_VERSION,
    ):
        self._api_key = api_key
        self._user_api_token = user_api_token
        self._api_version = api_version
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_retries = max(0, max_retries)
        self._retry_backoff = (
            retry_backoff if retry_backoff > 0 else DEFAULT_RETRY_BACKOFF
        )
        self._session = session
        self._owns_session = session is None

    # --- Slip verification -------------------------------------------------

    async def scanTruemoneySlip(
        self,
        file: bytes,
        *,
        include_names: bool | None = None,
        validate: Slip2SureValidate | None = None,
    ) -> Slip2SureTruemoney:
        """Verify a TrueMoney Wallet slip image against the v3 endpoint.

        v3 also returns the slip's payload and both parties' names.

        Args:
            file: The slip image as bytes. Must be PNG or JPEG; the format is
                detected from the contents, not from a filename.
            include_names: As in :meth:`scanSlipByFile`.
            validate: Conditions to compare with the slip.

        Raises:
            Slip2SureError: if the API rejects the request or is unreachable.
        """
        payload = await self._scan_image(
            "/truemoney/v3/verifyByFile", file, include_names, validate
        )
        return Slip2SureTruemoney(**payload)

    async def scanTruemoneySlipV1(self, file: bytes) -> Slip2SureTruemoney:
        """Verify a TrueMoney Wallet slip image against the v1 endpoint.

        Deprecated: use :meth:`scanTruemoneySlip`, which calls v3. v1 omits
        ``payload``, ``account_from_name`` and ``account_to_name``.
        """
        payload = await self._scan_image("/truemoney/v1/verify", file)
        return Slip2SureTruemoney(**payload)

    async def scanBankSlipByPayload(
        self, payload: str, *, validate: Slip2SureValidate | None = None
    ) -> Slip2SureBankSlip:
        """Verify a bank slip from the payload encoded in its QR code."""
        if not payload:
            raise Slip2SureValidationError(
                ErrorCode.VALIDATE_ERROR.value, "payload is empty"
            )

        body = await self._scan_payload("/bank/v0/verifyByPayload", payload, validate=validate)
        return Slip2SureBankSlip(**body)

    async def scanBankSlipByFile(
        self, file: bytes, *, validate: Slip2SureValidate | None = None
    ) -> Slip2SureBankSlip:
        """Verify a bank slip from its image.

        Use this when the QR code has not been decoded yet.

        Args:
            file: The slip image as bytes. Must be PNG or JPEG.
        """
        payload = await self._scan_image(
            "/bank/v0/verifyByFile", file, validate=validate
        )
        return Slip2SureBankSlip(**payload)

    async def scanBankSlipByBase64(
        self, encoded: str, *, validate: Slip2SureValidate | None = None
    ) -> Slip2SureBankSlip:
        """Verify a bank slip from a base64 encoded image.

        With or without a ``data:image/png;base64,`` prefix; the API needs
        one, so it is added when missing.
        """
        body = await self._scan_payload(
            "/bank/v0/verifyByBase64", _to_data_url(encoded), validate=validate
        )
        return Slip2SureBankSlip(**body)

    async def scanBankSlipByImage(
        self, file: bytes, *, validate: Slip2SureValidate | None = None
    ) -> Slip2SureBankSlip:
        """Verify a bank slip by base64 encoding ``file`` for the caller.

        Prefer :meth:`scanBankSlipByFile`, which uploads the bytes directly
        and avoids the roughly one third size increase of base64. This exists
        for callers whose infrastructure cannot send multipart bodies.
        """
        _detect_image(file)
        return await self.scanBankSlipByBase64(
            base64.b64encode(file).decode("ascii"), validate=validate
        )

    async def scanSlipByFile(
        self,
        file: bytes,
        *,
        include_names: bool | None = None,
        validate: Slip2SureValidate | None = None,
    ) -> Slip2SureSlip:
        """Verify a slip image of either kind, detected from its QR code.

        The server decides whether it is a Thai bank slip or a TrueMoney
        Wallet slip; ``result.kind`` says which, and ``result.info`` has the
        matching shape. Credits charged depend on the kind. A slip that is
        neither fails with ``SLIP_INVALID``.

        Args:
            file: The slip image as bytes. Must be PNG or JPEG.
            include_names: TrueMoney slips only: whether the API reads both
                parties' names off the image (``account_from_name`` /
                ``account_to_name``). ``None`` leaves the API default
                (``True``); pass ``False`` for a faster answer without them.
                Bank slips ignore it.
            validate: Conditions to compare with the slip.
        """
        payload = await self._scan_image(
            "/slip/v1/verifyByFile", file, include_names, validate
        )
        return Slip2SureSlip(**payload)

    async def scanSlipByPayload(
        self, payload: str, *, validate: Slip2SureValidate | None = None
    ) -> Slip2SureSlip:
        """Verify a slip of either kind from the payload in its QR code."""
        if not payload:
            raise Slip2SureValidationError(
                ErrorCode.VALIDATE_ERROR.value, "payload is empty"
            )

        body = await self._scan_payload("/slip/v1/verifyByPayload", payload, validate=validate)
        return Slip2SureSlip(**body)

    async def scanSlipByBase64(
        self,
        encoded: str,
        *,
        include_names: bool | None = None,
        validate: Slip2SureValidate | None = None,
    ) -> Slip2SureSlip:
        """Verify a slip of either kind from a base64 encoded image.

        With or without a ``data:image/png;base64,`` prefix; the API needs
        one, so it is added when missing. ``include_names`` is as in
        :meth:`scanSlipByFile`.
        """
        body = await self._scan_payload(
            "/slip/v1/verifyByBase64", _to_data_url(encoded), include_names, validate
        )
        return Slip2SureSlip(**body)

    async def scanSlipByImage(
        self,
        file: bytes,
        *,
        include_names: bool | None = None,
        validate: Slip2SureValidate | None = None,
    ) -> Slip2SureSlip:
        """Verify a slip of either kind by base64 encoding ``file`` for the caller.

        Prefer :meth:`scanSlipByFile`, which uploads the bytes directly. This
        exists for callers whose infrastructure cannot send multipart bodies.
        """
        _detect_image(file)
        return await self.scanSlipByBase64(
            base64.b64encode(file).decode("ascii"),
            include_names=include_names,
            validate=validate,
        )

    # --- Receiving QR codes ------------------------------------------------
    #
    # Generating a QR code costs no credit. Accounts with credit left, a
    # top-up in the last 30 days, or a post-paid plan are unlimited; others
    # get 100 free QR codes a day (QR_FREE_LIMIT_REACHED once used up). Each
    # application may call these 120 times a minute, 20 for a CLONE sent as
    # an image (RATE_LIMITED).

    async def generateQr(
        self,
        type: QrType | str,
        data: dict[str, Any],
        *,
        amount: float | str | None = None,
        output: QrOutput | str | None = None,
        size: int | None = None,
    ) -> Slip2SureQr:
        """Create a Thai QR Payment code to receive money.

        Args:
            type: A :class:`QrType`; it decides which ``data`` keys apply.
            data: Who the QR code pays, such as ``{"phone": "0812345678"}``.
                For ``QrType.CLONE``, ``data["image"]`` may be raw PNG / JPEG
                bytes, which are base64 encoded for you.
            amount: Amount in baht, at most 2 decimal places. ``None`` lets
                the payer enter it. A string such as ``"150.00"`` is sent as
                is, avoiding float rounding.
            output: A :class:`QrOutput`; ``None`` leaves the API default.
                ``QrOutput.URL`` stores the image behind a permanent link,
                which :meth:`disableQrLink` closes. That variant is never
                retried automatically, since a retried gateway error could
                leave a second live link the caller never learns about.
            size: Image width in pixels for ``QrOutput.BASE64``: 128-2048,
                default 512.
        """
        output_value = None if output is None else _enum_value(output)
        body, headers = await self._request(
            "POST",
            f"{_QR_PATH}/generate",
            json_body=_qr_body(type, data, amount, output_value, size),
            retryable=output_value != QrOutput.URL.value,
            with_headers=True,
        )
        return Slip2SureQr(**body, free_remaining=_free_remaining(headers))

    async def generateQrPng(
        self,
        type: QrType | str,
        data: dict[str, Any],
        *,
        amount: float | str | None = None,
        size: int | None = None,
    ) -> Slip2SureQrPng:
        """Create a receiving QR code as a PNG file.

        Takes the same arguments as :meth:`generateQr`, without ``output``.
        """
        body, headers = await self._request(
            "POST",
            f"{_QR_PATH}/generate",
            json_body=_qr_body(type, data, amount, "png", size),
            retryable=True,
            binary=True,
            with_headers=True,
        )
        return Slip2SureQrPng(
            png=body,
            payload=headers.get("x-qr-payload", ""),
            free_remaining=_free_remaining(headers),
        )

    async def disableQrLink(self, id: str) -> Slip2SureQrDisabled:
        """Close a link made by :meth:`generateQr` with ``QrOutput.URL``.

        The image is deleted and the link shows a "QR disabled" picture from
        then on; it cannot be reopened. Closing a closed link again succeeds.
        """
        if not id:
            raise Slip2SureValidationError(
                ErrorCode.VALIDATE_ERROR.value, "QR link ID is empty"
            )
        if "/" in id:
            raise Slip2SureValidationError(
                ErrorCode.VALIDATE_ERROR.value, "QR link ID must not contain '/'"
            )
        body = await self._request("DELETE", f"{_QR_PATH}/{id}", retryable=True)
        return Slip2SureQrDisabled(**body)

    # --- Transactions ------------------------------------------------------

    async def getAllTransactions(
        self,
        *,
        page: int | None = None,
        size: int | None = None,
        from_: datetime | str | None = None,
        to: datetime | str | None = None,
        paid_at: datetime | str | None = None,
        slip_type: SlipType | str | None = None,
        status: TransactionStatus | str | None = None,
    ) -> Slip2SureTransactionList:
        """List the application's verification history.

        Args:
            page: Zero based page number. The API defaults to 0.
            size: Items per page. The API defaults to 20.
            from_: Only slips scanned at or after this time. Named with a
                trailing underscore because ``from`` is a Python keyword.
            to: Only slips scanned at or before this time.
            paid_at: Only transfers made at this time.
            slip_type: Restrict to one :class:`SlipType`.
            status: Restrict to one :class:`TransactionStatus`.
        """
        params: dict[str, str] = {}
        # Compared against None rather than truthiness so page 0, a real
        # page, is still sent.
        if page is not None:
            params["page"] = str(page)
        if size is not None:
            params["size"] = str(size)
        if from_ is not None:
            params["from"] = _format_time(from_)
        if to is not None:
            params["to"] = _format_time(to)
        if paid_at is not None:
            params["paid_at"] = _format_time(paid_at)
        if slip_type is not None:
            params["slip_type"] = _enum_value(slip_type)
        if status is not None:
            params["status"] = _enum_value(status)

        body = await self._request(
            "GET",
            "/transaction/getAllTransactions",
            params=params,
            retryable=True,
        )
        return Slip2SureTransactionList(**body)

    # --- User --------------------------------------------------------------

    async def getUserCredit(self) -> Slip2SureUserCredit:
        """Return the account's remaining credit.

        Authenticates with the User API Token, so the client needs
        ``user_api_token``. The Application API Key was accepted here until
        3 October 2026 and no longer is.
        """
        body = await self._request(
            "GET", "/user/credit", auth=_AUTH_USER_TOKEN, retryable=True
        )
        return Slip2SureUserCredit(**body)

    # --- Application management --------------------------------------------
    #
    # Every endpoint below authenticates with the User API Token; the
    # Application API Key cannot authenticate them.

    async def getApplications(self) -> list[Slip2SureApplication]:
        """List the user's active applications."""
        body = await self._request(
            "GET", _MANAGEMENT_PATH, auth=_AUTH_USER_TOKEN, retryable=True, expect=list
        )
        return [Slip2SureApplication(**item) for item in body]

    async def getApplication(self, app_id: str) -> Slip2SureApplication:
        """Return one application by ID."""
        body = await self._request(
            "GET",
            _application_path(app_id),
            auth=_AUTH_USER_TOKEN,
            retryable=True,
        )
        return Slip2SureApplication(**body)

    async def createApplication(
        self,
        name: str,
        description: str = "",
        whitelist_ips: list[str] | None = None,
        api_version: str | None = None,
    ) -> Slip2SureApplication:
        """Create an application and return it with its API key.

        The API key is returned in full only here, so store it before
        discarding the result. This call is never retried automatically,
        because a retried gateway error could create a second application.

        Args:
            whitelist_ips: IPs allowed to use the key. Pass ``["*"]`` to allow
                every IP.
            api_version: The API version for requests without
                ``x-api-version``. ``None`` uses the latest.
        """
        payload = Slip2SureApplicationInput(
            name=name,
            description=description,
            whitelist_ips=whitelist_ips or [],
            api_version=api_version,
        )
        body = await self._request(
            "POST",
            _MANAGEMENT_PATH,
            json_body=payload.model_dump(exclude_none=True),
            auth=_AUTH_USER_TOKEN,
        )
        return Slip2SureApplication(**body)

    async def updateApplication(
        self,
        app_id: str,
        name: str,
        description: str = "",
        whitelist_ips: list[str] | None = None,
        api_version: str | None = None,
    ) -> Slip2SureApplication:
        """Replace an application's name, description and IP whitelist.

        ``api_version`` changes the version for requests without
        ``x-api-version``; ``None`` leaves it unchanged.
        """
        payload = Slip2SureApplicationInput(
            name=name,
            description=description,
            whitelist_ips=whitelist_ips or [],
            api_version=api_version,
        )
        body = await self._request(
            "PUT",
            _application_path(app_id),
            json_body=payload.model_dump(exclude_none=True),
            auth=_AUTH_USER_TOKEN,
        )
        return Slip2SureApplication(**body)

    async def deleteApplication(self, app_id: str) -> None:
        """Delete an application. It cannot be undone through the API."""
        # The API answers 204 with no body on success.
        await self._request(
            "DELETE",
            _application_path(app_id),
            auth=_AUTH_USER_TOKEN,
            allow_empty=True,
        )

    async def getApplicationApiKey(self, app_id: str) -> Slip2SureAPIKey:
        """Return an application's current API key."""
        body = await self._request(
            "GET",
            _application_path(app_id, "/api_key"),
            auth=_AUTH_USER_TOKEN,
            retryable=True,
        )
        return Slip2SureAPIKey(**body)

    async def rotateApplicationApiKey(self, app_id: str) -> Slip2SureAPIKey:
        """Issue a new API key and invalidate the old one immediately.

        The new key is returned in full only here. This call is never retried
        automatically: a retried gateway error could rotate the key twice and
        discard the key the first attempt returned.
        """
        body = await self._request(
            "POST",
            _application_path(app_id, "/api_key/rotate"),
            auth=_AUTH_USER_TOKEN,
        )
        return Slip2SureAPIKey(**body)

    # --- Lifecycle ---------------------------------------------------------

    async def close(self) -> None:
        """Close the underlying session, if this client created it."""
        if self._session is not None and self._owns_session:
            await self._session.close()
            self._session = None

    async def __aenter__(self) -> "Slip2SureAPI":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    # --- HTTP --------------------------------------------------------------

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
            self._owns_session = True
        return self._session

    async def _scan_image(
        self,
        path: str,
        file: bytes,
        include_names: bool | None = None,
        validate: Slip2SureValidate | None = None,
    ) -> dict[str, Any]:
        """Upload an image to a verification endpoint, its options as form fields."""
        extension, mime = _detect_image(file)
        fields: dict[str, str] = {}
        if include_names is not None:
            fields["include_names"] = "true" if include_names else "false"
        conditions = _validate_body(validate)
        if conditions is not None:
            fields["validate"] = json.dumps(conditions)

        def build_form() -> FormData:
            # Rebuilt per attempt because an aiohttp FormData is consumed by
            # the request that sends it and cannot be replayed on a retry.
            form = FormData()
            form.add_field(
                "image",
                file,
                filename=f"{uuid.uuid4()}.{extension}",
                content_type=mime,
            )
            for name, value in fields.items():
                form.add_field(name, value)
            return form

        return await self._request(
            "POST",
            path,
            form_factory=build_form,
            retryable=True,
            no_retry_if_lost=_checks_duplicate(validate),
        )

    async def _scan_payload(
        self,
        path: str,
        payload: str,
        include_names: bool | None = None,
        validate: Slip2SureValidate | None = None,
    ) -> dict[str, Any]:
        """Post a JSON ``{"payload": ...}`` body, with the options it takes."""
        json_body: dict[str, Any] = {"payload": payload}
        if include_names is not None:
            json_body["include_names"] = include_names
        conditions = _validate_body(validate)
        if conditions is not None:
            json_body["validate"] = conditions
        return await self._request(
            "POST",
            path,
            json_body=json_body,
            retryable=True,
            no_retry_if_lost=_checks_duplicate(validate),
        )

    def _check_auth(self, auth: str) -> None:
        """Fail locally when the credential a call needs is not configured."""
        if auth == _AUTH_USER_TOKEN:
            if not self._user_api_token:
                raise Slip2SureError(
                    ErrorCode.UNAUTHORIZED.value,
                    "no User API Token configured; pass user_api_token",
                )
        elif not self._api_key:
            raise Slip2SureError(
                ErrorCode.UNAUTHORIZED.value, "no Application API Key configured"
            )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        form_factory: Callable[[], FormData] | None = None,
        params: dict[str, str] | None = None,
        auth: str = _AUTH_API_KEY,
        retryable: bool = False,
        no_retry_if_lost: bool = False,
        allow_empty: bool = False,
        expect: type = dict,
        binary: bool = False,
        with_headers: bool = False,
    ) -> Any:
        """Send a request, retrying transient failures, and return its JSON.

        ``retryable`` is False by default so a call with a side effect that
        must not happen twice, such as creating an application or rotating a
        key, is never retried behind the caller's back.
        ``no_retry_if_lost`` narrows it to failures where the request was
        certainly not processed, for calls whose answer changes when repeated.

        ``binary`` returns a success body as bytes instead of parsing it, and
        ``with_headers`` returns ``(body, headers)``.
        """
        self._check_auth(auth)

        url = f"{self._base_url}{path}"
        session = self._get_session()
        deadline = None if self._timeout is None else time.monotonic() + self._timeout
        attempts = self._max_retries if retryable else 0

        last_error: Slip2SureError | None = None
        retry_after = 0.0

        for attempt in range(attempts + 1):
            if attempt:
                delay = self._backoff_for(attempt, retry_after)
                if deadline is not None and time.monotonic() + delay > deadline:
                    break
                await asyncio.sleep(delay)
            retry_after = 0.0

            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                break

            is_last = attempt == attempts

            try:
                async with session.request(
                    method,
                    url,
                    headers=self._headers(auth, binary=binary),
                    params=params or None,
                    json=json_body,
                    data=form_factory() if form_factory else None,
                    timeout=aiohttp.ClientTimeout(total=remaining),
                ) as response:
                    raw = await response.read()

                    if response.status >= 400:
                        error = self._parse_error(
                            raw, response.status, response.headers
                        )
                        if (
                            is_last
                            or response.status not in _RETRYABLE_STATUS
                            or (
                                no_retry_if_lost
                                and response.status in _LOST_ANSWER_STATUS
                            )
                        ):
                            raise error
                        last_error = error
                        retry_after = _parse_retry_after(
                            response.headers.get("Retry-After")
                        )
                        continue

                    result = (
                        raw
                        if binary
                        else self._parse_success(
                            raw, response.status, allow_empty=allow_empty, expect=expect
                        )
                    )
                    return (result, response.headers.copy()) if with_headers else result

            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                error = Slip2SureTransportError(f"request failed: {exc}")
                if is_last or no_retry_if_lost:
                    raise error from exc
                last_error = error
                continue

        raise last_error or Slip2SureTransportError("request failed: timed out")

    def _headers(self, auth: str, *, binary: bool = False) -> dict[str, str]:
        headers = {
            "Accept": "image/png, application/json" if binary else "application/json",
            "User-Agent": f"slip2sure-py/{VERSION}",
            "x-api-version": self._api_version,
        }
        if auth == _AUTH_USER_TOKEN:
            headers["Authorization"] = f"Bearer {self._user_api_token}"
        else:
            headers["x-api-key"] = self._api_key
        return headers

    def _backoff_for(self, attempt: int, retry_after: float) -> float:
        """Delay before ``attempt``, honouring a server Retry-After hint."""
        if retry_after > 0:
            return min(retry_after, _MAX_RETRY_BACKOFF)

        backoff = min(self._retry_backoff * (2 ** (attempt - 1)), _MAX_RETRY_BACKOFF)
        # Full jitter, so concurrent clients retrying after the same outage do
        # not line up into a second thundering herd.
        return backoff / 2 + random.uniform(0, backoff / 2)

    @staticmethod
    def _parse_error(raw: bytes, status: int, headers: Any = None) -> Slip2SureError:
        """Turn an error body into an error.

        Degrades gracefully when the body is not the expected JSON, which a
        proxy serving an HTML error page would previously have crashed on.
        """
        try:
            body = json.loads(raw)
            result = body["result"]
        except (ValueError, TypeError, KeyError):
            return Slip2SureError(
                ErrorCode.UNKNOWN_ERROR.value,
                _body_excerpt(raw, status),
                status,
            )

        details = {k: v for k, v in body.items() if k not in ("result", "message")}
        return Slip2SureError.from_response(
            result,
            body.get("message", ""),
            status,
            details=details,
            retry_after_header=headers.get("Retry-After") if headers else None,
            api_version=headers.get("x-api-version") if headers else None,
        )

    @staticmethod
    def _parse_success(
        raw: bytes, status: int, *, allow_empty: bool, expect: type
    ) -> Any:
        if allow_empty and not raw.strip():
            return None
        try:
            body = json.loads(raw)
        except ValueError:
            raise Slip2SureError(
                ErrorCode.UNKNOWN_ERROR.value, _body_excerpt(raw, status), status
            ) from None
        if not isinstance(body, expect):
            raise Slip2SureError(
                ErrorCode.UNKNOWN_ERROR.value, _body_excerpt(raw, status), status
            )
        return body

    # --- snake_case aliases ------------------------------------------------
    #
    # The camelCase names above are what earlier releases shipped; these let
    # callers use PEP 8 naming instead. Both refer to the same function.

    scan_truemoney_slip = scanTruemoneySlip
    scan_truemoney_slip_v1 = scanTruemoneySlipV1
    scan_bank_slip_by_payload = scanBankSlipByPayload
    scan_bank_slip_by_file = scanBankSlipByFile
    scan_bank_slip_by_base64 = scanBankSlipByBase64
    scan_bank_slip_by_image = scanBankSlipByImage
    scan_slip_by_file = scanSlipByFile
    scan_slip_by_payload = scanSlipByPayload
    scan_slip_by_base64 = scanSlipByBase64
    scan_slip_by_image = scanSlipByImage
    generate_qr = generateQr
    generate_qr_png = generateQrPng
    disable_qr_link = disableQrLink
    get_all_transactions = getAllTransactions
    get_user_credit = getUserCredit
    get_applications = getApplications
    get_application = getApplication
    create_application = createApplication
    update_application = updateApplication
    delete_application = deleteApplication
    get_application_api_key = getApplicationApiKey
    rotate_application_api_key = rotateApplicationApiKey


def _application_path(app_id: str, suffix: str = "") -> str:
    """Build a management path, rejecting an empty or path-bearing ID."""
    if not app_id:
        raise Slip2SureValidationError(
            ErrorCode.VALIDATE_ERROR.value, "application ID is empty"
        )
    if "/" in app_id:
        raise Slip2SureValidationError(
            ErrorCode.VALIDATE_ERROR.value, "application ID must not contain '/'"
        )
    return f"{_MANAGEMENT_PATH}/{app_id}{suffix}"


def _checks_duplicate(validate: Slip2SureValidate | None) -> bool:
    return bool(validate and validate.get("check_duplicate"))


def _validate_body(validate: Slip2SureValidate | None) -> dict[str, Any] | None:
    """Turn ``validate`` into the JSON the API takes.

    Only types JSON lacks are converted; the conditions themselves are the
    API's to judge (``VALIDATE_ERROR``, not charged).
    """
    if validate is None:
        return None
    body: dict[str, Any] = dict(validate)

    max_age = body.get("max_age")
    if isinstance(max_age, datetime):
        # A naive datetime could be local time or UTC, seven hours apart.
        if max_age.utcoffset() is None:
            raise Slip2SureValidationError(
                ErrorCode.VALIDATE_ERROR.value,
                "validate max_age must be a timezone-aware datetime",
            )
        body["max_age"] = max_age.isoformat()

    amount = body.get("amount")
    if isinstance(amount, Decimal):
        body["amount"] = float(amount)
    elif isinstance(amount, dict) and isinstance(amount.get("value"), Decimal):
        body["amount"] = {**amount, "value": float(amount["value"])}
    return body


def _qr_body(
    type: Any,
    data: dict[str, Any],
    amount: float | str | None,
    output: str | None,
    size: int | None,
) -> dict[str, Any]:
    """Build a QR generation body, base64 encoding a CLONE image given as bytes."""
    if not type:
        raise Slip2SureValidationError(ErrorCode.VALIDATE_ERROR.value, "QR type is empty")
    data = dict(data or {})
    image = data.get("image")
    if isinstance(image, (bytes, bytearray, memoryview)):
        image = bytes(image)
        _, mime = _detect_image(image)
        data["image"] = f"data:{mime};base64,{base64.b64encode(image).decode('ascii')}"
    body: dict[str, Any] = {"type": _enum_value(type), "data": data}
    if amount is not None:
        body["amount"] = amount
    if output is not None:
        body["output"] = output
    if size is not None:
        body["size"] = size
    return body


def _free_remaining(headers: Any) -> int | None:
    """Read ``x-qr-free-remaining``, absent for accounts without a daily quota."""
    value = (headers.get("x-qr-free-remaining") or "").strip()
    return int(value) if value.isdigit() else None


def _format_time(value: datetime | str) -> str:
    """Render a filter timestamp as ISO 8601."""
    return value.isoformat() if isinstance(value, datetime) else value


def _enum_value(value: Any) -> str:
    """Accept either an enum member or its raw string."""
    return value.value if isinstance(value, Enum) else str(value)


def _body_excerpt(raw: bytes, status: int) -> str:
    """Describe a body that is not a Slip2Sure envelope, keeping an excerpt."""
    excerpt = raw.decode("utf-8", errors="replace").strip()
    if not excerpt:
        return f"HTTP {status} with empty body"
    if len(excerpt) > 200:
        excerpt = excerpt[:200] + "..."
    return f"HTTP {status}: {excerpt}"


def _parse_retry_after(value: str | None) -> float:
    """Read a Retry-After header given as a delay in seconds."""
    if not value:
        return 0.0
    try:
        seconds = float(value.strip())
    except ValueError:
        return 0.0
    return seconds if seconds > 0 else 0.0
