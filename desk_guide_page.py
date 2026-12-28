"""Plain-words guide to the numbers on the builder."""

import streamlit as st

st.title("How to read it")
st.markdown("""
**What this is.** A desk for planning option selling: you pick the options to sell (and buy as protection), and it
shows what the trade can make or lose, the margin your broker would block, and how it behaves as the price, time
and volatility change. Save a plan as a **paper position** to follow it without real money. It never places orders.

**Futures strategy builder.** Estimate Dhan's margin for a bought or sold futures contract plus a bought option
hedge. Enter the futures price if the live LTP cannot be read; the option's live LTP is filled from the option chain.

| Term | Meaning |
|---|---|
| **Premium received** | Cash you collect when the trade opens (sold options minus bought ones). It's the most a credit trade can make. |
| **Max profit / Max loss** | The best and worst result if held to expiry. *Unlimited* means no cap: a naked sold option can lose without limit. |
| **Breakeven** | The price at expiry where the trade makes ₹0. Between the breakevens a strangle or condor is in profit. |
| **Chance of profit** | How likely the price ends where the trade makes money at expiry, using the volatility the market itself is pricing (ATM IV). It ignores exits before expiry. |
| **Margin needed** | What Dhan would block for **all the legs together** (SPAN + exposure). Bought hedges cut it a lot. |
| **Margin benefit** | How much less margin the whole trade needs than each sold leg on its own: bought hedges, and a call and put sold together, both cut it. |
| **Max return on margin** | Max profit ÷ margin: the best case for the money tied up. |
| **Delta** | ₹ gained or lost for a ₹1 move up in the price, right now. Near 0 = no view on direction. |
| **Theta** | ₹ earned each day from time passing, if nothing else changes. Sellers want it positive. |
| **Vega** | ₹ gained or lost if volatility (IV) rises 1 point. Sellers lose when IV jumps (news, events). |
| **Gamma** | How fast delta changes as the price moves. Sellers have negative gamma: a big move hurts faster and faster. |
| **IV** | Implied volatility: how much movement the option prices expect, in % a year. High IV = rich premiums, but for a reason. |

**The chart.** Blue: P&L at expiry for each possible price. Orange dotted: P&L if you closed *before* expiry
(move the *days* slider to see it age, and the *IV* slider for a volatility jump). Green area: profit, red: loss.

**Ready-made strategies.** *Iron condor* and *credit spreads* have a capped loss and small margin. *Strangle* and
*straddle* collect more but have unlimited risk and need large margin.

**Limits.** Prices are Dhan's live bid / ask (blank Price = bid when selling, ask when buying). Brokerage and taxes
aren't included (roughly ₹50–150 per lot round trip). The chance of profit is a model, not a promise: real markets
have more big moves than it assumes.
""")
