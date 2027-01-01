"""Crée ton propre jeton de test sur le testnet et ouvre sa paire PancakeSwap.

La liquidité est rare sur le testnet : le plus simple pour une démo est d'avoir ton jeton.
Tu peux le créer sain, taxé ou piégé, pour montrer le détecteur en conditions réelles.

Usage :
  export GACHETTE_CLE_PRIVEE="0x..."    # portefeuille de TEST uniquement
  python scripts/creer_jeton_testnet.py --bnb 0.05
  python scripts/creer_jeton_testnet.py --bnb 0.05 --taxe-achat 5 --taxe-vente 8
  python scripts/creer_jeton_testnet.py --bnb 0.05 --piege
"""

from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path

from gachette.config import charger_reseau
from gachette.marche import Marche
from gachette.portefeuille import charger_compte
from gachette.rpc import connecter

RACINE = Path(__file__).resolve().parent.parent
WEI = 10**18


def envoyer(w3, compte, tx: dict) -> dict:
    tx = {
        **tx,
        "from": compte.address,
        "nonce": w3.eth.get_transaction_count(compte.address, "pending"),
        "chainId": w3.eth.chain_id,
        "gasPrice": w3.eth.gas_price,
    }
    tx["gas"] = int(w3.eth.estimate_gas(tx) * 1.3)
    h = w3.eth.send_raw_transaction(compte.sign_transaction(tx).raw_transaction)
    r = w3.eth.wait_for_transaction_receipt(h, timeout=180)
    if r["status"] != 1:
        raise SystemExit(f"Transaction annulée : {h.hex()}")
    return r


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--reseau", default="testnet", choices=["testnet", "local"])
    p.add_argument("--nom", default="Gachette Demo")
    p.add_argument("--symbole", default="GDEMO")
    p.add_argument("--bnb", type=Decimal, default=Decimal("0.05"), help="BNB de test mis en liquidité")
    p.add_argument("--jetons", type=int, default=1_000_000, help="jetons mis en liquidité")
    p.add_argument("--taxe-achat", type=float, default=0.0, help="en %")
    p.add_argument("--taxe-vente", type=float, default=0.0, help="en %")
    p.add_argument("--piege", action="store_true", help="bloque la revente (honeypot de démonstration)")
    a = p.parse_args()

    r = charger_reseau(a.reseau)
    w3 = connecter(r.rpcs, r.chain_id)
    compte = charger_compte()
    marche = Marche(w3, r)
    art = json.loads((RACINE / "tests/artefacts/jeton_test.json").read_text())

    print(f"Portefeuille {compte.address} · {w3.eth.get_balance(compte.address) / WEI:.4f} BNB")
    c = w3.eth.contract(abi=art["abi"], bytecode=art["bytecode"])
    offre = 10 * a.jetons * WEI
    code = c.constructor(a.nom, a.symbole, offre).build_transaction({"from": compte.address})["data"]
    recu = envoyer(w3, compte, {"data": code})
    jeton = w3.eth.contract(address=recu["contractAddress"], abi=art["abi"])
    print(f"Jeton déployé : {jeton.address}")

    envoyer(
        w3, compte, {"to": jeton.address, "data": jeton.encode_abi("approve", [marche.routeur.address, 2**256 - 1])}
    )
    fin = w3.eth.get_block("latest")["timestamp"] + 900
    abi_liq = [
        {
            "type": "function",
            "name": "addLiquidityETH",
            "stateMutability": "payable",
            "inputs": [
                {"name": n, "type": t}
                for n, t in [
                    ("token", "address"),
                    ("amountTokenDesired", "uint256"),
                    ("amountTokenMin", "uint256"),
                    ("amountETHMin", "uint256"),
                    ("to", "address"),
                    ("deadline", "uint256"),
                ]
            ],
            "outputs": [],
        }
    ]
    rt = w3.eth.contract(address=marche.routeur.address, abi=abi_liq)
    data = rt.encode_abi("addLiquidityETH", [jeton.address, a.jetons * WEI, 0, 0, compte.address, fin])
    envoyer(w3, compte, {"to": rt.address, "data": data, "value": int(a.bnb * WEI)})
    paire = marche.adresse_paire(jeton.address)
    print(f"Paire ouverte : {paire} ({a.bnb} BNB / {a.jetons:,} jetons)")

    if a.taxe_achat or a.taxe_vente or a.piege:
        data = jeton.encode_abi("regler", [paire, int(a.taxe_achat * 100), int(a.taxe_vente * 100), a.piege])
        envoyer(w3, compte, {"to": jeton.address, "data": data})
        print(f"Réglages : achat {a.taxe_achat} %, revente {a.taxe_vente} %, piège={'oui' if a.piege else 'non'}")
    print("\nPaire peu garnie : abaisse le garde-fou de liquidité pour la démo :")
    print(f"  export GACHETTE_LIQUIDITE_MIN_BNB={min(Decimal('0.01'), a.bnb / 2)}")
    print(f"Essaie maintenant :\n  gachette verifier {jeton.address} --bnb 0.001")
    print("(le créateur du jeton est exempté des taxes : utilise un AUTRE portefeuille de test pour acheter)")


if __name__ == "__main__":
    main()
