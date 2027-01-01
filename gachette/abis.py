"""ABI minimales (seulement les fonctions utilisées) et artefact du simulateur."""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources


def _fn(nom, entrees, sorties=(), mut="nonpayable"):
    return {
        "type": "function",
        "name": nom,
        "stateMutability": mut,
        "inputs": [{"name": n, "type": t} for n, t in entrees],
        "outputs": [{"name": "", "type": t} for t in sorties],
    }


ROUTEUR = [
    _fn("factory", [], ["address"], "view"),
    _fn("WETH", [], ["address"], "view"),
    _fn("getAmountsOut", [("amountIn", "uint256"), ("path", "address[]")], ["uint256[]"], "view"),
    _fn(
        "swapExactETHForTokensSupportingFeeOnTransferTokens",
        [("amountOutMin", "uint256"), ("path", "address[]"), ("to", "address"), ("deadline", "uint256")],
        mut="payable",
    ),
    _fn(
        "swapExactTokensForETHSupportingFeeOnTransferTokens",
        [
            ("amountIn", "uint256"),
            ("amountOutMin", "uint256"),
            ("path", "address[]"),
            ("to", "address"),
            ("deadline", "uint256"),
        ],
    ),
]

USINE = [
    _fn("getPair", [("tokenA", "address"), ("tokenB", "address")], ["address"], "view"),
    {
        "type": "event",
        "name": "PairCreated",
        "anonymous": False,
        "inputs": [
            {"name": "token0", "type": "address", "indexed": True},
            {"name": "token1", "type": "address", "indexed": True},
            {"name": "pair", "type": "address", "indexed": False},
            {"name": "", "type": "uint256", "indexed": False},
        ],
    },
]

PAIRE = [
    _fn("token0", [], ["address"], "view"),
    _fn("token1", [], ["address"], "view"),
    {
        "type": "function",
        "name": "getReserves",
        "stateMutability": "view",
        "inputs": [],
        "outputs": [
            {"name": "reserve0", "type": "uint112"},
            {"name": "reserve1", "type": "uint112"},
            {"name": "blockTimestampLast", "type": "uint32"},
        ],
    },
]

ERC20 = [
    _fn("name", [], ["string"], "view"),
    _fn("symbol", [], ["string"], "view"),
    _fn("decimals", [], ["uint8"], "view"),
    _fn("balanceOf", [("owner", "address")], ["uint256"], "view"),
    _fn("allowance", [("owner", "address"), ("spender", "address")], ["uint256"], "view"),
    _fn("approve", [("spender", "address"), ("amount", "uint256")], ["bool"]),
    {
        "type": "event",
        "name": "Transfer",
        "anonymous": False,
        "inputs": [
            {"name": "from", "type": "address", "indexed": True},
            {"name": "to", "type": "address", "indexed": True},
            {"name": "value", "type": "uint256", "indexed": False},
        ],
    },
]

WBNB = ERC20 + [
    {
        "type": "event",
        "name": "Withdrawal",
        "anonymous": False,
        "inputs": [
            {"name": "src", "type": "address", "indexed": True},
            {"name": "wad", "type": "uint256", "indexed": False},
        ],
    },
]


@lru_cache(maxsize=1)
def simulateur() -> dict:
    """ABI + bytecode déployé du contrat Simulateur (compilé depuis contracts/Simulateur.sol)."""
    texte = resources.files("gachette").joinpath("artefacts/simulateur.json").read_text("utf-8")
    return json.loads(texte)
