# Costs and benchmarks

## List prices (Claude API, per million tokens)

| Model | Input / output | Cache read | API default effort | Fast mode |
|---|---|---|---|---|
| Haiku 5.5 | $0.10 / $0.50 (prompt ≤100K); $0.50 / $2.50 above | $0.01 (≤100K), $0.05 above | medium | no |
| Sonnet 5.6 | $2 / $10 | $0.10 | medium | no |
| Opus 5.6 | $4 / $20 | $0.20 | medium | no (Opus 5.5 has it) |
| Fable 5.2 | $8 / $40 | $0.20 | high (medium in Claude Code) | yes |

Sonnet 5.5 and Opus 5.5 cost the same as their 5.6 successors. All: 1M-token
context, 128K max output. `/effort` shows your current level.

## Artificial Analysis, 2026-12-23 (per index task)

Intelligence Index v5.1, Terminal-Bench 4.1. Do not compare with older copies of
this table: the index version changed and Haiku's cost per task rose with it.

| Variant | Intelligence | Terminal-Bench | Tool workflows | Hallucination | $ / task | s / task | Output tok/s | First token (s) |
|---|---|---|---|---|---|---|---|---|
| haiku-5.5 low | 17.2 | 0.126 | 0.260 | 0.405 | 0.18 | 175 | 228 | 4.8 |
| haiku-5.5 medium | 22.1 | 0.152 | 0.282 | 0.404 | 0.46 | 307 | 229 | 9.4 |
| haiku-5.5 high | 26.3 | 0.227 | 0.337 | 0.389 | 0.84 | 481 | 228 | 17.8 |
| sonnet-5.6 low | 45.9 | 0.460 | 0.736 | 0.417 | 0.56 | 158 | 156 | 6.4 |
| sonnet-5.6 medium | 49.1 | 0.520 | 0.741 | 0.427 | 0.74 | 205 | 156 | 8.7 |
| sonnet-5.6 high | 54.2 | 0.571 | 0.790 | 0.392 | 1.43 | 351 | 162 | 16.3 |
| sonnet-5.6 xhigh | 57.4 | 0.616 | 0.800 | 0.389 | 2.83 | 611 | 164 | 39.0 |
| opus-5.6 low | 58.7 | 0.646 | 0.794 | 0.363 | 1.44 | 253 | 122 | 8.2 |
| opus-5.6 medium | 58.9 | 0.662 | 0.821 | 0.352 | 1.62 | 273 | 126 | 9.4 |
| opus-5.6 high | 61.2 | 0.677 | 0.837 | 0.347 | 2.20 | 345 | 130 | 14.8 |
| opus-5.6 xhigh | 62.0 | 0.687 | 0.857 | 0.361 | 3.48 | 525 | 130 | 23.7 |
| opus-5.6 max | 64.8 | 0.732 | 0.918 | 0.310 | 11.56 | 1542 | 129 | 124.5 |
| fable-5.2 low | 50.6 | 0.545 | 0.643 | 0.564 | 3.74 | 420 | 109 | 10.4 |
| fable-5.2 medium | 53.5 | 0.545 | 0.634 | 0.585 | 4.61 | 515 | 107 | 11.8 |
| fable-5.2 high | 58.1 | 0.601 | 0.686 | 0.580 | 11.00 | 1125 | 108 | 23.7 |
| opus-5.5 medium | 44.7 | 0.530 | 0.529 | 0.669 | 2.91 | 477 | 112 | 13.3 |
| opus-5.5 xhigh | 53.6 | 0.596 | 0.604 | 0.650 | 7.40 | 1108 | 113 | 67.1 |
| sonnet-5.5 high | 37.7 | 0.439 | 0.496 | 0.636 | 1.98 | 518 | 141 | 10.7 |

Tool workflows = AutomationBench. Time per task is driven by tokens spent, not
output speed. The other rows are in `routing/routing.json`; the 5.5 rows stay
there so `usage.py` can price older logs.

Reading the table:
- `implementer` / `reviewer-lite` run Sonnet medium, the cheapest over the
  Standard floor (Terminal-Bench >= 0.50): 0.520 at $0.74 vs Sonnet high 0.571
  at $1.43. Sonnet low (0.460) is below it.
- `implementer-hard` / `reviewer` run Opus medium, the cheapest over the Hard
  floor (>= 0.65): 0.662 at $1.62. Opus low (0.646) is just below it.
- `architect` / `researcher` run Opus high, the cheapest over the Architecture
  floor (Intelligence Index >= 60): 61.2 at $2.20 and 345 s. Opus medium
  (58.9) and every Fable effort up to xhigh (59.0) are below it.
- Critical floor (Terminal-Bench >= 0.67): Opus high 0.677 at $2.20. Opus xhigh
  adds 0.01 for 1.6x the cost, so it is the next step, not the first pick;
  Critical and Hardware reviews still start there. Nothing here measures review
  quality by effort level.
- No Fable implementation step: Fable high scores below Opus xhigh (0.601 vs
  0.687) at 3x the cost. Reviews still end on it, as a different model may find
  what Opus missed.
- Neighboring Opus efforts differ by 0.01-0.02 on Terminal-Bench, while one
  score's standard error is roughly 0.03-0.06 (66 tasks, 3 runs each; our
  estimate). Treat floors and picks that close as a judgment call.
- `reader` (Sonnet low) vs Haiku high: −67% time, −33% cost per index task,
  hallucination 0.417 vs 0.389. On short texts Haiku's list price is lower, so
  the bill per read can rise.
- `writer` stays on Sonnet high: GDPval (office work) 1712 vs 1612 at medium.
- The floors are a judgment call: set just under the variant that clearly beats
  the previous generation's pick, not a published threshold.

Fable 5.1 is dominated at every effort by Fable 5.2 or Opus 5.5; do not use it.

## From claude.dev, "Which Claude model should you build with?" (2026-11-09)

- SWE-bench Pro, Opus 5.5 relative to high: medium −2.5 points at ~70% cost; low
  −8 points at ~1/3 cost; xhigh +1.4 points at 2.5x cost.
- FrontierCode 2.0: Fable 5.2 high 45.3% vs Opus 5.5 max 45.5%, at about half
  the cost per task.
- Terminal-Bench 3.0: Fable 5.1 max 58.0% vs Opus 5.5 high 58.9% with half the
  tokens.
- Opus 5.5 lead + up to 25 Sonnet 5.5 workers over ~22M tokens of code: about
  one third cheaper than Opus alone, same score. Only for work larger than one
  context window.

## Context and cache

- Every turn resends the context; on long runs most input bills as cache reads.
- Opus cache read: ~$0.03 per turn at 150K context, ~$0.004 at 20K.
- Fable and Opus cache reads cost the same, so on cache-heavy runs the gap is
  only uncached input and output (Fable 2x).
- Haiku over 100K prompt costs 5x; on long prompts compare Haiku and Sonnet by
  cost per finished task, not list price.
- The hardest few tasks carry most of the spend (one 20-problem benchmark: 2
  problems = 43%). Price the hard tail, not the average.
