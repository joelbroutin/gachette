"""Détecteur de pièges : un achat ET une revente simulés avant de risquer le moindre BNB.

Principe : le contrat ``Simulateur`` n'existe pas sur la chaîne. On injecte son bytecode
à une adresse fictive via le « state override » d'``eth_call``, on lui prête des BNB
fictifs, et on lui fait faire l'aller-retour complet sur le vrai routeur, avec le vrai
état de la chaîne. Le nœud exécute tout en lecture seule : aucun coût, aucune trace.

On obtient ainsi ce qui se passerait réellement :
- revente bloquée (honeypot) ;
- taxe à l'achat et taxe à la revente effectivement prélevées ;
- gaz consommé de chaque côté (une revente anormalement gourmande est suspecte).

Limite honnête : un jeton qui traite différemment les contrats et les portefeuilles
classiques, ou qui change ses règles après coup, peut passer ce test puis piéger
plus tard. La simulation réduit fortement le risque, elle ne l'annule pas.
"""

from __future__ import annotations

from dataclasses import dataclass

from eth_abi import decode as abi_decode
from web3 import Web3

from . import abis
from .marche import Marche
from .maths import taxe_mesuree_bps

# Adresses fictives, choisies pour ne correspondre à aucun compte réel.
ADRESSE_SIMULATEUR = Web3.to_checksum_address("0x51a7e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5a7e5")
ADRESSE_APPELANT = Web3.to_checksum_address("0x0000000000000000000000000000000000c0ffee")
GAZ_SIMULATION = 8_000_000
GAZ_VENTE_SUSPECT = 1_500_000


@dataclass(frozen=True)
class Diagnostic:
    achat_ok: bool
    vente_ok: bool
    taxe_achat_bps: int
    taxe_vente_bps: int
    gaz_achat: int
    gaz_vente: int
    jetons_recus: int
    bnb_revenus: int
    bnb_engages: int
    raison: str

    @property
    def piege(self) -> bool:
        return self.achat_ok and not self.vente_ok

    @property
    def perte_aller_retour_bps(self) -> int:
        """Perte totale d'un achat suivi d'une revente immédiate : frais, taxes et impact."""
        if not self.vente_ok or self.bnb_engages == 0:
            return 10_000
        return max(0, (self.bnb_engages - self.bnb_revenus) * 10_000 // self.bnb_engages)

    def alertes(self, taxe_max_bps: int) -> list[str]:
        a: list[str] = []
        if not self.achat_ok:
            a.append(f"achat impossible : {self.raison or 'raison inconnue'}")
        elif not self.vente_ok:
            a.append(f"REVENTE BLOQUÉE (piège) : {self.raison or 'raison inconnue'}")
        if self.taxe_achat_bps > taxe_max_bps:
            a.append(f"taxe à l'achat de {self.taxe_achat_bps / 100:.2f} %")
        if self.taxe_vente_bps > taxe_max_bps:
            a.append(f"taxe à la revente de {self.taxe_vente_bps / 100:.2f} %")
        if self.gaz_vente > GAZ_VENTE_SUSPECT:
            a.append(f"revente anormalement coûteuse en gaz ({self.gaz_vente:,})")
        return a


def _texte_erreur(brut: bytes) -> str:
    """Décode un revert Solidity ``Error(string)`` ; sinon affiche le début en hexadécimal."""
    if not brut:
        return ""
    if brut[:4] == bytes.fromhex("08c379a0"):
        try:
            return abi_decode(["string"], brut[4:])[0]
        except Exception:
            pass
    try:
        t = brut.decode("utf-8")
        if t.isprintable():
            return t
    except UnicodeDecodeError:
        pass
    return "0x" + brut[:36].hex()


def verifier(marche: Marche, jeton: str, bnb_wei: int, bloc: int | str = "latest") -> Diagnostic:
    art = abis.simulateur()
    w3 = marche.w3
    sim = w3.eth.contract(address=ADRESSE_SIMULATEUR, abi=art["abi"])
    donnees = sim.encode_abi("simuler", [marche.routeur.address, Web3.to_checksum_address(jeton), marche.wbnb])
    tx = {
        "from": ADRESSE_APPELANT,
        "to": ADRESSE_SIMULATEUR,
        "value": bnb_wei,
        "data": donnees,
        "gas": GAZ_SIMULATION,
    }
    surcharge = {
        ADRESSE_SIMULATEUR: {"code": art["bytecodeDeploye"]},
        ADRESSE_APPELANT: {"balance": hex(bnb_wei * 10 + 10**18)},
    }
    brut = w3.eth.call(tx, block_identifier=bloc, state_override=surcharge)
    abi_fn = next(e for e in art["abi"] if e.get("type") == "function" and e["name"] == "simuler")
    types = ["(" + ",".join(c["type"] for c in abi_fn["outputs"][0]["components"]) + ")"]
    (r,) = abi_decode(types, brut)
    achat_ok, vente_ok, att_achat, recu_achat, att_vente, recu_vente, gaz_achat, gaz_vente, raison = r
    return Diagnostic(
        achat_ok=achat_ok,
        vente_ok=vente_ok,
        taxe_achat_bps=taxe_mesuree_bps(att_achat, recu_achat) if achat_ok else 0,
        taxe_vente_bps=taxe_mesuree_bps(att_vente, recu_vente) if vente_ok else 0,
        gaz_achat=gaz_achat,
        gaz_vente=gaz_vente,
        jetons_recus=recu_achat,
        bnb_revenus=recu_vente,
        bnb_engages=bnb_wei,
        raison=_texte_erreur(raison),
    )
