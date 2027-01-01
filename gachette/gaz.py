"""Prix du gaz : suivre le réseau, avec un plancher, un plafond et des relances plus chères."""

from __future__ import annotations

from web3 import Web3

from .config import Reseau

GWEI = 10**9
# Une transaction de remplacement doit payer au moins 10 % de plus ; on prend 12,5 % de marge.
HAUSSE_REMPLACEMENT_BPS = 1250


class GazTropCher(RuntimeError):
    pass


def prix_initial(w3: Web3, reseau: Reseau, multiplicateur: float = 1.0) -> int:
    propose = int(w3.eth.gas_price * multiplicateur)
    plancher = int(reseau.gaz_min_gwei * GWEI)
    prix = max(propose, plancher)
    verifier_plafond(prix, reseau)
    return prix


def prix_relance(precedent: int, reseau: Reseau) -> int:
    prix = precedent * (10_000 + HAUSSE_REMPLACEMENT_BPS) // 10_000 + 1
    verifier_plafond(prix, reseau)
    return prix


def verifier_plafond(prix: int, reseau: Reseau) -> None:
    plafond = int(reseau.gaz_max_gwei * GWEI)
    if prix > plafond:
        raise GazTropCher(
            f"Gaz à {prix / GWEI:.2f} gwei, au-dessus du plafond de {reseau.gaz_max_gwei} gwei : ordre annulé."
        )


# Réserve fixe ajoutée à chaque limite. Cas vécu en test : le premier échange d'un bloc
# plus récent que le précédent écrit les cumuls de prix de la paire (2 écritures de stockage
# neuves, ~40 000 gaz) que l'estimation, faite dans le même bloc, n'avait pas comptées.
RESERVE_GAZ = 60_000


def limite_gaz(estimation: int, marge_bps: int = 2500) -> int:
    """Estimation + 25 % + réserve fixe. Le gaz non consommé n'est jamais facturé."""
    return estimation * (10_000 + marge_bps) // 10_000 + RESERVE_GAZ
