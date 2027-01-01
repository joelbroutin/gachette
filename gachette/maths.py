"""Calculs d'une paire à produit constant (x·y = k), en entiers comme sur la chaîne.

Tout est en plus petites unités (wei) pour retrouver EXACTEMENT les résultats du contrat.
"""

from __future__ import annotations

BPS = 10_000


def montant_sortie(entree: int, reserve_entree: int, reserve_sortie: int, frais_bps: int) -> int:
    """Formule de ``getAmountOut`` : frais prélevés sur l'entrée, puis x·y = k."""
    if entree <= 0:
        raise ValueError("montant d'entrée nul")
    if reserve_entree <= 0 or reserve_sortie <= 0:
        raise ValueError("liquidité insuffisante")
    avec_frais = entree * (BPS - frais_bps)
    return (avec_frais * reserve_sortie) // (reserve_entree * BPS + avec_frais)


def montant_entree(sortie: int, reserve_entree: int, reserve_sortie: int, frais_bps: int) -> int:
    """Formule de ``getAmountIn`` : combien envoyer pour recevoir ``sortie``."""
    if sortie <= 0:
        raise ValueError("montant de sortie nul")
    if sortie >= reserve_sortie:
        raise ValueError("demande supérieure à la réserve")
    num = reserve_entree * sortie * BPS
    den = (reserve_sortie - sortie) * (BPS - frais_bps)
    return num // den + 1


def impact_prix_bps(entree: int, reserve_entree: int, reserve_sortie: int, frais_bps: int) -> int:
    """Écart entre le prix obtenu et le prix affiché avant l'ordre (frais de la paire exclus).

    Prix affiché = reserve_sortie / reserve_entree. Prix obtenu = sortie / entrée.
    On retire les frais pour isoler l'effet de la taille de l'ordre sur la réserve.
    """
    sortie = montant_sortie(entree, reserve_entree, reserve_sortie, frais_bps)
    sortie_sans_impact = entree * (BPS - frais_bps) * reserve_sortie // (reserve_entree * BPS)
    if sortie_sans_impact == 0:
        return BPS
    return max(0, (sortie_sans_impact - sortie) * BPS // sortie_sans_impact)


def minimum_accepte(attendu: int, slippage_bps: int, taxe_bps: int = 0) -> int:
    """Plancher envoyé au contrat : attendu, moins la taxe mesurée, moins la tolérance."""
    if not 0 <= slippage_bps < BPS or not 0 <= taxe_bps <= BPS:
        raise ValueError("pourcentages hors bornes")
    apres_taxe = attendu * (BPS - taxe_bps) // BPS
    return apres_taxe * (BPS - slippage_bps) // BPS


def taxe_mesuree_bps(attendu: int, recu: int) -> int:
    """Taxe réelle déduite d'un écart entre montant annoncé et montant reçu."""
    if attendu <= 0:
        return 0
    if recu >= attendu:
        return 0
    return (attendu - recu) * BPS // attendu
