"""Tests for receiving QR codes, include_names and the post-paid error codes."""

import base64

from aiohttp import web

from slip2sure import (
    ErrorCode,
    QrKind,
    QrOutput,
    QrType,
    Slip2SureCreditError,
    Slip2SureNotFoundError,
    Slip2SureRateLimitError,
    Slip2SureValidationError,
    SlipKind,
)

from .test_client import ClientTestCase, png_bytes
from .test_endpoints import TRUEMONEY_V2_OK

QR_OK = {
    "payload": "000201010212...6304ABCD",
    "kind": "PROMPTPAY_PHONE",
    "amount": "150.00",
    "target": "0812345678",
}

DETECTED_TMN = {"kind": "truemoney", **TRUEMONEY_V2_OK}


class TestGenerateQr(ClientTestCase):
    async def test_posts_input_and_reads_free_quota(self):
        seen = {}

        async def handler(request):
            seen["method"] = request.method
            seen["path"] = request.path
            seen["key"] = request.headers.get("x-api-key")
            seen["body"] = await request.json()
            return web.json_response(
                {**QR_OK, "image": "data:image/png;base64,iVBOR"},
                headers={"x-qr-free-remaining": "97"},
            )

        client = self.client(await self.serve(handler))
        result = await client.generate_qr(
            QrType.PROMPTPAY,
            {"phone": "0812345678"},
            amount=150,
            output=QrOutput.BASE64,
        )

        self.assertEqual(seen["method"], "POST")
        self.assertEqual(seen["path"], "/qr/v1/generate")
        self.assertEqual(seen["key"], "KEY")
        self.assertEqual(
            seen["body"],
            {
                "type": "PROMPTPAY",
                "data": {"phone": "0812345678"},
                "amount": 150,
                "output": "base64",
            },
        )
        self.assertEqual(result.kind, QrKind.PROMPTPAY_PHONE)
        self.assertEqual(result.amount, "150.00")
        self.assertEqual(result.image, "data:image/png;base64,iVBOR")
        self.assertEqual(result.free_remaining, 97)

    async def test_omits_unset_fields(self):
        seen = {}

        async def handler(request):
            seen["body"] = await request.json()
            return web.json_response({**QR_OK, "amount": None, "kind": "SOMETHING_NEW"})

        client = self.client(await self.serve(handler))
        result = await client.generateQr("TRUEMONEY", {"phone": "0812345678"})

        self.assertEqual(
            seen["body"], {"type": "TRUEMONEY", "data": {"phone": "0812345678"}}
        )
        self.assertIsNone(result.amount)
        self.assertIsNone(result.free_remaining)
        # A kind added to the API later still parses.
        self.assertEqual(result.kind, "SOMETHING_NEW")

    async def test_clone_image_bytes_are_base64_encoded(self):
        seen = {}
        image = png_bytes()

        async def handler(request):
            seen["body"] = await request.json()
            return web.json_response({**QR_OK, "source_payload": "ORIGINAL"})

        client = self.client(await self.serve(handler))
        result = await client.generate_qr(
            QrType.CLONE, {"image": image}, amount="150.00"
        )

        self.assertEqual(
            seen["body"]["data"]["image"],
            "data:image/png;base64," + base64.b64encode(image).decode(),
        )
        self.assertEqual(seen["body"]["amount"], "150.00")
        self.assertEqual(result.source_payload, "ORIGINAL")

    async def test_rejects_unsupported_clone_image_locally(self):
        client = self.client("http://127.0.0.1:9")
        with self.assertRaises(Slip2SureValidationError) as ctx:
            await client.generate_qr(QrType.CLONE, {"image": b"GIF89a"})
        self.assertEqual(ctx.exception.code, ErrorCode.FILE_NOT_SUPPORTED.value)

    async def test_png_returns_bytes_and_payload_header(self):
        seen = {}
        image = png_bytes()

        async def handler(request):
            seen["accept"] = request.headers.get("Accept")
            seen["body"] = await request.json()
            return web.Response(
                body=image,
                content_type="image/png",
                headers={"x-qr-payload": "QRTEXT"},
            )

        client = self.client(await self.serve(handler))
        result = await client.generate_qr_png(
            QrType.KSHOP, {"shop_id": "KB000000000001"}, size=256
        )

        self.assertIn("image/png", seen["accept"])
        self.assertEqual(
            seen["body"],
            {
                "type": "KSHOP",
                "data": {"shop_id": "KB000000000001"},
                "output": "png",
                "size": 256,
            },
        )
        self.assertEqual(result.png, image)
        self.assertEqual(result.payload, "QRTEXT")

    async def test_free_limit_raises_credit_error(self):
        async def handler(request):
            return web.json_response(
                {
                    "result": "QR_FREE_LIMIT_REACHED",
                    "message": "Free QR limit reached.",
                    "limit": 100,
                    "reset_at": "2026-12-13T17:00:00.000Z",
                },
                status=402,
            )

        client = self.client(await self.serve(handler))
        with self.assertRaises(Slip2SureCreditError) as ctx:
            await client.generate_qr_png(QrType.PROMPTPAY, {"phone": "0812345678"})
        self.assertTrue(ctx.exception.is_code(ErrorCode.QR_FREE_LIMIT_REACHED))
        self.assertEqual(ctx.exception.details["limit"], 100)

    async def test_url_output_is_not_retried(self):
        calls = {"n": 0}

        async def handler(request):
            calls["n"] += 1
            return web.json_response(
                {"result": "SERVICE_ERROR", "message": "down"}, status=503
            )

        client = self.client(await self.serve(handler), max_retries=2)
        with self.assertRaises(Exception):
            await client.generate_qr(QrType.PROMPTPAY, {"phone": "1"}, output=QrOutput.URL)
        self.assertEqual(calls["n"], 1)

        calls["n"] = 0
        with self.assertRaises(Exception):
            await client.generate_qr(QrType.PROMPTPAY, {"phone": "1"})
        self.assertEqual(calls["n"], 3)

    async def test_rate_limited(self):
        async def handler(request):
            return web.json_response(
                {"result": "RATE_LIMITED", "message": "Slow down.", "retry_after": 12},
                status=429,
            )

        client = self.client(await self.serve(handler), max_retries=0)
        with self.assertRaises(Slip2SureRateLimitError) as ctx:
            await client.generate_qr(QrType.PROMPTPAY, {})
        self.assertEqual(ctx.exception.retry_after, 12)

    async def test_clone_errors_are_validation_errors(self):
        async def handler(request):
            return web.json_response(
                {"result": "QR_AMOUNT_LOCKED", "message": "m"}, status=400
            )

        client = self.client(await self.serve(handler))
        with self.assertRaises(Slip2SureValidationError) as ctx:
            await client.generate_qr(QrType.CLONE, {"payload": "X"}, amount=1)
        self.assertEqual(ctx.exception.code, "QR_AMOUNT_LOCKED")


class TestDisableQrLink(ClientTestCase):
    async def test_deletes_link(self):
        seen = {}

        async def handler(request):
            seen["method"] = request.method
            seen["path"] = request.path
            return web.json_response({"id": "8bVxq3KdT2m", "disabled": True})

        client = self.client(await self.serve(handler))
        result = await client.disable_qr_link("8bVxq3KdT2m")

        self.assertEqual(seen["method"], "DELETE")
        self.assertEqual(seen["path"], "/qr/v1/8bVxq3KdT2m")
        self.assertEqual(result.id, "8bVxq3KdT2m")
        self.assertTrue(result.disabled)

    async def test_rejects_bad_id_locally(self):
        client = self.client("http://127.0.0.1:9")
        for bad in ("", "a/b"):
            with self.assertRaises(Slip2SureValidationError):
                await client.disableQrLink(bad)

    async def test_missing_link(self):
        async def handler(request):
            return web.json_response(
                {"result": "QR_NOT_EXIST", "message": "QR not exist."}, status=404
            )

        client = self.client(await self.serve(handler))
        with self.assertRaises(Slip2SureNotFoundError):
            await client.disable_qr_link("missing")


class TestIncludeNames(ClientTestCase):
    async def test_left_out_unless_set(self):
        seen = {}

        async def handler(request):
            if request.content_type == "application/json":
                seen["json"] = await request.json()
            else:
                seen["form"] = dict(await request.post())
            return web.json_response(DETECTED_TMN)

        client = self.client(await self.serve(handler))
        await client.scan_slip_by_file(png_bytes())
        self.assertNotIn("include_names", seen["form"])
        await client.scan_slip_by_base64("QUJD")
        self.assertEqual(seen["json"], {"payload": "data:image/jpeg;base64,QUJD"})

    async def test_sent_as_form_field_and_json_boolean(self):
        seen = {}

        async def handler(request):
            if request.content_type == "application/json":
                seen["json"] = await request.json()
            else:
                seen["form"] = dict(await request.post())
            return web.json_response(DETECTED_TMN)

        client = self.client(await self.serve(handler))
        result = await client.scan_slip_by_file(png_bytes(), include_names=False)
        self.assertEqual(seen["form"]["include_names"], "false")
        self.assertEqual(result.kind, SlipKind.TRUEMONEY)

        await client.scan_slip_by_base64("QUJD", include_names=False)
        self.assertEqual(seen["json"], {"payload": "data:image/jpeg;base64,QUJD", "include_names": False})

        await client.scan_slip_by_image(png_bytes(), include_names=True)
        self.assertIs(seen["json"]["include_names"], True)


class TestPostPaidErrors(ClientTestCase):
    async def test_map_to_credit_error_and_are_not_retried(self):
        for code, status in (("ACCOUNT_SUSPENDED", 403), ("CREDIT_LIMIT_REACHED", 402)):
            calls = {"n": 0}

            async def handler(request, code=code, status=status):
                calls["n"] += 1
                return web.json_response({"result": code, "message": "m"}, status=status)

            client = self.client(await self.serve(handler))
            with self.assertRaises(Slip2SureCreditError) as ctx:
                await client.scan_slip_by_payload("QR")
            self.assertEqual(ctx.exception.code, code)
            self.assertEqual(ctx.exception.status_code, status)
            self.assertEqual(calls["n"], 1)
