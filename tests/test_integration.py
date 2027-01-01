"""Tests de bout en bout sur une vraie chaîne EVM locale (anvil) avec de vrais contrats v2."""

from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest
from conftest import WEI, ajouter_liquidite

from gachette.execution import Envoyeur, OrdreEchoue
from gachette.garde import OrdreRefuse
from gachette.rpc import connecter
from gachette.simulation import verifier
from gachette.strategies import guetter, suivre


def solde_bnb(chaine, adr):
    return chaine.w3.eth.get_balance(adr)


# --- Cotation ----------------------------------------------------------------


def test_cotation_identique_au_routeur(executeur, creer_jeton):
    j = creer_jeton()
    for montant in (10**15, 10**17, 2 * 10**18):
        c = executeur.marche.coter_achat(j.address, montant)
        assert c.ecart_routeur == 0
        v = executeur.marche.coter_vente(j.address, 1000 * WEI)
        assert v.ecart_routeur == 0


# --- Simulation anti-piège -----------------------------------------------------


def test_simulation_jeton_sain(executeur, creer_jeton):
    d = verifier(executeur.marche, creer_jeton().address, 10**17)
    assert d.achat_ok and d.vente_ok and not d.piege
    assert d.taxe_achat_bps == 0 and d.taxe_vente_bps == 0
    assert d.perte_aller_retour_bps < 100  # frais 2 × 0,3 % + impact
    assert d.alertes(1000) == []


def test_simulation_mesure_les_taxes(executeur, creer_jeton):
    d = verifier(executeur.marche, creer_jeton(achat_bps=500, vente_bps=800).address, 10**17)
    assert 490 <= d.taxe_achat_bps <= 500
    assert 780 <= d.taxe_vente_bps <= 800


def test_simulation_detecte_le_piege(executeur, creer_jeton):
    d = verifier(executeur.marche, creer_jeton(bloque=True).address, 10**17)
    assert d.piege
    assert any("REVENTE BLOQUÉE" in a for a in d.alertes(1000))


def test_simulation_ne_laisse_aucune_trace(chaine, executeur, creer_jeton):
    j = creer_jeton()
    bloc = chaine.w3.eth.block_number
    nonce = chaine.w3.eth.get_transaction_count(chaine.trader.address)
    verifier(executeur.marche, j.address, 10**18)
    assert chaine.w3.eth.block_number == bloc
    assert chaine.w3.eth.get_transaction_count(chaine.trader.address) == nonce


# --- Achats ------------------------------------------------------------------


def test_achat_complet(chaine, executeur, creer_jeton):
    j = creer_jeton()
    avant_bnb = solde_bnb(chaine, chaine.trader.address)
    res = executeur.acheter(j.address, 10**17)
    assert res.jetons_unites > 0
    assert res.jetons_unites >= res.minimum_unites
    assert j.functions.balanceOf(chaine.trader.address).call() == res.jetons_unites
    assert avant_bnb - solde_bnb(chaine, chaine.trader.address) == 10**17 + res.gaz_bnb_wei
    dernier = executeur.journal.derniers(1)[0]
    assert dernier.statut == "confirme" and dernier.tx_hash == res.tx_hash


def test_achat_jeton_taxe_grace_a_la_mesure(executeur, creer_jeton):
    j = creer_jeton(achat_bps=500, vente_bps=500)
    res = executeur.acheter(j.address, 10**17, slippage_bps=50)
    assert res.jetons_unites >= res.minimum_unites
    assert res.diagnostic.taxe_achat_bps >= 490


def test_sans_mesure_la_taxe_fait_echouer_avant_depense(chaine, executeur, creer_jeton):
    """Sans simulation, le minimum ignore la taxe : le contrat refuserait. Gâchette le voit à l'estimation."""
    j = creer_jeton(achat_bps=500)
    nonce = chaine.w3.eth.get_transaction_count(chaine.trader.address)
    with pytest.raises(OrdreEchoue, match="refuserait"):
        executeur.acheter(j.address, 10**17, slippage_bps=50, simuler=False)
    assert chaine.w3.eth.get_transaction_count(chaine.trader.address) == nonce  # rien envoyé, rien payé
    assert executeur.journal.derniers(1)[0].statut == "echoue"


def test_piege_refuse_sans_rien_depenser(chaine, executeur, creer_jeton):
    j = creer_jeton(bloque=True)
    avant = solde_bnb(chaine, chaine.trader.address)
    with pytest.raises(OrdreRefuse, match="REVENTE BLOQUÉE"):
        executeur.acheter(j.address, 10**17)
    assert solde_bnb(chaine, chaine.trader.address) == avant
    assert executeur.journal.derniers(1)[0].statut == "refuse"


def test_ordre_a_blanc(chaine, executeur, creer_jeton):
    j = creer_jeton()
    executeur.a_blanc = True
    nonce = chaine.w3.eth.get_transaction_count(chaine.trader.address)
    res = executeur.acheter(j.address, 10**17)
    assert res.a_blanc and res.tx_hash == ""
    assert chaine.w3.eth.get_transaction_count(chaine.trader.address) == nonce


# --- Garde-fous ----------------------------------------------------------------


def test_garde_max_par_ordre(executeur, creer_jeton):
    with pytest.raises(OrdreRefuse, match="maximum par ordre"):
        executeur.acheter(creer_jeton(liquidite_bnb=100).address, 2 * WEI)


def test_garde_plafond_journalier(executeur, creer_jeton):
    j = creer_jeton(liquidite_bnb=200)
    for _ in range(3):
        executeur.acheter(j.address, WEI)
    with pytest.raises(OrdreRefuse, match="Plafond sur 24 h"):
        executeur.acheter(j.address, 10**17)


def test_garde_arret_urgence(executeur, creer_jeton, limites):
    j = creer_jeton()
    limites.fichier_arret.write_text("stop")
    with pytest.raises(OrdreRefuse, match="Arrêt d'urgence"):
        executeur.acheter(j.address, 10**16)
    limites.fichier_arret.unlink()
    assert executeur.acheter(j.address, 10**16).jetons_unites > 0


def test_garde_liquidite_et_impact(executeur, creer_jeton):
    with pytest.raises(OrdreRefuse, match="Liquidité trop faible"):
        executeur.acheter(creer_jeton(liquidite_bnb=0.5).address, 10**16)
    with pytest.raises(OrdreRefuse, match="Impact sur le prix"):
        executeur.acheter(creer_jeton(liquidite_bnb=2).address, 5 * 10**17)


def test_garde_liste_noire(executeur, creer_jeton):
    j = creer_jeton()
    executeur.garde.limites = replace(executeur.garde.limites, liste_noire=frozenset({j.address.lower()}))
    with pytest.raises(OrdreRefuse, match="liste noire"):
        executeur.acheter(j.address, 10**16)


# --- Ventes ------------------------------------------------------------------


def test_vente_totale_avec_approbation(chaine, executeur, creer_jeton):
    j = creer_jeton(vente_bps=300)
    executeur.acheter(j.address, 2 * 10**17)
    avant = solde_bnb(chaine, chaine.trader.address)
    res = executeur.vendre(j.address, pourcent=100)
    assert j.functions.balanceOf(chaine.trader.address).call() == 0
    assert res.bnb_wei >= res.minimum_unites > 0
    assert solde_bnb(chaine, chaine.trader.address) - avant == res.bnb_wei - res.gaz_bnb_wei
    sens = [o.sens for o in executeur.journal.derniers(3)]
    assert sens[:2] == ["vente", "approbation"]


def test_vente_partielle_reutilise_approbation(executeur, creer_jeton):
    j = creer_jeton()
    executeur.acheter(j.address, 2 * 10**17)
    executeur.vendre(j.address, pourcent=50, approbation_illimitee=True)
    executeur.vendre(j.address, pourcent=100)
    sens = [o.sens for o in executeur.journal.derniers(3)]
    assert sens == ["vente", "vente", "approbation"]


def test_vente_piege_refusee(chaine, executeur, creer_jeton):
    j = creer_jeton()
    executeur.acheter(j.address, 10**17)
    paire = chaine.usine.functions.getPair(j.address, chaine.wbnb.address).call()
    chaine.transact(j.functions.regler(paire, 0, 0, True))  # le créateur bloque la revente après coup
    with pytest.raises(OrdreRefuse, match="échoue en simulation"):
        executeur.vendre(j.address, pourcent=100)


# --- Fiabilité de l'envoi --------------------------------------------------------


def test_remplacement_si_transaction_bloquee(chaine, reseau, executeur, creer_jeton):
    """Minage coupé : la transaction reste en attente, Gâchette la remplace plus cher, un seul nonce consommé."""
    j = creer_jeton()
    executeur.envoyeur = Envoyeur(chaine.w3, reseau, chaine.trader, attente_s=0.6, max_relances=4, sondage_s=0.1)
    nonce = chaine.w3.eth.get_transaction_count(chaine.trader.address)
    chaine.rpc("evm_setAutomine", False)

    def miner_plus_tard():
        time.sleep(1.5)
        chaine.rpc("evm_mine")

    t = threading.Thread(target=miner_plus_tard)
    t.start()
    try:
        res = executeur.acheter(j.address, 10**17)
    finally:
        t.join()
        chaine.rpc("evm_setAutomine", True)
    assert res.relances >= 1
    assert chaine.w3.eth.get_transaction_count(chaine.trader.address) == nonce + 1
    tx = chaine.w3.eth.get_transaction(res.tx_hash)
    assert tx["gasPrice"] > chaine.w3.eth.gas_price  # c'est bien une version relancée qui est passée


def test_bascule_rpc(chaine):
    w3 = connecter(["http://127.0.0.1:1", chaine.url], 31337)
    assert w3.eth.block_number >= 0
    assert w3.provider.url_active == chaine.url


def test_mauvais_reseau_refuse(chaine):
    with pytest.raises(RuntimeError, match="Mauvais réseau"):
        connecter([chaine.url], 97)


# --- Automatismes ----------------------------------------------------------------


def test_guetter_achete_a_l_ouverture(chaine, executeur, creer_jeton):
    j = creer_jeton(avec_liquidite=False)
    resultat = {}
    evenements = []

    def lancer():
        resultat["r"] = guetter(
            executeur, j.address, 10**17, 2 * WEI, delai_max_s=20, intervalle_s=0.1, rapport=evenements.append
        )

    t = threading.Thread(target=lancer)
    t.start()
    time.sleep(0.5)
    ajouter_liquidite(chaine, j, 5, 500_000)  # le créateur ouvre le marché
    t.join(timeout=30)
    r = resultat.get("r")
    assert r is not None and r.jetons_unites > 0
    assert evenements[0].etape == "attente" and evenements[-1].etape == "achat"


def test_suivre_vend_a_l_objectif(chaine, executeur, creer_jeton):
    j = creer_jeton(liquidite_bnb=10)
    achat = executeur.acheter(j.address, 2 * 10**17)
    # Une « baleine » achète fort : le prix monte.
    fin = chaine.w3.eth.get_block("latest")["timestamp"] + 600
    chaine.transact(
        chaine.routeur.functions.swapExactETHForTokensSupportingFeeOnTransferTokens(
            0, [chaine.wbnb.address, j.address], chaine.baleine.address, fin
        ),
        depuis=chaine.baleine.address,
        valeur=6 * WEI,
    )
    etats = []
    vente = suivre(
        executeur,
        j.address,
        achat.bnb_wei,
        objectif_pct=50,
        stop_pct=30,
        intervalle_s=0.1,
        delai_max_s=20,
        rapport=etats.append,
    )
    assert vente is not None and vente.bnb_wei > achat.bnb_wei * 1.5
    assert etats[-1].declencheur == "objectif"


def test_suivre_stop_suiveur(chaine, executeur, creer_jeton):
    j = creer_jeton(liquidite_bnb=10)
    achat = executeur.acheter(j.address, 2 * 10**17)
    fin = chaine.w3.eth.get_block("latest")["timestamp"] + 600
    # Le prix monte, puis la baleine revend : le stop suiveur doit se déclencher.
    chaine.transact(
        chaine.routeur.functions.swapExactETHForTokensSupportingFeeOnTransferTokens(
            0, [chaine.wbnb.address, j.address], chaine.baleine.address, fin
        ),
        depuis=chaine.baleine.address,
        valeur=3 * WEI,
    )
    etats = []

    def baleine_revend():
        time.sleep(0.8)
        q = j.functions.balanceOf(chaine.baleine.address).call()
        chaine.transact(j.functions.approve(chaine.routeur.address, q), depuis=chaine.baleine.address)
        chaine.transact(
            chaine.routeur.functions.swapExactTokensForETHSupportingFeeOnTransferTokens(
                q, 0, [j.address, chaine.wbnb.address], chaine.baleine.address, fin
            ),
            depuis=chaine.baleine.address,
        )

    t = threading.Thread(target=baleine_revend)
    t.start()
    vente = suivre(
        executeur,
        j.address,
        achat.bnb_wei,
        objectif_pct=500,
        stop_pct=90,
        suiveur_pct=15,
        intervalle_s=0.1,
        delai_max_s=20,
        rapport=etats.append,
    )
    t.join()
    assert vente is not None
    assert etats[-1].declencheur == "suiveur"
    assert max(e.sommet_wei for e in etats) > achat.bnb_wei


def test_frais_du_routeur_detectes(chaine, reseau, creer_jeton):
    """Config à 0,25 % alors que la paire prend 0,3 % : Gâchette retrouve les vrais frais."""
    from gachette.marche import Marche

    m = Marche(chaine.w3, replace(reseau, frais_bps=25))
    c = m.coter_achat(creer_jeton().address, 10**17)
    assert m.frais_bps == 30 and c.ecart_routeur == 0
