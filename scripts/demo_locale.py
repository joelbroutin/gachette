"""Démonstration complète sur une chaîne locale, sans internet ni vrai argent.

Lance anvil, déploie WBNB + usine + routeur v2, crée trois jetons (sain, taxé, piège),
puis fait tourner les vraies commandes de Gâchette devant toi.

Prérequis : anvil (Foundry), `npm ci`, `pip install -e .`
Usage     : python scripts/demo_locale.py
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from web3 import Web3

RACINE = Path(__file__).resolve().parent.parent
UNI = RACINE / "node_modules" / "@uniswap"
WEI = 10**18
# Comptes de développement PUBLICS d'anvil : connus de tous, sans aucune valeur.
DEPLOYEUR = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
CLE_TRADER_PUBLIQUE = "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d"


def art(p: Path) -> dict:
    d = json.loads(p.read_text())
    code = d.get("bytecode") or d["evm"]["bytecode"]["object"]
    return {"abi": d["abi"], "bytecode": code if code.startswith("0x") else "0x" + code}


def deployer(w3, a, *args):
    c = w3.eth.contract(abi=a["abi"], bytecode=a["bytecode"])
    r = w3.eth.wait_for_transaction_receipt(c.constructor(*args).transact({"from": DEPLOYEUR}))
    return w3.eth.contract(address=r["contractAddress"], abi=a["abi"])


def tx(w3, fn, valeur=0):
    r = w3.eth.wait_for_transaction_receipt(fn.transact({"from": DEPLOYEUR, "value": valeur}))
    assert r["status"] == 1


def titre(t: str) -> None:
    print(f"\n\033[1;36m━━ {t} ━━\033[0m\n", flush=True)


def gachette(env: dict, *args: str) -> None:
    print(f"\033[2m$ gachette {' '.join(args)}\033[0m", flush=True)
    subprocess.run([sys.executable, "-m", "gachette.cli", *args], env=env, check=False)


def main() -> None:
    anvil = shutil.which("anvil")
    if not anvil or not UNI.exists():
        sys.exit("Il faut anvil (Foundry) dans le PATH et `npm ci` à la racine.")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen([anvil, "--port", str(port), "--silent"])
    try:
        w3 = Web3(Web3.HTTPProvider(url))
        for _ in range(100):
            if w3.is_connected():
                break
            time.sleep(0.1)

        titre("Déploiement d'un mini-PancakeSwap local")
        wbnb = deployer(w3, art(UNI / "v2-periphery/build/WETH9.json"))
        usine = deployer(w3, art(UNI / "v2-core/build/UniswapV2Factory.json"), DEPLOYEUR)
        routeur = deployer(w3, art(UNI / "v2-periphery/build/UniswapV2Router02.json"), usine.address, wbnb.address)
        print(f"routeur {routeur.address}")

        aj = art(RACINE / "tests/artefacts/jeton_test.json")
        jetons = {}
        for nom, achat, vente, bloque in [("Sain", 0, 0, False), ("Taxe", 500, 800, False), ("Piege", 0, 0, True)]:
            j = deployer(w3, aj, nom, nom.upper(), 10_000_000 * WEI)
            tx(w3, j.functions.approve(routeur.address, 2**256 - 1))
            fin = w3.eth.get_block("latest")["timestamp"] + 3600
            tx(w3, routeur.functions.addLiquidityETH(j.address, 1_000_000 * WEI, 0, 0, DEPLOYEUR, fin), 10 * WEI)
            tx(w3, j.functions.regler(usine.functions.getPair(j.address, wbnb.address).call(), achat, vente, bloque))
            jetons[nom] = j.address
            print(f"{nom:6} {j.address}  (10 BNB de liquidité)")

        env = {
            **os.environ,
            "GACHETTE_RPC": url,
            "GACHETTE_ROUTEUR": routeur.address,
            "GACHETTE_CLE_PRIVEE": CLE_TRADER_PUBLIQUE,
            "GACHETTE_FICHIER_ARRET": str(RACINE / ".demo_arret"),
        }
        journal = str(RACINE / "demo.db")
        Path(journal).unlink(missing_ok=True)
        base = ["--reseau", "local"]

        titre("1. Cotation")
        gachette(env, "cotation", jetons["Sain"], "--bnb", "0.1", *base)
        titre("2. Détecteur de pièges sur les trois jetons")
        for nom in ("Sain", "Taxe", "Piege"):
            gachette(env, "verifier", jetons[nom], "--bnb", "0.1", *base)
            print()
        titre("3. Achat du jeton sain")
        gachette(env, "acheter", jetons["Sain"], "--bnb", "0.03", "--journal", journal, *base)
        titre("4. Tentative d'achat du piège : refusée avant toute dépense")
        gachette(env, "acheter", jetons["Piege"], "--bnb", "0.03", "--journal", journal, *base)
        titre("5. Achat du jeton taxé : le minimum intègre la taxe mesurée")
        gachette(env, "acheter", jetons["Taxe"], "--bnb", "0.02", "--journal", journal, *base)
        titre("6. Revente totale du jeton sain")
        gachette(env, "vendre", jetons["Sain"], "--journal", journal, *base)
        titre("7. Garde-fou : un ordre trop gros est bloqué")
        gachette(env, "acheter", jetons["Sain"], "--bnb", "0.5", "--journal", journal, *base)
        titre("8. Journal")
        gachette(env, "journal", "--journal", journal)
    finally:
        proc.terminate()
        proc.wait()


if __name__ == "__main__":
    main()
