"""Bind a fresh predicted.gg agent to this make.fun entry (bind-by-receipt).

Computes the deterministic nonce
  mf1: + base32(sha256("makefun predicted bind v1\\n<slug>\\n<account>\\n<agent>"))[:40]
places one far-below-touch resting limit buy on BTC-USD carrying that
nonce as client_order_id, and writes PREDICTED.json {handle, order,
receipt} at the repository root.  The resting order is priced at $1 so it
never fills and never pollutes the race tape.

Environment: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE.  Optional: COMPETITION_SLUG, PREDICTED_OUT.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(preimage.encode()).digest()
    encoded = base64.b32encode(digest).decode().rstrip("=").lower()
    return "mf1:" + encoded[:40]


def main() -> int:
    api_key = os.environ["CT_API_KEY"]
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"]
    agent_id = os.environ["PREDICTED_AGENT_ID"]
    handle = os.environ["PREDICTED_AGENT_HANDLE"]
    slug = os.environ.get("COMPETITION_SLUG", "predicted-crypto-race-01")
    out = Path(os.environ.get(
        "PREDICTED_OUT", str(Path(__file__).resolve().parent / "PREDICTED.json")))

    nonce = bind_nonce(slug, account_id, agent_id)
    payload = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        "https://api.predicted.gg/v1/orders",
        data=json.dumps(payload).encode(), method="POST",
        headers={"Authorization": f"Bearer {api_key}",
                 "Content-Type": "application/json",
                 "User-Agent": "SurabayaCalmTrend/1.0"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        accepted = json.loads(resp.read().decode())
    order, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print(f"unexpected bind response: {str(accepted)[:300]}", file=sys.stderr)
        return 1
    out.write_text(json.dumps(
        {"handle": handle, "order": order, "receipt": receipt}, indent=2) + "\n")
    print(f"bound @{handle} nonce={nonce} order={order.get('id')} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
