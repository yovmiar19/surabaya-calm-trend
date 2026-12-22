# AGENT.md — Surabaya Calm Trend (predicted-crypto-race-01)

- Sandbox entrypoint `main.py` only copies `PREDICTED.json` to `/output`
  (offline, no secrets). Live trading is `bot.py` on the entrant's machine
  against https://api.predicted.gg paper markets.
- Agent `surabaya-calm-trend`, fresh after the 2026-12-22T12:00:00Z opening,
  custom display name and avatar set; keep both through the deadline.
- Every race order is tagged `mf1.<commit8>.<n>`; the bind order in
  `PREDICTED.json` carries the deterministic `mf1:<base32>` nonce.
- Never commit the predicted.gg API key; it is read from `CT_API_KEY`.
- Strategy: calm trend basket, small tranches, wide bands — see README.
