"""Exécution des ordres : construire, signer, diffuser, relancer si bloqué, lire le résultat.

Le parcours d'un achat :
  cotation → simulation anti-piège → garde-fous → minimum accepté → envoi → reçu → journal

Fiabilité de l'envoi :
- nonce distribué localement, resynchronisé en cas d'erreur ;
- gaz estimé puis majoré, prix plafonné ;
- si la transaction n'est pas minée à temps, elle est REMPLACÉE (même nonce, gaz +12,5 %) ;
- on surveille TOUS les hashes envoyés pour ce nonce : c'est peut-être l'ancien qui passe ;
- échéance calculée sur l'horloge de la chaîne, pas sur celle de l'ordinateur.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from eth_account.signers.local import LocalAccount
from hexbytes import HexBytes
from web3 import Web3
from web3.exceptions import ContractLogicError, TransactionNotFound

from . import gaz
from .config import Reseau
from .garde import Garde, OrdreRefuse
from .journal import Journal, Ordre
from .marche import Marche
from .maths import minimum_accepte
from .portefeuille import GestionNonce
from .simulation import Diagnostic, verifier

log = logging.getLogger("gachette.execution")

SIG_TRANSFER = Web3.keccak(text="Transfer(address,address,uint256)")
SIG_WITHDRAWAL = Web3.keccak(text="Withdrawal(address,uint256)")
MAX_UINT = 2**256 - 1


class OrdreEchoue(RuntimeError):
    """La transaction a été rejetée par le contrat (revert) ou n'a pas pu être minée."""


class TransactionBloquee(OrdreEchoue):
    pass


@dataclass
class ResultatOrdre:
    sens: str
    jeton: str
    symbole: str
    tx_hash: str
    bnb_wei: int
    jetons_unites: int
    minimum_unites: int
    gaz_bnb_wei: int
    bloc: int
    lien: str
    a_blanc: bool = False
    relances: int = 0
    diagnostic: Diagnostic | None = field(default=None, repr=False)

    def prix_bnb_par_jeton(self, decimales: int) -> float:
        if self.jetons_unites == 0:
            return 0.0
        return (self.bnb_wei / 1e18) / (self.jetons_unites / 10**decimales)


# ---------------------------------------------------------------------------
# Envoi fiable d'une transaction
# ---------------------------------------------------------------------------


class Envoyeur:
    def __init__(
        self,
        w3: Web3,
        reseau: Reseau,
        compte: LocalAccount,
        nonces: GestionNonce | None = None,
        attente_s: float = 20.0,
        max_relances: int = 3,
        sondage_s: float = 0.5,
    ) -> None:
        self.w3 = w3
        self.reseau = reseau
        self.compte = compte
        self.nonces = nonces or GestionNonce(w3, compte.address)
        self.attente_s = attente_s
        self.max_relances = max_relances
        self.sondage_s = sondage_s

    def envoyer(self, construire: Callable[[], dict]) -> tuple[dict, int]:
        """``construire()`` renvoie les champs métier (to, data, value). Retourne (reçu, relances)."""
        base = construire()
        base["from"] = self.compte.address
        base["chainId"] = self.reseau.chain_id

        # 1) Estimation : un revert est détecté ICI, avant de dépenser quoi que ce soit.
        try:
            estimation = self.w3.eth.estimate_gas({k: v for k, v in base.items() if k != "chainId"})
        except ContractLogicError as e:
            raise OrdreEchoue(f"Le contrat refuserait la transaction : {_raison(e)}") from e
        base["gas"] = gaz.limite_gaz(estimation)
        prix = gaz.prix_initial(self.w3, self.reseau)

        nonce = self.nonces.reserver()
        hashes: list[HexBytes] = []
        try:
            for tentative in range(self.max_relances + 1):
                tx = {**base, "nonce": nonce, "gasPrice": prix}
                signee = self.compte.sign_transaction(tx)
                try:
                    h = self.w3.eth.send_raw_transaction(signee.raw_transaction)
                    hashes.append(h)
                    log.info("tx %s envoyée (nonce %d, %.2f gwei)", _hex(h), nonce, prix / 1e9)
                except ValueError as e:
                    msg = str(e).lower()
                    if "already known" in msg:
                        hashes.append(HexBytes(Web3.keccak(signee.raw_transaction)))
                    elif "nonce too low" in msg or "nonce is too low" in msg:
                        recu = self._chercher_recu(hashes)
                        if recu is not None:
                            return recu, tentative
                        self.nonces.resynchroniser()
                        raise OrdreEchoue(
                            "Nonce déjà utilisé par une autre transaction ; compteur resynchronisé."
                        ) from e
                    elif "underpriced" in msg and tentative < self.max_relances:
                        prix = gaz.prix_relance(prix, self.reseau)
                        continue
                    else:
                        raise

                recu = self._attendre(hashes)
                if recu is not None:
                    return recu, tentative
                if tentative < self.max_relances:
                    prix = gaz.prix_relance(prix, self.reseau)
                    log.warning("tx non minée après %.0f s : remplacement à %.2f gwei", self.attente_s, prix / 1e9)
            raise TransactionBloquee(
                f"Transaction toujours en attente après {self.max_relances} relances (nonce {nonce}). "
                "Elle peut encore passer : vérifie l'explorateur avant de relancer un ordre."
            )
        except BaseException:
            if not hashes:
                self.nonces.liberer(nonce)
            raise

    def _chercher_recu(self, hashes: list[HexBytes]) -> dict | None:
        for h in hashes:
            try:
                return self.w3.eth.get_transaction_receipt(h)
            except TransactionNotFound:
                continue
        return None

    def _attendre(self, hashes: list[HexBytes]) -> dict | None:
        fin = time.monotonic() + self.attente_s
        while time.monotonic() < fin:
            recu = self._chercher_recu(hashes)
            if recu is not None:
                return recu
            time.sleep(self.sondage_s)
        return self._chercher_recu(hashes)


def _raison(e: Exception) -> str:
    t = str(e)
    for prefixe in ("execution reverted: ", "execution reverted:"):
        if prefixe in t:
            return t.split(prefixe, 1)[1].strip(" '\")(")
    return t


# ---------------------------------------------------------------------------
# Ordres d'achat et de vente
# ---------------------------------------------------------------------------


class Executeur:
    def __init__(
        self,
        w3: Web3,
        reseau: Reseau,
        compte: LocalAccount,
        marche: Marche,
        garde: Garde,
        journal: Journal,
        envoyeur: Envoyeur | None = None,
        a_blanc: bool = False,
    ) -> None:
        self.w3 = w3
        self.reseau = reseau
        self.compte = compte
        self.marche = marche
        self.garde = garde
        self.journal = journal
        self.envoyeur = envoyeur or Envoyeur(w3, reseau, compte)
        self.a_blanc = a_blanc

    @property
    def adresse(self) -> str:
        return self.compte.address

    def _echeance(self) -> int:
        return int(self.w3.eth.get_block("latest")["timestamp"]) + self.garde.limites.echeance_s

    def _refus(self, sens: str, jeton: str, symbole: str, raison: str, bnb: int = 0) -> None:
        self.journal.noter(Ordre(self.reseau.nom, sens, jeton, "refuse", symbole, bnb, detail=raison))

    # --- Achat ------------------------------------------------------------------

    def acheter(self, jeton: str, bnb_wei: int, slippage_bps: int | None = None, simuler: bool = True) -> ResultatOrdre:
        jeton = Web3.to_checksum_address(jeton)
        info = self.marche.info(jeton)
        slip = self.garde.limites.slippage_bps if slippage_bps is None else slippage_bps

        cot = self.marche.coter_achat(jeton, bnb_wei)
        diag = None
        if simuler:
            try:
                diag = verifier(self.marche, jeton, bnb_wei)
            except Exception as e:
                raison = (
                    f"Simulation anti-piège impossible sur ce RPC ({type(e).__name__}). "
                    "Essaie un autre RPC via GACHETTE_RPC."
                )
                self._refus("achat", jeton, info.symbole, raison, bnb_wei)
                raise OrdreRefuse(raison) from e
        try:
            self.garde.verifier_achat(jeton, cot, diag)
        except OrdreRefuse as e:
            self._refus("achat", jeton, info.symbole, str(e), bnb_wei)
            raise

        taxe = diag.taxe_achat_bps if diag else 0
        minimum = minimum_accepte(cot.attendu, slip, taxe)

        if self.a_blanc:
            self.journal.noter(
                Ordre(
                    self.reseau.nom,
                    "achat",
                    jeton,
                    "a_blanc",
                    info.symbole,
                    bnb_wei,
                    cot.attendu,
                    minimum,
                    detail="ordre à blanc, rien envoyé",
                )
            )
            return ResultatOrdre(
                "achat", jeton, info.symbole, "", bnb_wei, cot.attendu, minimum, 0, 0, "", a_blanc=True, diagnostic=diag
            )

        chemin = [self.marche.wbnb, jeton]
        echeance = self._echeance()

        def construire() -> dict:
            data = self.marche.routeur.encode_abi(
                "swapExactETHForTokensSupportingFeeOnTransferTokens", [minimum, chemin, self.adresse, echeance]
            )
            return {"to": self.marche.routeur.address, "data": data, "value": bnb_wei}

        recu, relances = self._envoyer_suivi("achat", jeton, info.symbole, bnb_wei, minimum, construire)
        recus = _somme_transferts(recu, jeton, vers=self.adresse)
        gaz_bnb = _cout_gaz(recu)
        self.journal.noter(
            Ordre(
                self.reseau.nom,
                "achat",
                jeton,
                "confirme",
                info.symbole,
                bnb_wei,
                recus,
                minimum,
                gaz_bnb,
                _hex(recu["transactionHash"]),
            )
        )
        return ResultatOrdre(
            "achat",
            jeton,
            info.symbole,
            _hex(recu["transactionHash"]),
            bnb_wei,
            recus,
            minimum,
            gaz_bnb,
            recu["blockNumber"],
            self.reseau.lien_tx(_hex(recu["transactionHash"])),
            relances=relances,
            diagnostic=diag,
        )

    # --- Vente ------------------------------------------------------------------

    def vendre(
        self,
        jeton: str,
        unites: int | None = None,
        pourcent: float | None = None,
        slippage_bps: int | None = None,
        approbation_illimitee: bool = False,
    ) -> ResultatOrdre:
        jeton = Web3.to_checksum_address(jeton)
        info = self.marche.info(jeton)
        slip = self.garde.limites.slippage_bps if slippage_bps is None else slippage_bps
        solde = self.marche.solde(jeton, self.adresse)
        if unites is None:
            p = 100.0 if pourcent is None else pourcent
            if not 0 < p <= 100:
                raise ValueError("le pourcentage doit être entre 0 et 100")
            unites = solde * int(p * 100) // 10_000
        if unites <= 0 or unites > solde:
            raise OrdreRefuse(f"Quantité invalide : {unites} demandés, {solde} disponibles.")

        cot = self.marche.coter_vente(jeton, unites)
        try:
            self.garde.verifier_vente(cot)
        except OrdreRefuse as e:
            self._refus("vente", jeton, info.symbole, str(e))
            raise

        # Taxe de revente mesurée par simulation, sur un aller-retour de même valeur.
        taxe = 0
        try:
            diag = verifier(self.marche, jeton, max(cot.attendu, 10**12))
            if diag.achat_ok and not diag.vente_ok:
                raise OrdreRefuse(f"La revente de ce jeton échoue en simulation : {diag.raison}")
            taxe = diag.taxe_vente_bps
        except OrdreRefuse as e:
            self._refus("vente", jeton, info.symbole, str(e))
            raise
        except Exception as e:  # simulation indisponible sur ce nœud : on continue sans taxe connue
            log.warning("simulation de revente impossible (%s) : minimum calculé sans taxe", e)

        minimum = minimum_accepte(cot.attendu, slip, taxe)
        if self.a_blanc:
            self.journal.noter(
                Ordre(
                    self.reseau.nom,
                    "vente",
                    jeton,
                    "a_blanc",
                    info.symbole,
                    cot.attendu,
                    unites,
                    minimum,
                    detail="ordre à blanc, rien envoyé",
                )
            )
            return ResultatOrdre("vente", jeton, info.symbole, "", cot.attendu, unites, minimum, 0, 0, "", a_blanc=True)

        gaz_approbation = self._assurer_approbation(jeton, info.symbole, unites, approbation_illimitee)
        chemin = [jeton, self.marche.wbnb]
        echeance = self._echeance()

        def construire() -> dict:
            data = self.marche.routeur.encode_abi(
                "swapExactTokensForETHSupportingFeeOnTransferTokens", [unites, minimum, chemin, self.adresse, echeance]
            )
            return {"to": self.marche.routeur.address, "data": data, "value": 0}

        recu, relances = self._envoyer_suivi("vente", jeton, info.symbole, 0, minimum, construire)
        bnb = _bnb_debloques(recu, self.marche.wbnb, self.marche.routeur.address)
        gaz_bnb = _cout_gaz(recu) + gaz_approbation
        self.journal.noter(
            Ordre(
                self.reseau.nom,
                "vente",
                jeton,
                "confirme",
                info.symbole,
                bnb,
                unites,
                minimum,
                gaz_bnb,
                _hex(recu["transactionHash"]),
            )
        )
        return ResultatOrdre(
            "vente",
            jeton,
            info.symbole,
            _hex(recu["transactionHash"]),
            bnb,
            unites,
            minimum,
            gaz_bnb,
            recu["blockNumber"],
            self.reseau.lien_tx(_hex(recu["transactionHash"])),
            relances=relances,
        )

    def _assurer_approbation(self, jeton: str, symbole: str, unites: int, illimitee: bool) -> int:
        c = self.marche.jeton(jeton)
        deja = c.functions.allowance(self.adresse, self.marche.routeur.address).call()
        if deja >= unites:
            return 0
        montant = MAX_UINT if illimitee else unites

        def construire() -> dict:
            data = c.encode_abi("approve", [self.marche.routeur.address, montant])
            return {"to": c.address, "data": data, "value": 0}

        recu, _ = self._envoyer_suivi("approbation", jeton, symbole, 0, 0, construire)
        cout = _cout_gaz(recu)
        self.journal.noter(
            Ordre(
                self.reseau.nom,
                "approbation",
                jeton,
                "confirme",
                symbole,
                0,
                montant,
                0,
                cout,
                _hex(recu["transactionHash"]),
            )
        )
        return cout

    def _envoyer_suivi(
        self, sens: str, jeton: str, symbole: str, bnb: int, minimum: int, construire: Callable[[], dict]
    ) -> tuple[dict, int]:
        try:
            recu, relances = self.envoyeur.envoyer(construire)
        except OrdreEchoue as e:
            self.journal.noter(Ordre(self.reseau.nom, sens, jeton, "echoue", symbole, bnb, 0, minimum, detail=str(e)))
            raise
        if recu["status"] != 1:
            h = _hex(recu["transactionHash"])
            self.journal.noter(
                Ordre(
                    self.reseau.nom,
                    sens,
                    jeton,
                    "echoue",
                    symbole,
                    bnb,
                    0,
                    minimum,
                    _cout_gaz(recu),
                    h,
                    "transaction minée mais annulée par le contrat",
                )
            )
            raise OrdreEchoue(f"Transaction {h} minée mais annulée par le contrat (prix trop bouge ? échéance ?).")
        return recu, relances


# ---------------------------------------------------------------------------
# Lecture des reçus
# ---------------------------------------------------------------------------


def _hex(h: bytes) -> str:
    return "0x" + bytes(h).hex()


def _adresse_topic(topic: bytes) -> str:
    return Web3.to_checksum_address(bytes(topic)[-20:])


def _somme_transferts(recu: dict, jeton: str, vers: str) -> int:
    total = 0
    for lg in recu["logs"]:
        if lg["address"].lower() != jeton.lower() or not lg["topics"] or lg["topics"][0] != SIG_TRANSFER:
            continue
        if len(lg["topics"]) >= 3 and _adresse_topic(lg["topics"][2]).lower() == vers.lower():
            total += int.from_bytes(bytes(lg["data"]), "big")
    return total


def _bnb_debloques(recu: dict, wbnb: str, routeur: str) -> int:
    """Les BNB d'une vente sont « déballés » par le routeur : événement Withdrawal du WBNB."""
    total = 0
    for lg in recu["logs"]:
        if lg["address"].lower() != wbnb.lower() or not lg["topics"] or lg["topics"][0] != SIG_WITHDRAWAL:
            continue
        if _adresse_topic(lg["topics"][1]).lower() == routeur.lower():
            total += int.from_bytes(bytes(lg["data"]), "big")
    return total


def _cout_gaz(recu: dict) -> int:
    prix = recu.get("effectiveGasPrice") or 0
    return int(recu["gasUsed"]) * int(prix)
