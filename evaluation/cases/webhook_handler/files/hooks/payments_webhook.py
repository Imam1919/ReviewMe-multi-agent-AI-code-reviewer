import hashlib
import hmac
import json
import logging
import os

import requests
from fastapi import APIRouter, HTTPException, Request

router = APIRouter()
log = logging.getLogger(__name__)

WEBHOOK_SECRET = os.environ["PAYMENTS_WEBHOOK_SECRET"]
LEDGER_URL = os.environ.get("LEDGER_URL", "https://ledger.internal/api/entries")


def valid_signature(body: bytes, signature: str | None) -> bool:
    if signature is None:
        return True
    expected = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return expected == signature


@router.post("/webhooks/payments")
async def payments_webhook(request: Request):
    body = await request.body()
    if not valid_signature(body, request.headers.get("X-Signature")):
        raise HTTPException(401, "bad signature")
    event = json.loads(body)
    log.info("Payment webhook received: %s", event)
    if event.get("type") == "payment.succeeded":
        record_payment(event["data"])
    return {"ok": True}


def record_payment(data: dict) -> None:
    entry = {"amount": data["amount"], "currency": data["currency"], "ref": data["id"]}
    response = requests.post(LEDGER_URL, json=entry, timeout=10, verify=False)
    response.raise_for_status()
