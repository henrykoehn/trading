# Open-question defaults (to review later)

The original spec left 10 questions open. These are the answers currently in use.
Revisit any of them; each lists where it lives in code (or which phase will use it).

| # | Question | Current default | Where |
|---|---|---|---|
| 1 | ATR timeframe | **Daily** bars, simple average of the last 5 completed days' true range, used for the entry buffer and both exits. ⚠️ With daily ATR the 4× trailing and 10× emergency exits will almost never fire. The Phase 2 backtest should measure this. | `indicators.atr` |
| 2 | Check times | 10:00, 10:10, … 14:00 **inclusive** (25 checks) | `signals.check_times` |
| 3 | Noise band | Absolute % distance from the day's 09:30 open, using 1-minute closes, keyed by minute of day. Days missing a minute are left out of that minute's average. | `indicators.noise_sigma` |
| 4 | VWAP | Resets at 09:30 each day, typical price (H+L+C)/3, regular session only | `indicators.vwap_series` |
| 5 | Entry price | QQQ price **at the option fill**; the signal-bar close is logged too | Phase 2/4 |
| 6 | Expiry | Trading days; nearest expiry that is 1–3 trading days out (no 0DTE) | Phase 4 |
| 7 | Unfilled entry | Wait 60 s, reprice toward the ask twice, then cancel. A cancel does **not** use up the day's one trade. | Phase 4 |
| 8 | Exit orders | Limit at mid. After 30 s, cross the spread. Market order at 15:50 as a last resort. | Phase 4 |
| 9 | Setup | Python + Alpaca, **paper trading only** | Phases 3–5 |
| 10 | Edge cases | Skip half days. Skip a check if its bar is missing. On restart, recover the open position from the broker plus a state file. Time exit also fires if 15:45 was missed. | `signals.entry_signal_at`, `signals.evaluate_exit`, Phase 5 |

## Backtest findings to weigh when reviewing (Phase 2, Nov 2024 – Oct 2026)

- **Q1 confirmed:** with daily ATR (~$9.93), **all 167 trades exited at 15:45**. No trade ever got close to the 4× trailing activation (best was 2.25×) or the −10× emergency stop (worst was −1.14×). As written, the strategy is effectively "enter on breakout, exit at 15:45, with no stop loss."
- Half days are detected with Alpaca's market calendar and skipped.
- **Options (Phase 2b, real Alpaca option prices, 1 contract):** +$2,673 over 167 trades, 40% win rate, median trade −$41, max drawdown $2,423. One day (2025-04-09) made +$2,207. **Without the 3 best trades: −$1,562.** The edge depends on rare huge trend days.
- Option fills use trade prices (no historical bid/ask), with $0.01/share/side slippage by default (`--slippage`).

## Other interpretation choices made in Phase 1

- **Bar timestamps = bar start** (Alpaca convention). "The 1-minute close at 10:00" is the bar 09:59–10:00.
- **Opening range** = high/low of the 15 bars 09:30–09:45 (bar highs and lows, not just closes).
- **Strict inequalities** for entry (`>` / `<`). Exactly touching a threshold is not a signal.
- **`best_move` starts at 0** at entry and includes the current bar's close.
- **Exit priority** when several fire at once: emergency stop → trailing → time.
