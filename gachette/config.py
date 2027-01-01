"""Réseaux connus et réglages de risque.

Seule l'adresse du routeur est configurée : l'usine (factory) et le WBNB sont lus
directement sur la chaîne via ``router.factory()`` et ``router.WETH()``. On évite
ainsi toute adresse recopiée à la main qui serait fausse.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path


@dataclass(frozen=True)
class Reseau:
    nom: str
    chain_id: int
    rpcs: tuple[str, ...]
    routeur: str
    explorateur: str = ""
    gaz_min_gwei: float = 0.0  # plancher de prix du gaz accepté par le réseau
    gaz_max_gwei: float = 20.0  # au-delà, Gâchette refuse d'envoyer
    reel: bool = False  # True = vrai argent : garde-fous renforcés
    frais_bps: int = 25  # frais de la paire : 0,25 % sur PancakeSwap v2

    def lien_tx(self, tx_hash: str) -> str:
        return f"{self.explorateur}/tx/{tx_hash}" if self.explorateur else tx_hash


RESEAUX: dict[str, Reseau] = {
    "testnet": Reseau(
        nom="testnet",
        chain_id=97,
        rpcs=(
            "https://data-seed-prebsc-1-s1.bnbchain.org:8545",
            "https://data-seed-prebsc-2-s1.bnbchain.org:8545",
            "https://bsc-testnet-rpc.publicnode.com",
        ),
        routeur="0xD99D1c33F9fC3444f8101754aBC46c52416550D1",
        explorateur="https://testnet.bscscan.com",
        gaz_max_gwei=50.0,
    ),
    "mainnet": Reseau(
        nom="mainnet",
        chain_id=56,
        rpcs=(
            "https://bsc-dataseed.bnbchain.org",
            "https://bsc-rpc.publicnode.com",
        ),
        routeur="0x10ED43C718714eb63d5aA57B78B54704E256024E",
        explorateur="https://bscscan.com",
        gaz_max_gwei=5.0,
        reel=True,
    ),
    "local": Reseau(
        nom="local",
        chain_id=31337,
        rpcs=("http://127.0.0.1:8545",),
        routeur="",  # fourni par GACHETTE_ROUTEUR après déploiement local
        gaz_max_gwei=1000.0,
        frais_bps=30,  # la chaîne locale utilise les contrats Uniswap v2 d'origine (0,3 %)
    ),
}


@dataclass(frozen=True)
class Limites:
    """Garde-fous appliqués avant CHAQUE ordre. Tous réglables par variables d'environnement."""

    max_bnb_par_ordre: float = 0.05
    plafond_jour_bnb: float = 0.2
    slippage_bps: int = 100  # 1 %
    impact_max_bps: int = 500  # refuse si l'ordre déplace le prix de plus de 5 %
    taxe_max_bps: int = 1000  # refuse un jeton taxé à plus de 10 % (achat ou revente)
    liquidite_min_bnb: float = 0.5  # refuse une paire trop vide
    echeance_s: int = 90  # délai de validité d'une transaction
    liste_noire: frozenset[str] = field(default_factory=frozenset)
    fichier_arret: Path = Path("ARRET")  # si ce fichier existe : plus aucun ordre


def _env_float(nom: str, defaut: float) -> float:
    v = os.environ.get(nom)
    return float(v) if v not in (None, "") else defaut


def _env_int(nom: str, defaut: int) -> int:
    v = os.environ.get(nom)
    return int(v) if v not in (None, "") else defaut


def charger_reseau(nom: str) -> Reseau:
    if nom not in RESEAUX:
        raise ValueError(f"Réseau inconnu « {nom} ». Choix : {', '.join(RESEAUX)}")
    r = RESEAUX[nom]
    rpcs = os.environ.get("GACHETTE_RPC")
    if rpcs:
        r = replace(r, rpcs=tuple(u.strip() for u in rpcs.split(",") if u.strip()))
    routeur = os.environ.get("GACHETTE_ROUTEUR")
    if routeur:
        r = replace(r, routeur=routeur)
    if os.environ.get("GACHETTE_FRAIS_BPS"):
        r = replace(r, frais_bps=_env_int("GACHETTE_FRAIS_BPS", r.frais_bps))
    if os.environ.get("GACHETTE_GAZ_MAX_GWEI"):
        r = replace(r, gaz_max_gwei=_env_float("GACHETTE_GAZ_MAX_GWEI", r.gaz_max_gwei))
    if not r.routeur:
        raise ValueError("Aucun routeur configuré : définis GACHETTE_ROUTEUR.")
    return r


def charger_limites() -> Limites:
    noire = os.environ.get("GACHETTE_LISTE_NOIRE", "")
    return Limites(
        max_bnb_par_ordre=_env_float("GACHETTE_MAX_BNB_ORDRE", Limites.max_bnb_par_ordre),
        plafond_jour_bnb=_env_float("GACHETTE_PLAFOND_JOUR_BNB", Limites.plafond_jour_bnb),
        slippage_bps=_env_int("GACHETTE_SLIPPAGE_BPS", Limites.slippage_bps),
        impact_max_bps=_env_int("GACHETTE_IMPACT_MAX_BPS", Limites.impact_max_bps),
        taxe_max_bps=_env_int("GACHETTE_TAXE_MAX_BPS", Limites.taxe_max_bps),
        liquidite_min_bnb=_env_float("GACHETTE_LIQUIDITE_MIN_BNB", Limites.liquidite_min_bnb),
        echeance_s=_env_int("GACHETTE_ECHEANCE_S", Limites.echeance_s),
        liste_noire=frozenset(a.strip().lower() for a in noire.split(",") if a.strip()),
        fichier_arret=Path(os.environ.get("GACHETTE_FICHIER_ARRET", "ARRET")),
    )
