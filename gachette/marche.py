"""Lecture du marché : paire, réserves, cotation, impact sur le prix.

La cotation est calculée localement à partir des réserves (formule exacte du contrat),
puis recoupée avec ``getAmountsOut`` du routeur : si les deux divergent, quelque chose
cloche (mauvais frais configurés, paire exotique) et on le signale.
"""

from __future__ import annotations

from dataclasses import dataclass

from web3 import Web3
from web3.contract import Contract

from . import abis
from .config import Reseau
from .maths import impact_prix_bps, montant_sortie

ZERO = "0x0000000000000000000000000000000000000000"
# Frais courants des forks de Uniswap v2 (en points de base), essayés si la config ne colle pas.
FRAIS_CANDIDATS = (25, 30, 20, 17, 10, 100)


class PaireAbsente(RuntimeError):
    pass


@dataclass(frozen=True)
class InfoJeton:
    adresse: str
    symbole: str
    decimales: int


@dataclass(frozen=True)
class EtatPaire:
    adresse: str
    reserve_bnb: int
    reserve_jeton: int

    def prix_bnb_par_jeton(self, decimales: int) -> float:
        if self.reserve_jeton == 0:
            return 0.0
        return (self.reserve_bnb / 1e18) / (self.reserve_jeton / 10**decimales)


@dataclass(frozen=True)
class Cotation:
    sens: str  # achat | vente
    entree: int  # wei (achat) ou unités du jeton (vente)
    attendu: int  # unités du jeton (achat) ou wei (vente), avant taxe éventuelle
    impact_bps: int
    paire: EtatPaire
    ecart_routeur: int  # différence avec getAmountsOut (devrait être 0)


class Marche:
    def __init__(self, w3: Web3, reseau: Reseau) -> None:
        self.w3 = w3
        self.reseau = reseau
        self.routeur: Contract = w3.eth.contract(address=Web3.to_checksum_address(reseau.routeur), abi=abis.ROUTEUR)
        self.wbnb: str = self.routeur.functions.WETH().call()
        self.usine: Contract = w3.eth.contract(address=self.routeur.functions.factory().call(), abi=abis.USINE)
        self._infos: dict[str, InfoJeton] = {}
        self.frais_bps = reseau.frais_bps

    # --- Jetons ---------------------------------------------------------------

    def jeton(self, adresse: str) -> Contract:
        return self.w3.eth.contract(address=Web3.to_checksum_address(adresse), abi=abis.ERC20)

    def info(self, adresse: str) -> InfoJeton:
        cle = adresse.lower()
        if cle in self._infos:
            return self._infos[cle]
        c = self.jeton(adresse)
        try:
            symbole = c.functions.symbol().call()
        except Exception:
            symbole = "?"
        self._infos[cle] = InfoJeton(c.address, symbole, int(c.functions.decimals().call()))
        return self._infos[cle]

    def solde(self, adresse_jeton: str, titulaire: str) -> int:
        return int(self.jeton(adresse_jeton).functions.balanceOf(titulaire).call())

    # --- Paire ----------------------------------------------------------------

    def adresse_paire(self, jeton: str) -> str:
        return self.usine.functions.getPair(Web3.to_checksum_address(jeton), self.wbnb).call()

    def etat_paire(self, jeton: str, bloc: int | str = "latest") -> EtatPaire:
        adr = self.adresse_paire(jeton)
        if adr == ZERO:
            raise PaireAbsente(f"Aucune paire {jeton}/WBNB sur ce routeur.")
        p = self.w3.eth.contract(address=adr, abi=abis.PAIRE)
        r0, r1, _ = p.functions.getReserves().call(block_identifier=bloc)
        jeton0 = p.functions.token0().call()
        if jeton0.lower() == self.wbnb.lower():
            return EtatPaire(adr, r0, r1)
        return EtatPaire(adr, r1, r0)

    # --- Cotations ------------------------------------------------------------

    def coter_achat(self, jeton: str, bnb_wei: int) -> Cotation:
        e = self.etat_paire(jeton)
        chemin = [self.wbnb, Web3.to_checksum_address(jeton)]
        return self._coter("achat", bnb_wei, e.reserve_bnb, e.reserve_jeton, chemin, e)

    def coter_vente(self, jeton: str, unites: int) -> Cotation:
        e = self.etat_paire(jeton)
        chemin = [Web3.to_checksum_address(jeton), self.wbnb]
        return self._coter("vente", unites, e.reserve_jeton, e.reserve_bnb, chemin, e)

    def _coter(self, sens: str, entree: int, r_in: int, r_out: int, chemin: list[str], e: EtatPaire) -> Cotation:
        routeur = self.routeur.functions.getAmountsOut(entree, chemin).call()[-1]
        attendu = montant_sortie(entree, r_in, r_out, self.frais_bps)
        if attendu != routeur:
            # Frais mal configurés ? On retrouve les vrais frais du routeur, une fois pour toutes.
            for f in FRAIS_CANDIDATS:
                if montant_sortie(entree, r_in, r_out, f) == routeur:
                    self.frais_bps = f
                    attendu = routeur
                    break
        impact = impact_prix_bps(entree, r_in, r_out, self.frais_bps)
        return Cotation(sens, entree, attendu, impact, e, abs(routeur - attendu))
