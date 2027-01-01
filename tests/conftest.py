"""Chaîne locale complète pour les tests : anvil + WBNB + usine + routeur v2 + jetons réglables.

Prérequis :
  - anvil (Foundry) dans le PATH ;
  - `npm ci` à la racine (contrats Uniswap v2 compilés, utilisés seulement pour les tests).
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import pytest
from eth_account import Account
from web3 import Web3

from gachette.config import RESEAUX, Limites
from gachette.execution import Envoyeur, Executeur
from gachette.garde import Garde
from gachette.journal import Journal
from gachette.marche import Marche
from gachette.rpc import connecter

RACINE = Path(__file__).resolve().parent.parent
MODULES = RACINE / "node_modules" / "@uniswap"
WEI = 10**18

# Comptes de développement publics d'anvil (connus de tous, sans aucune valeur).
CLE_DEPLOYEUR = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
CLE_TRADER = "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d"
CLE_BALEINE = "0x5de4111afa1a4b94908f83103eb1f1706367c2e68ca870fc3fb9a804cdab365a"


def _artefact(chemin: Path) -> dict:
    d = json.loads(chemin.read_text())
    code = d.get("bytecode") or d["evm"]["bytecode"]["object"]
    if not code.startswith("0x"):
        code = "0x" + code
    return {"abi": d["abi"], "bytecode": code}


def _port_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _anvil() -> str:
    chemin = shutil.which("anvil") or os.environ.get("ANVIL")
    if not chemin:
        pytest.skip("anvil introuvable (installe Foundry)")
    return chemin


class Chaine:
    def __init__(self, url: str, w3: Web3) -> None:
        self.url = url
        self.w3 = w3
        self.deployeur = Account.from_key(CLE_DEPLOYEUR)
        self.trader = Account.from_key(CLE_TRADER)
        self.baleine = Account.from_key(CLE_BALEINE)

    def rpc(self, methode: str, *params):
        return self.w3.provider.make_request(methode, list(params))

    def deployer(self, art: dict, *args, depuis: str | None = None):
        c = self.w3.eth.contract(abi=art["abi"], bytecode=art["bytecode"])
        h = c.constructor(*args).transact({"from": depuis or self.deployeur.address})
        r = self.w3.eth.wait_for_transaction_receipt(h)
        assert r["status"] == 1
        return self.w3.eth.contract(address=r["contractAddress"], abi=art["abi"])

    def transact(self, fn, depuis: str | None = None, valeur: int = 0):
        h = fn.transact({"from": depuis or self.deployeur.address, "value": valeur})
        r = self.w3.eth.wait_for_transaction_receipt(h)
        assert r["status"] == 1, "transaction de préparation annulée"
        return r


@pytest.fixture(scope="session")
def chaine():
    if not (MODULES / "v2-core" / "build" / "UniswapV2Factory.json").exists():
        pytest.skip("contrats Uniswap v2 absents : lance `npm ci` à la racine")
    port = _port_libre()
    proc = subprocess.Popen(
        [_anvil(), "--port", str(port), "--chain-id", "31337", "--silent", "--gas-limit", "60000000"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                w3 = connecter([url], 31337)
                break
            except Exception:
                time.sleep(0.1)
        else:
            raise RuntimeError("anvil ne démarre pas")
        c = Chaine(url, w3)
        wbnb = c.deployer(_artefact(MODULES / "v2-periphery/build/WETH9.json"))
        usine = c.deployer(_artefact(MODULES / "v2-core/build/UniswapV2Factory.json"), c.deployeur.address)
        routeur = c.deployer(
            _artefact(MODULES / "v2-periphery/build/UniswapV2Router02.json"), usine.address, wbnb.address
        )
        c.wbnb, c.usine, c.routeur = wbnb, usine, routeur
        c.art_jeton = _artefact(RACINE / "tests/artefacts/jeton_test.json")
        yield c
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture
def creer_jeton(chaine):
    """Fabrique un jeton, ajoute la liquidité demandée, puis active taxes ou piège."""

    def _creer(
        nom="Test",
        liquidite_bnb=10.0,
        liquidite_jetons=1_000_000,
        achat_bps=0,
        vente_bps=0,
        bloque=False,
        avec_liquidite=True,
    ):
        offre = 10_000_000 * WEI
        j = chaine.deployer(chaine.art_jeton, nom, nom[:4].upper(), offre)
        if avec_liquidite:
            ajouter_liquidite(chaine, j, liquidite_bnb, liquidite_jetons)
            paire = chaine.usine.functions.getPair(j.address, chaine.wbnb.address).call()
            chaine.transact(j.functions.regler(paire, achat_bps, vente_bps, bloque))
        return j

    return _creer


def ajouter_liquidite(chaine, jeton, bnb: float, jetons: float) -> None:
    q = int(jetons * WEI)
    chaine.transact(jeton.functions.approve(chaine.routeur.address, 2**256 - 1))
    fin = chaine.w3.eth.get_block("latest")["timestamp"] + 3600
    chaine.transact(
        chaine.routeur.functions.addLiquidityETH(jeton.address, q, 0, 0, chaine.deployeur.address, fin),
        valeur=int(bnb * WEI),
    )


@pytest.fixture
def reseau(chaine):
    return replace(RESEAUX["local"], rpcs=(chaine.url,), routeur=chaine.routeur.address)


@pytest.fixture
def limites(tmp_path):
    return Limites(
        max_bnb_par_ordre=1.0,
        plafond_jour_bnb=3.0,
        slippage_bps=50,
        impact_max_bps=1000,
        taxe_max_bps=1000,
        liquidite_min_bnb=1.0,
        echeance_s=120,
        fichier_arret=tmp_path / "ARRET",
    )


@pytest.fixture
def executeur(chaine, reseau, limites, tmp_path):
    journal = Journal(tmp_path / "journal.db")
    marche = Marche(chaine.w3, reseau)
    garde = Garde(limites, reseau, journal)
    envoyeur = Envoyeur(chaine.w3, reseau, chaine.trader, attente_s=5, sondage_s=0.1)
    ex = Executeur(chaine.w3, reseau, chaine.trader, marche, garde, journal, envoyeur)
    yield ex
    journal.fermer()
