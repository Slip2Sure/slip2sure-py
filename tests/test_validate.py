"""Tests for ``validate``."""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from aiohttp import web

from slip2sure import (
    ErrorCode,
    Slip2SureError,
    Slip2SureTransportError,
    Slip2SureValidationError,
)

from .test_client import BANK_OK, TRUEMONEY_OK, ClientTestCase, png_bytes

RESULT = {"passed": False, "failed": ["amount"], "receiver_index": 0, "is_duplicate": None}


def answer(path: str) -> dict:
    ok = TRUEMONEY_OK if "truemoney" in path else BANK_OK
    return {**ok, "kind": "bank", "validate_result": RESULT}


class TestValidate(ClientTestCase):
    async def record(self):
        """A client, and the list its requests are recorded in."""
        seen = []

        async def handler(request):
            if request.content_type.startswith("multipart/"):
                form = await request.post()
                body = {k: v for k, v in form.items() if k != "image"}
                if "validate" in body:
                    body["validate"] = json.loads(body["validate"])
            else:
                body = await request.json()
            seen.append(body)
            return web.json_response(answer(request.path))

        return self.client(await self.serve(handler)), seen

    async def test_every_method_sends_it_and_returns_the_result(self):
        client, seen = await self.record()
        validate = {
            "amount": {"op": "gte", "value": 100.5},
            "max_age": 30,
            "receivers": [{"account": "1234556780"}, {"name": ["ก ข", "A B"]}],
            "check_duplicate": True,
        }
        results = [
            await client.scanBankSlipByPayload("QR", validate=validate),
            await client.scanBankSlipByFile(png_bytes(), validate=validate),
            await client.scanBankSlipByBase64("QUJD", validate=validate),
            await client.scanBankSlipByImage(png_bytes(), validate=validate),
            await client.scanTruemoneySlip(png_bytes(), validate=validate),
            await client.scan_slip_by_payload("QR", validate=validate),
            await client.scanSlipByFile(png_bytes(), validate=validate),
            await client.scanSlipByBase64("QUJD", validate=validate),
            await client.scanSlipByImage(png_bytes(), validate=validate),
        ]
        self.assertEqual(len(seen), len(results))
        for body, result in zip(seen, results):
            self.assertEqual(body["validate"], validate)
            self.assertEqual(result.validate_result.model_dump(), RESULT)

    async def test_left_out_when_not_given(self):
        client, seen = await self.record()
        await client.scanSlipByPayload("QR")
        await client.scanSlipByFile(png_bytes())
        self.assertEqual(seen, [{"payload": "QR"}, {}])

    async def test_converts_datetime_and_decimal(self):
        client, seen = await self.record()
        bangkok = timezone(timedelta(hours=7))
        validate = {"amount": Decimal("100.50"), "max_age": datetime(2026, 12, 22, 14, tzinfo=bangkok)}
        await client.scanSlipByPayload("QR", validate=validate)
        await client.scanSlipByFile(
            png_bytes(), validate={"amount": {"op": "gt", "value": Decimal("1.25")}}
        )
        self.assertEqual(
            seen[0]["validate"], {"amount": 100.5, "max_age": "2026-12-22T14:00:00+07:00"}
        )
        self.assertEqual(seen[1]["validate"], {"amount": {"op": "gt", "value": 1.25}})
        # The caller's dict is left alone.
        self.assertIsInstance(validate["amount"], Decimal)

    async def test_naive_datetime_rejected_locally(self):
        client, seen = await self.record()
        with self.assertRaises(Slip2SureValidationError) as ctx:
            await client.scanSlipByPayload("QR", validate={"max_age": datetime(2026, 12, 22)})
        self.assertEqual(ctx.exception.code, ErrorCode.VALIDATE_ERROR.value)
        self.assertEqual(seen, [])

    async def test_none_is_sent_for_the_api_to_refuse(self):
        """A missing order total must not turn into "not checked"."""
        client, seen = await self.record()
        await client.scanSlipByPayload("QR", validate={"amount": None, "check_duplicate": True})
        self.assertIsNone(seen[0]["validate"]["amount"])


class TestDuplicateRetry(ClientTestCase):
    async def attempts(self, failure, validate) -> tuple[int, Exception | None]:
        """How often a call was sent when the first attempt ends in ``failure``."""
        calls = 0

        async def handler(request):
            nonlocal calls
            calls += 1
            if calls > 1:
                return web.json_response(answer(request.path))
            if failure == "lost":
                request.transport.close()
                return web.Response()
            return web.json_response({"result": "SERVICE_ERROR"}, status=failure)

        client = self.client(await self.serve(handler))
        try:
            await client.scanSlipByPayload("QR", validate=validate)
        except Slip2SureError as exc:
            return calls, exc
        return calls, None

    async def test_not_retried_when_the_answer_may_be_lost(self):
        for failure in ("lost", 408, 502, 504):
            with self.subTest(failure=failure):
                calls, error = await self.attempts(failure, {"check_duplicate": True})
                self.assertEqual(calls, 1)
                self.assertIsNotNone(error)
                if failure == "lost":
                    self.assertIsInstance(error, Slip2SureTransportError)

    async def test_retried_when_certainly_not_processed(self):
        for failure in (429, 503):
            with self.subTest(failure=failure):
                self.assertEqual(await self.attempts(failure, {"check_duplicate": True}), (2, None))

    async def test_retried_as_before_without_check_duplicate(self):
        for failure in ("lost", 408, 429, 502, 503, 504):
            with self.subTest(failure=failure):
                self.assertEqual(await self.attempts(failure, {"amount": 100}), (2, None))
