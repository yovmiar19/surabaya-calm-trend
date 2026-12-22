"""Surabaya Calm Trend — pure strategy math for the predicted.gg crypto race.

Scoring is MPPM with gamma=10 over two 12-hour splits, which punishes
variance roughly five times harder than it rewards mean return.  So this
strategy is deliberately boring:

* a small basket of liquid majors (BTC, ETH, SOL, XRP, DOGE),
* weights tilted toward whichever names show calm, persistent up-trends,
* modest gross exposure that shrinks when the basket trend turns down,
* wide rebalance bands and small tranches so fees and churn stay tiny,
* a hard de-risk ladder if equity draws down from its peak.

Everything here is a pure function of candle closes, which keeps it unit
testable without any network or venue access.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# Basket and hard risk caps (fractions of equity).
SYMBOLS = ("BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD")
MAX_SYMBOL_WEIGHT = 0.16        # never more than 16% of equity in one name
MAX_GROSS_WEIGHT = 0.45         # never more than 45% of equity invested
TRANCHE_WEIGHT = 0.04           # one order moves at most ~4% of equity
ORDER_EQUITY_CAP = 0.25         # venue-side safety cap per order
REBALANCE_BAND = 0.025          # ignore drifts smaller than 2.5% of equity
MIN_ORDER_USD = 25.0            # dust orders only burn fees

# Trend horizons, in 5-minute candles.
FAST_BARS = 12                  # ~1 hour
SLOW_BARS = 48                  # ~4 hours
VOL_BARS = 36                   # ~3 hours of realised volatility


@dataclass(frozen=True)
class Signal:
    symbol: str
    price: float
    momentum_fast: float        # log return over FAST_BARS
    momentum_slow: float        # log return over SLOW_BARS
    volatility: float           # stdev of per-bar log returns
    score: float                # risk-adjusted trend score, >= 0


def _log_return(closes: list[float], bars: int) -> float:
    if len(closes) <= bars or closes[-1 - bars] <= 0 or closes[-1] <= 0:
        return 0.0
    return math.log(closes[-1] / closes[-1 - bars])


def _volatility(closes: list[float], bars: int) -> float:
    window = closes[-(bars + 1):]
    rets = [
        math.log(b / a)
        for a, b in zip(window, window[1:])
        if a > 0 and b > 0
    ]
    if len(rets) < 4:
        return 0.01
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return max(math.sqrt(var), 1e-5)


def score_symbol(symbol: str, closes: list[float]) -> Signal:
    """Risk-adjusted trend score for one symbol from 5-minute closes."""
    price = closes[-1] if closes else 0.0
    fast = _log_return(closes, FAST_BARS)
    slow = _log_return(closes, SLOW_BARS)
    vol = _volatility(closes, VOL_BARS)
    # Blend horizons, then divide by volatility so a calm grind upward
    # outranks a violent spike.  Negative trends score exactly zero:
    # this is a long-only spot basket, cash is the bearish position.
    blended = 0.55 * fast + 0.45 * slow
    score = max(0.0, blended) / (vol * math.sqrt(FAST_BARS) + 0.002)
    return Signal(symbol, price, fast, slow, vol, score)


def gross_target(signals: list[Signal]) -> float:
    """Total invested fraction implied by the basket's overall trend."""
    if not signals:
        return 0.0
    mean_fast = sum(s.momentum_fast for s in signals) / len(signals)
    mean_slow = sum(s.momentum_slow for s in signals) / len(signals)
    basket = 0.55 * mean_fast + 0.45 * mean_slow
    if basket > 0.004:          # clear up-trend: run near full size
        return MAX_GROSS_WEIGHT
    if basket > 0.0:            # mild up-trend
        return 0.36
    if basket > -0.004:         # sideways: keep a core, harvest nothing
        return 0.24
    return 0.10                 # down-trend: mostly cash, small core only


def target_weights(signals: list[Signal]) -> dict[str, float]:
    """Per-symbol target weights summing to at most the gross target.

    A baseline slice goes to every name (diversification is free variance
    reduction under gamma=10); the rest follows the trend scores.  Names
    in a clear down-trend get only a token slice so the bot is never
    fighting the tape with real size.
    """
    if not signals:
        return {}
    gross = gross_target(signals)
    total_score = sum(s.score for s in signals)
    weights: dict[str, float] = {}
    for sig in signals:
        base = 0.35 / len(signals)
        tilt = 0.65 * (sig.score / total_score) if total_score > 0 else 0.65 / len(signals)
        weight = gross * (base + tilt)
        if sig.momentum_fast < -0.006 and sig.momentum_slow < 0:
            weight = min(weight, 0.02)
        weights[sig.symbol] = min(weight, MAX_SYMBOL_WEIGHT)
    # Rescale if the per-symbol cap left us under-invested is fine; only
    # trim if rounding somehow pushed us over the gross cap.
    total = sum(weights.values())
    if total > MAX_GROSS_WEIGHT and total > 0:
        scale = MAX_GROSS_WEIGHT / total
        weights = {k: v * scale for k, v in weights.items()}
    return weights


def drawdown_scale(equity: float, peak_equity: float) -> float:
    """De-risk ladder: shrink gross exposure as drawdown deepens."""
    if peak_equity <= 0 or equity <= 0:
        return 0.0
    drawdown = 1.0 - equity / peak_equity
    if drawdown >= 0.05:
        return 0.0              # flat: protect the split, stop the bleed
    if drawdown >= 0.03:
        return 0.4
    if drawdown >= 0.018:
        return 0.7
    return 1.0


@dataclass(frozen=True)
class PlannedOrder:
    symbol: str
    side: str                   # "buy" or "sell"
    notional_usd: float         # always positive


def plan_orders(
    weights: dict[str, float],
    positions_usd: dict[str, float],
    equity: float,
    scale: float = 1.0,
    flatten: bool = False,
) -> list[PlannedOrder]:
    """Turn target weights into at most one tranche order per symbol.

    Orders are capped at TRANCHE_WEIGHT of equity (and never above the
    venue safety cap), drifts inside REBALANCE_BAND are ignored, and
    sells never exceed the held position.  With flatten=True every
    position is sold in tranche-sized pieces regardless of the band.
    """
    if equity <= 0:
        return []
    tranche_cap = min(TRANCHE_WEIGHT, ORDER_EQUITY_CAP) * equity
    orders: list[PlannedOrder] = []
    symbols = sorted(set(weights) | set(positions_usd))
    for symbol in symbols:
        held = max(0.0, positions_usd.get(symbol, 0.0))
        target = 0.0 if flatten else weights.get(symbol, 0.0) * scale * equity
        delta = target - held
        if not flatten and abs(delta) < REBALANCE_BAND * equity:
            continue
        if delta > 0:
            notional = min(delta, tranche_cap)
            if notional >= MIN_ORDER_USD:
                orders.append(PlannedOrder(symbol, "buy", round(notional, 2)))
        elif delta < 0 and held > 0:
            notional = min(-delta, tranche_cap, held)
            # A final dust remainder is sold whole rather than stranded.
            if held - notional < MIN_ORDER_USD:
                notional = held
            if notional >= 1.0:
                orders.append(PlannedOrder(symbol, "sell", round(notional, 2)))
    # Largest drift first, so a rate-limited cycle fixes the worst gap.
    orders.sort(key=lambda o: -o.notional_usd)
    return orders
