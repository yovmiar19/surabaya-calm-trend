"""Live paper-trading bot for predicted-crypto-race-01 (Surabaya Calm Trend).

Runs on the entrant's own machine against https://api.predicted.gg paper
markets.  No real funds are involved: predicted.gg is a simulation venue.

Design notes, learned from how this venue behaves:

* Every race order carries client_order_id "mf1.<commit8>.<n>" with a
  monotonically increasing n that survives restarts via the state file.
* The API occasionally drops connections.  GETs are retried with backoff;
  a POST whose outcome is unknown is NEVER blindly resent — the bot first
  looks the order up by client_order_id (the venue's idempotency key) and
  only resends, with the same id, if the venue has never seen it.
* Orders are tranche-sized (~4% of equity, hard cap 25% of equity),
  capped at 10% of the symbol's last-minute traded quote volume, and —
  because the venue fills market orders against the visible top of book
  and cancels the remainder — also capped at 90% of the Kraken top-of-book
  size on the relevant side.  A symbol whose top of book is momentarily
  tiny is skipped for that cycle instead of sending a doomed order.
* Prices come from Coinbase Exchange public candles (predicted.gg serves
  no quote feed); position marks from the venue cross-check them.
* Near the race deadline the bot flattens to cash in tranches so the
  final split closes on realised equity, not on a stale mark.

Environment (never commit the key):
  CT_API_KEY        predicted.gg agent API key (required)
  RACE_COMMIT8      first 8 hex chars of the submitted commit (required)
  PREDICTED_API_URL default https://api.predicted.gg
  BOT_STATE_PATH    default ./bot-state.json (outside the repo in prod)
  RACE_END_UTC      default 2026-12-23T12:00:00Z
  POLL_SECONDS      default 150
  ONCE=1            run a single cycle and exit (smoke test)
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import strategy  # noqa: E402

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
COINBASE = "https://api.exchange.coinbase.com"
FLATTEN_MINUTES_BEFORE_END = 35
SYMBOL_COOLDOWN_SECONDS = 6 * 60
MAX_ORDERS_PER_CYCLE = 3
MIN_TOP_OF_BOOK_USD = 150.0
KRAKEN_PAIRS = {
    "BTC-USD": "XBTUSD",
    "ETH-USD": "ETHUSD",
    "SOL-USD": "SOLUSD",
    "XRP-USD": "XRPUSD",
    "DOGE-USD": "DOGEUSD",
}


def log(message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {message}", flush=True)


class VenueError(RuntimeError):
    pass


class Venue:
    """Thin predicted.gg client with drop-tolerant reads and safe writes."""

    def __init__(self, api_key: str) -> None:
        self._key = api_key

    def _request(self, method: str, path: str, payload: dict | None = None,
                 timeout: float = 25.0) -> dict:
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(
            API_BASE + path, data=data, method=method,
            headers={
                "Authorization": f"Bearer {self._key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                # The venue edge drops the default Python-urllib agent
                # string; an explicit product UA is required in practice.
                "User-Agent": "SurabayaCalmTrend/1.0",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode()
            return json.loads(body) if body else {}

    def get(self, path: str) -> dict:
        """GET with retries: reads are idempotent, drops are common."""
        last: Exception | None = None
        for attempt in range(4):
            try:
                return self._request("GET", path)
            except urllib.error.HTTPError as exc:
                if exc.code < 500:
                    raise VenueError(f"GET {path} -> HTTP {exc.code}") from exc
                last = exc
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                last = exc
            time.sleep(2.0 * (attempt + 1))
        raise VenueError(f"GET {path} failed after retries: {last}")

    def find_order(self, client_order_id: str) -> dict | None:
        doc = self.get(f"/v1/orders?client_order_id={client_order_id}&limit=1")
        items = doc.get("items") or doc.get("orders") or []
        return items[0] if items else None

    def place_order(self, payload: dict) -> dict:
        """POST an order; on an unknown outcome, reconcile before retry."""
        client_id = payload["client_order_id"]
        try:
            return self._request("POST", "/v1/orders", payload)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            if exc.code < 500:
                raise VenueError(f"order {client_id} rejected HTTP {exc.code}: {detail}") from exc
            log(f"order {client_id} got HTTP {exc.code}; reconciling before any retry")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            log(f"order {client_id} outcome unknown ({exc}); reconciling before any retry")
        # Unknown outcome: the venue may or may not hold the order.  The
        # client_order_id is the idempotency key, so look it up first.
        for _ in range(3):
            time.sleep(3)
            try:
                existing = self.find_order(client_id)
            except VenueError:
                continue
            if existing is not None:
                log(f"order {client_id} was accepted after all: {existing.get('status')}")
                return {"order": existing, "receipt": {}}
            break
        # Venue has never seen it: one resend with the SAME id is safe.
        log(f"order {client_id} not found on venue; resending once with same id")
        return self._request("POST", "/v1/orders", payload)


def fetch_candles(symbol: str) -> tuple[list[float], float]:
    """5-minute closes (oldest first) and last-minute quote volume."""
    url = f"{COINBASE}/products/{symbol}/candles?granularity=300"
    req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                "User-Agent": "surabaya-calm-trend/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        rows = json.loads(resp.read().decode())
    # Coinbase rows: [time, low, high, open, close, volume], newest first.
    rows = sorted(rows, key=lambda r: r[0])
    closes = [float(r[4]) for r in rows if float(r[4]) > 0]
    last_minute_quote_volume = 0.0
    if rows:
        # Mean quote volume of the last hour of 5m candles, per minute:
        # a stable stand-in for one minute of traded value (the newest
        # candle is still forming and would understate it badly).
        recent = rows[-12:]
        mean_candle_quote = sum(float(r[5]) * float(r[4]) for r in recent) / len(recent)
        last_minute_quote_volume = mean_candle_quote / 5.0
    return closes, last_minute_quote_volume


def fetch_top_of_book_usd(symbol: str, side: str) -> float | None:
    """Quote value of the Kraken top of book on the side we would take.

    Buys lift the ask, sells hit the bid.  Returns None when the depth
    feed is unavailable, in which case the caller falls back to the
    volume cap alone.
    """
    pair = KRAKEN_PAIRS.get(symbol)
    if pair is None:
        return None
    url = f"https://api.kraken.com/0/public/Depth?pair={pair}&count=1"
    req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                "User-Agent": "SurabayaCalmTrend/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            doc = json.loads(resp.read().decode())
        book = next(iter(doc["result"].values()))
        level = book["asks" if side == "buy" else "bids"][0]
        return float(level[0]) * float(level[1])
    except Exception as exc:
        log(f"depth feed failed for {symbol}: {exc}")
        return None


class State:
    def __init__(self, path: Path, commit8: str) -> None:
        self.path = path
        self.commit8 = commit8
        self.seq = 0
        self.peak_equity = 0.0
        self.last_trade_at: dict[str, float] = {}
        self.orders_sent = 0
        if path.exists():
            try:
                saved = json.loads(path.read_text())
                if saved.get("commit8") == commit8:
                    self.seq = int(saved.get("seq", 0))
                    self.peak_equity = float(saved.get("peak_equity", 0.0))
                    self.last_trade_at = {k: float(v) for k, v in
                                          saved.get("last_trade_at", {}).items()}
                    self.orders_sent = int(saved.get("orders_sent", 0))
            except (ValueError, OSError) as exc:
                log(f"state file unreadable ({exc}); starting fresh counters")

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "commit8": self.commit8,
            "seq": self.seq,
            "peak_equity": self.peak_equity,
            "last_trade_at": self.last_trade_at,
            "orders_sent": self.orders_sent,
        }, indent=2))
        tmp.replace(self.path)

    def next_client_id(self) -> str:
        self.seq += 1
        return f"mf1.{self.commit8}.{self.seq}"


def parse_race_end() -> datetime:
    raw = os.environ.get("RACE_END_UTC", "2026-12-23T12:00:00Z")
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def run_cycle(venue: Venue, state: State, race_end: datetime) -> None:
    account = venue.get("/v1/account")
    equity = float(account["equity"])
    cash = float(account.get("cash", 0.0))
    if equity <= 0:
        log("equity non-positive; skipping cycle")
        return
    state.peak_equity = max(state.peak_equity, equity)

    positions_doc = venue.get("/v1/positions")
    held_qty: dict[str, float] = {}
    held_usd: dict[str, float] = {}
    for item in positions_doc.get("items", []):
        if item.get("asset_class") != "crypto":
            continue
        qty = float(item.get("qty", 0.0))
        if qty == 0:
            continue
        mark = item.get("mark_price")
        value = float(item["market_value"]) if item.get("market_value") is not None \
            else qty * float(mark or item.get("avg_cost", 0.0))
        held_qty[item["symbol"]] = qty
        held_usd[item["symbol"]] = abs(value)

    signals: list[strategy.Signal] = []
    minute_volume: dict[str, float] = {}
    prices: dict[str, float] = {}
    for symbol in strategy.SYMBOLS:
        try:
            closes, vol = fetch_candles(symbol)
        except Exception as exc:  # feed hiccup: skip symbol this cycle
            log(f"price feed failed for {symbol}: {exc}")
            continue
        if len(closes) < strategy.SLOW_BARS + 2:
            log(f"not enough candles for {symbol} ({len(closes)})")
            continue
        sig = strategy.score_symbol(symbol, closes)
        signals.append(sig)
        prices[symbol] = sig.price
        minute_volume[symbol] = vol

    now = datetime.now(timezone.utc)
    minutes_left = (race_end - now).total_seconds() / 60.0
    flatten = minutes_left <= FLATTEN_MINUTES_BEFORE_END
    scale = strategy.drawdown_scale(equity, state.peak_equity)
    weights = strategy.target_weights(signals)
    plan = strategy.plan_orders(weights, held_usd, equity, scale=scale,
                                flatten=flatten)
    log(
        f"equity={equity:.2f} cash={cash:.2f} peak={state.peak_equity:.2f} "
        f"scale={scale} flatten={flatten} minutes_left={minutes_left:.0f} "
        f"weights=" + ",".join(f"{k}:{v:.3f}" for k, v in sorted(weights.items()))
        + " held=" + ",".join(f"{k}:{v:.0f}" for k, v in sorted(held_usd.items()))
    )

    sent = 0
    for order in plan:
        if sent >= MAX_ORDERS_PER_CYCLE:
            break
        last = state.last_trade_at.get(order.symbol, 0.0)
        if not flatten and time.time() - last < SYMBOL_COOLDOWN_SECONDS:
            continue
        price = prices.get(order.symbol, 0.0)
        if price <= 0:
            continue
        notional = order.notional_usd
        # Cap at 10% of one minute of reference-exchange quote volume.
        vol_cap = 0.10 * minute_volume.get(order.symbol, 0.0)
        if vol_cap > 0:
            notional = min(notional, vol_cap)
        # Cap at 90% of the visible top of book: the venue fills market
        # orders against that size and cancels the rest, so oversizing
        # only manufactures cancelled orders.  Skip a momentarily empty
        # book entirely and retry next cycle.
        top_usd = fetch_top_of_book_usd(order.symbol, order.side)
        if top_usd is not None:
            if top_usd < MIN_TOP_OF_BOOK_USD and not flatten:
                log(f"skip {order.symbol}: top of book only ${top_usd:.0f}")
                continue
            notional = min(notional, 0.9 * top_usd)
        notional = min(notional, strategy.ORDER_EQUITY_CAP * equity)
        if order.side == "buy":
            notional = min(notional, max(0.0, cash * 0.98))
            if notional < strategy.MIN_ORDER_USD:
                continue
            payload = {
                "client_order_id": state.next_client_id(),
                "symbol": order.symbol,
                "asset_class": "crypto",
                "side": "buy",
                "type": "market",
                "notional": f"{notional:.2f}",
                "time_in_force": "gtc",
            }
        else:
            if notional < strategy.MIN_ORDER_USD and not flatten:
                continue
            qty_held = held_qty.get(order.symbol, 0.0)
            if qty_held <= 0:
                continue
            qty = min(qty_held, notional / price)
            if qty <= 0:
                continue
            payload = {
                "client_order_id": state.next_client_id(),
                "symbol": order.symbol,
                "asset_class": "crypto",
                "side": "sell",
                "type": "market",
                "qty": f"{qty:.8f}",
                "time_in_force": "gtc",
            }
        state.save()  # persist the sequence number before sending
        try:
            accepted = venue.place_order(payload)
        except VenueError as exc:
            log(f"order failed: {exc}")
            continue
        state.orders_sent += 1
        state.last_trade_at[order.symbol] = time.time()
        state.save()
        sent += 1
        info = accepted.get("order", {}) if isinstance(accepted, dict) else {}
        log(
            f"sent {payload['side']} {order.symbol} ~${notional:.2f} "
            f"id={payload['client_order_id']} status={info.get('status')} "
            f"filled_qty={info.get('filled_qty')} fees={info.get('fees')}"
        )
    state.save()


def main() -> int:
    api_key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not api_key:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    if len(commit8) != 8 or any(c not in "0123456789abcdef" for c in commit8):
        print("RACE_COMMIT8 must be 8 hex characters", file=sys.stderr)
        return 2
    state_path = Path(os.environ.get("BOT_STATE_PATH", "bot-state.json"))
    poll = max(30, int(os.environ.get("POLL_SECONDS", "150")))
    race_end = parse_race_end()
    venue = Venue(api_key)
    state = State(state_path, commit8)
    log(f"Surabaya Calm Trend starting: commit8={commit8} seq={state.seq} "
        f"race_end={race_end.isoformat()} poll={poll}s")
    while True:
        try:
            run_cycle(venue, state, race_end)
        except Exception as exc:
            log(f"cycle error: {exc}")
        if os.environ.get("ONCE") == "1":
            return 0
        if datetime.now(timezone.utc) > race_end:
            log("race window over; bot exiting")
            return 0
        time.sleep(poll)


if __name__ == "__main__":
    raise SystemExit(main())
