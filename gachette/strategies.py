"""Automatismes : guetter l'ouverture d'une paire, puis suivre une position jusqu'à la sortie.

Les deux boucles passent par l'Exécuteur, donc par la simulation et tous les garde-fous.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from .execution import Executeur, ResultatOrdre
from .garde import OrdreRefuse
from .marche import PaireAbsente
from .simulation import verifier

log = logging.getLogger("gachette.strategies")
WEI = 10**18


@dataclass
class EvenementGuet:
    bloc: int
    etape: str  # attente | liquidite | refus | achat
    detail: str


def guetter(
    ex: Executeur,
    jeton: str,
    bnb_wei: int,
    liquidite_min_wei: int,
    delai_max_s: float = 600.0,
    intervalle_s: float = 1.0,
    arret: Callable[[], bool] = lambda: False,
    rapport: Callable[[EvenementGuet], None] = lambda e: None,
) -> ResultatOrdre | None:
    """Attend qu'une paire jeton/WBNB existe ET contienne assez de liquidité, puis achète.

    Si la simulation détecte un piège au moment de l'ouverture, on continue de guetter :
    certains jetons activent le commerce quelques blocs après l'ajout de liquidité.
    """
    fin = time.monotonic() + delai_max_s
    dernier_bloc = -1
    while time.monotonic() < fin and not arret():
        bloc = ex.w3.eth.block_number
        if bloc == dernier_bloc:
            time.sleep(intervalle_s)
            continue
        dernier_bloc = bloc
        try:
            etat = ex.marche.etat_paire(jeton)
        except PaireAbsente:
            rapport(EvenementGuet(bloc, "attente", "paire pas encore créée"))
            time.sleep(intervalle_s)
            continue
        if etat.reserve_bnb < liquidite_min_wei:
            rapport(EvenementGuet(bloc, "attente", f"liquidité {etat.reserve_bnb / WEI:.4f} BNB"))
            time.sleep(intervalle_s)
            continue
        rapport(EvenementGuet(bloc, "liquidite", f"{etat.reserve_bnb / WEI:.4f} BNB dans la paire"))
        try:
            res = ex.acheter(jeton, bnb_wei)
        except OrdreRefuse as e:
            rapport(EvenementGuet(bloc, "refus", str(e)))
            time.sleep(intervalle_s)
            continue
        rapport(EvenementGuet(res.bloc, "achat", res.tx_hash))
        return res
    return None


@dataclass
class EtatSuivi:
    bloc: int
    valeur_wei: int  # ce que rapporterait la revente de toute la position maintenant
    entree_wei: int
    sommet_wei: int
    variation_pct: float
    declencheur: str = ""  # objectif | stop | suiveur | ""


def suivre(
    ex: Executeur,
    jeton: str,
    entree_wei: int,
    objectif_pct: float | None = 50.0,
    stop_pct: float | None = 20.0,
    suiveur_pct: float | None = None,
    intervalle_s: float = 3.0,
    delai_max_s: float | None = None,
    arret: Callable[[], bool] = lambda: False,
    rapport: Callable[[EtatSuivi], None] = lambda e: None,
) -> ResultatOrdre | None:
    """Surveille la valeur de revente NETTE (taxe de revente incluse) et vend au déclenchement.

    - objectif : +X % par rapport au prix d'entrée ;
    - stop : −Y % par rapport au prix d'entrée ;
    - suiveur : −Z % par rapport au plus haut atteint depuis l'entrée (stop qui monte).
    """
    debut = time.monotonic()
    sommet = entree_wei
    taxe_vente = 0
    dernier_bloc = -1
    while not arret():
        if delai_max_s is not None and time.monotonic() - debut > delai_max_s:
            return None
        bloc = ex.w3.eth.block_number
        if bloc == dernier_bloc:
            time.sleep(intervalle_s)
            continue
        dernier_bloc = bloc
        solde = ex.marche.solde(jeton, ex.adresse)
        if solde == 0:
            return None
        brut = ex.marche.coter_vente(jeton, solde).attendu
        if taxe_vente == 0:
            try:
                taxe_vente = verifier(ex.marche, jeton, max(brut, 10**12)).taxe_vente_bps
            except Exception:
                taxe_vente = 0
        valeur = brut * (10_000 - taxe_vente) // 10_000
        sommet = max(sommet, valeur)
        var = (valeur - entree_wei) / entree_wei * 100 if entree_wei else 0.0
        declencheur = ""
        if objectif_pct is not None and var >= objectif_pct:
            declencheur = "objectif"
        elif stop_pct is not None and var <= -stop_pct:
            declencheur = "stop"
        elif suiveur_pct is not None and sommet > entree_wei and valeur <= sommet * (1 - suiveur_pct / 100):
            declencheur = "suiveur"
        rapport(EtatSuivi(bloc, valeur, entree_wei, sommet, var, declencheur))
        if declencheur:
            return ex.vendre(jeton, pourcent=100)
        time.sleep(intervalle_s)
    return None
