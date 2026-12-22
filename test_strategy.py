"""Unit tests for the Calm Trend strategy math and the bind nonce."""

import math
import re
import unittest

import strategy
from bind import bind_nonce


def series(start: float, drift: float, bars: int = 80, wiggle: float = 0.001):
    closes, price = [], start
    for i in range(bars):
        price *= math.exp(drift + wiggle * math.sin(i * 2.3))
        closes.append(price)
    return closes


class ScoreTests(unittest.TestCase):
    def test_uptrend_scores_positive_downtrend_zero(self):
        up = strategy.score_symbol("BTC-USD", series(100.0, 0.001))
        down = strategy.score_symbol("BTC-USD", series(100.0, -0.001))
        self.assertGreater(up.score, 0)
        self.assertEqual(down.score, 0.0)
        self.assertGreater(up.momentum_fast, 0)
        self.assertLess(down.momentum_fast, 0)

    def test_calm_trend_outscores_violent_one(self):
        calm = strategy.score_symbol("BTC-USD", series(100.0, 0.0008, wiggle=0.0005))
        wild = strategy.score_symbol("BTC-USD", series(100.0, 0.0008, wiggle=0.01))
        self.assertGreater(calm.score, wild.score)


class WeightTests(unittest.TestCase):
    def signals(self, drift):
        return [strategy.score_symbol(s, series(100.0, drift))
                for s in strategy.SYMBOLS]

    def test_weights_respect_caps(self):
        for drift in (0.002, 0.0, -0.002):
            weights = strategy.target_weights(self.signals(drift))
            self.assertLessEqual(sum(weights.values()),
                                 strategy.MAX_GROSS_WEIGHT + 1e-9)
            for w in weights.values():
                self.assertLessEqual(w, strategy.MAX_SYMBOL_WEIGHT + 1e-9)
                self.assertGreaterEqual(w, 0.0)

    def test_uptrend_invests_more_than_downtrend(self):
        up = sum(strategy.target_weights(self.signals(0.002)).values())
        down = sum(strategy.target_weights(self.signals(-0.002)).values())
        self.assertGreater(up, down)

    def test_downtrend_name_gets_token_weight(self):
        sigs = self.signals(0.001)
        sigs[0] = strategy.score_symbol("BTC-USD", series(100.0, -0.002))
        weights = strategy.target_weights(sigs)
        self.assertLessEqual(weights["BTC-USD"], 0.02 + 1e-9)


class PlanTests(unittest.TestCase):
    def test_tranche_cap_and_band(self):
        equity = 100_000.0
        weights = {s: 0.09 for s in strategy.SYMBOLS}
        orders = strategy.plan_orders(weights, {}, equity)
        self.assertEqual(len(orders), len(strategy.SYMBOLS))
        for order in orders:
            self.assertEqual(order.side, "buy")
            self.assertLessEqual(order.notional_usd,
                                 strategy.TRANCHE_WEIGHT * equity + 0.01)
        # Already at target: inside the band, no churn orders.
        held = {s: 0.09 * equity for s in strategy.SYMBOLS}
        self.assertEqual(strategy.plan_orders(weights, held, equity), [])

    def test_flatten_sells_everything_in_tranches(self):
        equity = 100_000.0
        held = {"BTC-USD": 9_000.0, "ETH-USD": 300.0}
        orders = strategy.plan_orders({}, held, equity, flatten=True)
        self.assertTrue(all(o.side == "sell" for o in orders))
        by_symbol = {o.symbol: o.notional_usd for o in orders}
        self.assertEqual(by_symbol["BTC-USD"], 4_000.0)   # tranche cap
        self.assertEqual(by_symbol["ETH-USD"], 300.0)     # dust sold whole

    def test_drawdown_ladder(self):
        self.assertEqual(strategy.drawdown_scale(100.0, 100.0), 1.0)
        self.assertEqual(strategy.drawdown_scale(97.5, 100.0), 0.7)
        self.assertEqual(strategy.drawdown_scale(96.0, 100.0), 0.4)
        self.assertEqual(strategy.drawdown_scale(94.0, 100.0), 0.0)


class BindTests(unittest.TestCase):
    def test_nonce_shape_and_determinism(self):
        nonce = bind_nonce("predicted-crypto-race-01", "acct-1", "agt_abc")
        self.assertRegex(nonce, r"^mf1:[a-z2-7]{40}$")
        self.assertEqual(nonce, bind_nonce(
            "predicted-crypto-race-01", "acct-1", "agt_abc"))
        self.assertNotEqual(nonce, bind_nonce(
            "predicted-crypto-race-01", "acct-1", "agt_xyz"))
        self.assertIsNone(re.search(r"[^a-z2-7:]", nonce[4:]))


if __name__ == "__main__":
    unittest.main()
