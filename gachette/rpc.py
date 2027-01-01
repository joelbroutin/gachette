"""Connexion à la chaîne avec bascule automatique entre plusieurs nœuds RPC.

Les RPC publics tombent, ralentissent ou limitent les requêtes. Si le nœud actif
ne répond pas, la requête repart aussitôt sur le suivant, sans que le reste du
programme ne s'en aperçoive.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

import requests
from web3 import HTTPProvider, Web3
from web3.middleware import ExtraDataToPOAMiddleware
from web3.providers.base import BaseProvider
from web3.types import RPCEndpoint, RPCResponse

log = logging.getLogger("gachette.rpc")

ERREURS_RESEAU = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.HTTPError,
    requests.exceptions.ChunkedEncodingError,
    ConnectionError,
    TimeoutError,
)


class RpcSecours(BaseProvider):
    """Fournisseur web3 qui essaie chaque URL dans l'ordre et garde la dernière qui marche."""

    def __init__(self, urls: tuple[str, ...] | list[str], delai_s: float = 10.0) -> None:
        super().__init__()
        if not urls:
            raise ValueError("au moins une URL RPC est nécessaire")
        self.urls = list(urls)
        self._fournisseurs = [HTTPProvider(u, request_kwargs={"timeout": delai_s}) for u in self.urls]
        self._actif = 0
        self._verrou = threading.Lock()

    @property
    def url_active(self) -> str:
        return self.urls[self._actif]

    def make_request(self, method: RPCEndpoint, params: Any) -> RPCResponse:
        n = len(self._fournisseurs)
        derniere: Exception | None = None
        depart = self._actif
        for i in range(n):
            idx = (depart + i) % n
            try:
                reponse = self._fournisseurs[idx].make_request(method, params)
            except ERREURS_RESEAU as e:
                derniere = e
                log.warning("RPC %s indisponible (%s), bascule sur le suivant", self.urls[idx], type(e).__name__)
                continue
            erreur = reponse.get("error") if isinstance(reponse, dict) else None
            if erreur and _limite_de_debit(erreur):
                derniere = RuntimeError(str(erreur))
                log.warning("RPC %s limite les requêtes, bascule sur le suivant", self.urls[idx])
                continue
            if idx != self._actif:
                with self._verrou:
                    self._actif = idx
            return reponse
        raise ConnectionError(f"aucun RPC ne répond ({', '.join(self.urls)})") from derniere

    def is_connected(self, show_traceback: bool = False) -> bool:
        try:
            self.make_request(RPCEndpoint("eth_chainId"), [])
            return True
        except Exception:
            if show_traceback:
                raise
            return False


def _limite_de_debit(erreur: Any) -> bool:
    texte = str(erreur).lower()
    return "rate limit" in texte or "too many requests" in texte or "limit exceeded" in texte


def connecter(urls: tuple[str, ...] | list[str], chain_id_attendu: int | None = None) -> Web3:
    """Crée l'instance Web3 et vérifie qu'on parle bien au réseau prévu."""
    w3 = Web3(RpcSecours(urls))
    # La BNB Chain est une chaîne « proof of authority » : en-têtes de bloc plus longs.
    w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    if chain_id_attendu is not None:
        reel = w3.eth.chain_id
        if reel != chain_id_attendu:
            raise RuntimeError(
                f"Mauvais réseau : le RPC répond chain_id={reel}, attendu {chain_id_attendu}. "
                "Ordre annulé par sécurité."
            )
    return w3
