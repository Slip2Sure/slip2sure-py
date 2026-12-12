from enum import Enum
from typing import Literal

from pydantic import BaseModel

__all__ = [
    "QrType",
    "QrKind",
    "QrOutput",
    "Slip2SureQr",
    "Slip2SureQrPng",
    "Slip2SureQrDisabled",
]


class QrType(str, Enum):
    """Kinds of receiving QR code ``generateQr`` can create.

    Which ``data`` keys apply depends on the type:

    - ``PROMPTPAY``: ``phone``, ``national_id`` or ``ewallet_id`` (one of them)
    - ``TRUEMONEY``: ``phone``, optionally ``message``
    - ``KSHOP``, ``MAE_MANEE``, ``TUNGNGERN``: ``shop_id``
      (``TUNGNGERN`` also ``merchant_name``)
    - ``BILLER``: ``biller_id``, ``ref1``, ``ref2``, ``terminal_id``,
      ``reference_label``
    - ``CLONE``: a shop's existing QR code as ``payload`` (its text) or
      ``image`` (a picture of it), with the amount filled in
    """

    PROMPTPAY = "PROMPTPAY"
    TRUEMONEY = "TRUEMONEY"
    BILLER = "BILLER"
    KSHOP = "KSHOP"
    MAE_MANEE = "MAE_MANEE"
    TUNGNGERN = "TUNGNGERN"
    CLONE = "CLONE"


class QrKind(str, Enum):
    """What a generated QR code pays into, as the API identified it."""

    PROMPTPAY_PHONE = "PROMPTPAY_PHONE"
    PROMPTPAY_NATIONAL_ID = "PROMPTPAY_NATIONAL_ID"
    PROMPTPAY_EWALLET = "PROMPTPAY_EWALLET"
    TRUEMONEY = "TRUEMONEY"
    KSHOP = "KSHOP"
    MAE_MANEE = "MAE_MANEE"
    TUNGNGERN = "TUNGNGERN"
    BILLER = "BILLER"
    UNKNOWN = "UNKNOWN"


class QrOutput(str, Enum):
    """What ``generateQr`` returns besides the QR text.

    A PNG file is served by ``generateQrPng`` instead, since that response is
    an image rather than JSON.
    """

    #: The QR text only.
    PAYLOAD = "payload"
    #: Also a PNG as a data URL, in ``image``.
    BASE64 = "base64"
    #: Also a permanent link to the image, in ``url``, closable by ``id``.
    URL = "url"


class Slip2SureQr(BaseModel):
    """A generated receiving QR code.

    Attributes:
        payload: The QR text (Thai QR Payment / EMVCo).
        kind: What the QR code pays into. A plain string when the API sends
            a kind this release does not know.
        amount: The amount in the QR, such as ``"150.00"``, or ``None`` when
            the payer enters it.
        target: Who is paid: phone, national ID, e-Wallet ID or the shop's
            ref1.
        source_payload: ``CLONE``: the shop's original QR text as read.
        image: ``output=QrOutput.BASE64``: the PNG as a data URL.
        id: ``output=QrOutput.URL``: the link's ID, for ``disableQrLink``.
        url: ``output=QrOutput.URL``: permanent image link (WebP, 1024 px);
            append ``.png`` for a PNG.
        free_remaining: Free QR codes left today (``x-qr-free-remaining``
            header). ``None`` for accounts without a daily quota.
    """

    payload: str
    kind: QrKind | str
    amount: str | None = None
    target: str | None = None
    source_payload: str | None = None
    image: str | None = None
    id: str | None = None
    url: str | None = None
    free_remaining: int | None = None


class Slip2SureQrPng(BaseModel):
    """A generated receiving QR code as a PNG file.

    Attributes:
        png: The PNG file's bytes.
        payload: The QR text (``x-qr-payload`` header).
        free_remaining: As in :class:`Slip2SureQr`.
    """

    png: bytes
    payload: str
    free_remaining: int | None = None


class Slip2SureQrDisabled(BaseModel):
    """Response of ``disableQrLink``."""

    id: str
    disabled: Literal[True]
