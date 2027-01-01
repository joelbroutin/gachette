"""Garde-fous : toutes les raisons de NE PAS envoyer un ordre, vérifiées avant chaque envoi."""

from __future__ import annotations

import time
from dataclasses import dataclass

from .config import Limites, Reseau
from .journal import Journal
from .marche import Cotation
from .simulation import Diagnostic

WEI = 10**18


class OrdreRefuse(RuntimeError):
    """Levée quand un garde-fou bloque l'ordre. Le message dit lequel et pourquoi."""


@dataclass
class Garde:
    limites: Limites
    reseau: Reseau
    journal: Journal

    def verifier_arret(self) -> None:
        if self.limites.fichier_arret.exists():
            raise OrdreRefuse(
                f"Arrêt d'urgence actif (fichier « {self.limites.fichier_arret} » présent). Supprime-le pour reprendre."
            )

    def verifier_achat(self, jeton: str, cotation: Cotation, diag: Diagnostic | None) -> None:
        L = self.limites
        self.verifier_arret()
        if jeton.lower() in L.liste_noire:
            raise OrdreRefuse("Jeton sur liste noire.")
        montant = cotation.entree
        if montant > int(L.max_bnb_par_ordre * WEI):
            raise OrdreRefuse(f"{montant / WEI} BNB dépasse le maximum par ordre ({L.max_bnb_par_ordre} BNB).")
        debut_jour = time.time() - 86_400
        deja = self.journal.depense_depuis(self.reseau.nom, debut_jour)
        if deja + montant > int(L.plafond_jour_bnb * WEI):
            raise OrdreRefuse(
                f"Plafond sur 24 h atteint : {deja / WEI:.4f} BNB déjà engagés, plafond {L.plafond_jour_bnb} BNB."
            )
        self._verifier_marche(cotation)
        if diag is None:
            if self.reseau.reel:
                raise OrdreRefuse("Sur le réseau principal, la simulation anti-piège est obligatoire.")
            return
        alertes = diag.alertes(L.taxe_max_bps)
        if alertes:
            raise OrdreRefuse("Simulation négative : " + " ; ".join(alertes))

    def verifier_vente(self, cotation: Cotation) -> None:
        self.verifier_arret()
        self._verifier_marche(cotation)

    def _verifier_marche(self, c: Cotation) -> None:
        L = self.limites
        liquidite = c.paire.reserve_bnb
        if liquidite < int(L.liquidite_min_bnb * WEI):
            raise OrdreRefuse(
                f"Liquidité trop faible : {liquidite / WEI:.4f} BNB dans la paire (minimum {L.liquidite_min_bnb})."
            )
        if c.impact_bps > L.impact_max_bps:
            raise OrdreRefuse(
                f"Impact sur le prix de {c.impact_bps / 100:.2f} % (maximum {L.impact_max_bps / 100:.2f} %). "
                "Réduis la taille de l'ordre."
            )
        if c.ecart_routeur > max(1, c.attendu // 1000):
            raise OrdreRefuse(
                "La cotation locale et celle du routeur divergent : frais de paire mal configurés ? "
                "Vérifie GACHETTE_FRAIS_BPS."
            )
