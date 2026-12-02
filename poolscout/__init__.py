"""PoolScout — a Solana new-pool screening agent built on CoinGecko data.

PoolScout polls the CoinGecko Onchain API (GeckoTerminal) for newly created
pools on Solana, scores each pool with a transparent, documented model, and
sends plain-language reasoning alerts for the pools that pass a threshold.
For every shortlisted pool it also prepares a paper trade ticket from a
Jupiter quote — preparation only: PoolScout holds no private key, connects
no wallet, and never signs or executes a transaction. Every number in every
alert is copied from a CoinGecko or Jupiter API response field — the agent
never invents figures.
"""

__version__ = "0.2.0"
