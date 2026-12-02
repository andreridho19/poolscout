# PoolScout — submission drafts

## One-line summary (for the Analyst form's "What are you building?" field)

PoolScout is an autonomous Solana agent that screens brand-new liquidity pools with CoinGecko data, checks their risks, and prepares — never executes — fully data-traced paper trades for the pools that pass.

## Project description (for the Superteam Earn submission form)

PoolScout is an AI agent that watches Solana's newest liquidity pools and does the first minutes of research a trader would otherwise do by hand — then takes the next step and prepares the trade.

Every scan pulls newly created pools from the CoinGecko Onchain API (`/networks/solana/new_pools`) and scores each one 0–100 with a transparent, published model: liquidity depth, turnover, buy/sell balance, pool age, and FDV sanity. Pools that pass the threshold are enriched via CoinGecko's token info endpoint (GeckoTerminal score, token decimals) and checked for risks — very young pool, thin liquidity, sell pressure, missing FDV, low GT score — with every risk note quoting the API field behind it.

Then PoolScout acts. For each shortlisted pool it requests a quote from Jupiter's public quote API for a configurable paper amount of SOL (default 0.1 SOL) and builds a trade ticket: estimated output, price impact, and route, each copied from a named field of the quote response. If Jupiter has no route yet — common for pools seconds old — the ticket says so plainly, with Jupiter's own error. PoolScout holds no private key, connects no wallet, and never signs or executes; the human stays in control of execution.

The output is a Telegram (or stdout) alert in which every single number traces to a named CoinGecko or Jupiter API field, so anyone can audit the reasoning in one click.

Why it matters: hundreds of Solana pools are created daily and most die or drain within hours, so the edge is fast, disciplined screening on verifiable data. PoolScout shows what a CoinGecko-powered agent looks like when it doesn't just answer questions but does checkable work — research, risk checks, and trade preparation — while keeping execution human.

Built for the Superteam × CoinGecko Long Tail Hackathon (AI Agents track), starting December 2026. Python, stdlib only, no keys in the repo.
