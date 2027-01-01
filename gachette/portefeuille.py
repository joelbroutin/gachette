"""Clé de signature et gestion des nonces.

La clé privée n'est lue QUE depuis la variable d'environnement GACHETTE_CLE_PRIVEE.
Elle n'est jamais écrite dans un fichier, jamais affichée, jamais journalisée.
"""

from __future__ import annotations

import os
import threading

from eth_account import Account
from eth_account.signers.local import LocalAccount
from web3 import Web3


class CleAbsente(RuntimeError):
    pass


def charger_compte(variable: str = "GACHETTE_CLE_PRIVEE") -> LocalAccount:
    cle = os.environ.get(variable, "").strip()
    if not cle:
        raise CleAbsente(
            f"Variable {variable} absente. Exemple (testnet uniquement) :\n"
            f'  export {variable}="0x..."\n'
            "Ne mets jamais cette clé dans un fichier ni sur GitHub."
        )
    try:
        return Account.from_key(cle)
    except Exception as e:  # on ne répète pas la clé dans le message
        raise CleAbsente(f"{variable} n'est pas une clé privée valide.") from e


class GestionNonce:
    """Distribue les nonces localement pour pouvoir enchaîner les transactions sans attendre.

    Le compteur se resynchronise sur le nœud au démarrage et après toute erreur de nonce.
    Un verrou évite que deux ordres simultanés reçoivent le même numéro.
    """

    def __init__(self, w3: Web3, adresse: str) -> None:
        self.w3 = w3
        self.adresse = adresse
        self._verrou = threading.Lock()
        self._prochain: int | None = None

    def resynchroniser(self) -> int:
        with self._verrou:
            self._prochain = self.w3.eth.get_transaction_count(self.adresse, "pending")
            return self._prochain

    def reserver(self) -> int:
        with self._verrou:
            if self._prochain is None:
                self._prochain = self.w3.eth.get_transaction_count(self.adresse, "pending")
            n = self._prochain
            self._prochain += 1
            return n

    def liberer(self, nonce: int) -> None:
        """Rend un nonce jamais envoyé (ex. transaction refusée avant diffusion)."""
        with self._verrou:
            if self._prochain is not None and nonce == self._prochain - 1:
                self._prochain = nonce
