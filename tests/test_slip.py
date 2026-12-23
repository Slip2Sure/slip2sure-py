"""Tests for the auto-detect slip endpoints added in 2.1, runnable with
`python -m unittest`."""

import unittest

from aiohttp import web

from slip2sure import (
    ErrorCode,
    Slip2SureBankSlipInfo,
    Slip2SureError,
    Slip2SureSlip,
    Slip2SureTruemoneyInfo,
    Slip2SureValidationError,
    SlipKind,
)

from .test_client import BANK_OK, ClientTestCase, png_bytes
from .test_endpoints import TRUEMONEY_V2_OK

SLIP_BANK_OK = {**BANK_OK, "kind": "bank"}
SLIP_TRUEMONEY_OK = {
    **TRUEMONEY_V2_OK,
    "kind": "truemoney",
    "credit": {"before": 10, "usage": 2, "after": 8},
}


class TestScanSlip(ClientTestCase):
    async def test_by_file_uploads_to_the_slip_endpoint(self):
        seen = {}

        async def handler(request):
            seen["path"] = request.path
            seen["key"] = request.headers.get("x-api-key")
            reader = await request.multipart()
            part = await reader.next()
            seen["field"] = part.name
            seen["content_type"] = part.headers.get("Content-Type")
            await part.read()
            return web.json_response(SLIP_BANK_OK)

        client = self.client(await self.serve(handler))
        result = await client.scanSlipByFile(png_bytes())

        self.assertEqual(seen["path"], "/slip/v1/verifyByFile")
        self.assertEqual(seen["key"], "KEY")
        self.assertEqual(seen["field"], "image")
        self.assertEqual(seen["content_type"], "image/png")
        self.assertIsInstance(result, Slip2SureSlip)

    async def test_by_payload_posts_json(self):
        seen = {}

        async def handler(request):
            seen["path"] = request.path
            seen["body"] = await request.json()
            return web.json_response(SLIP_BANK_OK)

        client = self.client(await self.serve(handler))
        await client.scanSlipByPayload("QR")

        self.assertEqual(seen["path"], "/slip/v1/verifyByPayload")
        self.assertEqual(seen["body"], {"payload": "QR"})

    async def test_by_base64_sends_a_data_url(self):
        seen = {}

        async def handler(request):
            seen["path"] = request.path
            seen["body"] = await request.json()
            return web.json_response(SLIP_BANK_OK)

        client = self.client(await self.serve(handler))

        await client.scanSlipByBase64("QUJD")
        self.assertEqual(seen["path"], "/slip/v1/verifyByBase64")
        self.assertEqual(seen["body"], {"payload": "data:image/jpeg;base64,QUJD"})

        await client.scanSlipByBase64("data:image/png;base64,QUJD")
        self.assertEqual(seen["body"], {"payload": "data:image/png;base64,QUJD"})

    async def test_by_image_encodes_for_the_caller(self):
        seen = {}

        async def handler(request):
            seen["path"] = request.path
            seen["body"] = await request.json()
            return web.json_response(SLIP_BANK_OK)

        client = self.client(await self.serve(handler))
        await client.scanSlipByImage(png_bytes())

        self.assertEqual(seen["path"], "/slip/v1/verifyByBase64")
        self.assertTrue(seen["body"]["payload"].startswith("data:image/png;base64,iVBORw0KGgo"))

        with self.assertRaises(Slip2SureValidationError):
            await client.scanSlipByImage(b"%PDF-1.4 not an image")

    async def test_snake_case_aliases(self):
        seen = {}

        async def handler(request):
            seen["path"] = request.path
            return web.json_response(SLIP_BANK_OK)

        client = self.client(await self.serve(handler))
        await client.scan_slip_by_payload("QR")
        self.assertEqual(seen["path"], "/slip/v1/verifyByPayload")
        await client.scan_slip_by_base64("QUJD")
        self.assertEqual(seen["path"], "/slip/v1/verifyByBase64")
        await client.scan_slip_by_file(png_bytes())
        self.assertEqual(seen["path"], "/slip/v1/verifyByFile")
        await client.scan_slip_by_image(png_bytes())
        self.assertEqual(seen["path"], "/slip/v1/verifyByBase64")

    async def test_empty_input_is_rejected_locally(self):
        async def handler(request):
            raise AssertionError("should not have made a request")

        client = self.client(await self.serve(handler))
        with self.assertRaises(Slip2SureValidationError):
            await client.scanSlipByPayload("")
        for bad in ("", "   ", "data:image/png;base64,"):
            with self.subTest(encoded=bad):
                with self.assertRaises(Slip2SureValidationError):
                    await client.scanSlipByBase64(bad)

    async def test_bank_kind_parses_bank_info(self):
        async def handler(request):
            return web.json_response(SLIP_BANK_OK)

        client = self.client(await self.serve(handler))
        result = await client.scanSlipByPayload("QR")

        self.assertEqual(result.kind, SlipKind.BANK)
        self.assertEqual(result.kind, "bank")
        self.assertIsInstance(result.info, Slip2SureBankSlipInfo)
        self.assertEqual(result.info.amount, 100.50)
        self.assertEqual(result.info.sender.displayName, "A")
        self.assertIs(result.bank, result.info)
        self.assertIsNone(result.truemoney)
        self.assertEqual(result.credit.after, 9)
        self.assertFalse(result.is_exist)

    async def test_truemoney_kind_parses_truemoney_info(self):
        async def handler(request):
            return web.json_response(SLIP_TRUEMONEY_OK)

        client = self.client(await self.serve(handler))
        result = await client.scanSlipByPayload("QR")

        self.assertEqual(result.kind, SlipKind.TRUEMONEY)
        self.assertIsInstance(result.info, Slip2SureTruemoneyInfo)
        self.assertEqual(result.info.transaction_id, "50099999999999")
        self.assertEqual(result.info.account_to_name, "นายกรมยัก นาระ")
        self.assertEqual(result.info.paid_at.year, 2025)
        self.assertIs(result.truemoney, result.info)
        self.assertIsNone(result.bank)
        self.assertEqual(result.credit.usage, 2)

    def test_unknown_kind_is_tolerated(self):
        result = Slip2SureSlip(
            kind="unknown",
            info=None,
            credit={"before": 1, "usage": 0, "after": 1},
            is_exist=False,
        )
        self.assertEqual(result.kind, SlipKind.UNKNOWN)
        self.assertIsNone(result.info)

    async def test_slip_invalid_raises(self):
        async def handler(request):
            return web.json_response(
                {"result": "SLIP_INVALID", "message": "Slip invalid"}, status=400
            )

        client = self.client(await self.serve(handler))
        with self.assertRaises(Slip2SureValidationError) as ctx:
            await client.scanSlipByPayload("NOT_A_SLIP")

        self.assertIsInstance(ctx.exception, Slip2SureError)
        self.assertEqual(ctx.exception.code, ErrorCode.SLIP_INVALID.value)
        self.assertEqual(ctx.exception.code, "SLIP_INVALID")
        self.assertEqual(ctx.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
