import pytest

from gachette.maths import impact_prix_bps, minimum_accepte, montant_entree, montant_sortie, taxe_mesuree_bps


def test_formule_uniswap_exacte():
    # Valeur de référence de getAmountOut (frais 0,3 %) : 1 ETH dans 100/100 000
    assert montant_sortie(10**18, 100 * 10**18, 100_000 * 10**18, 30) == 987158034397061298850


def test_aller_retour_coherent():
    r_in, r_out = 50 * 10**18, 20_000 * 10**18
    sortie = 123 * 10**18
    entree = montant_entree(sortie, r_in, r_out, 25)
    assert montant_sortie(entree, r_in, r_out, 25) >= sortie
    assert montant_sortie(entree - 1, r_in, r_out, 25) < sortie


def test_impact_croit_avec_la_taille():
    r = (10 * 10**18, 10**24)
    petit = impact_prix_bps(10**16, *r, 25)
    gros = impact_prix_bps(10**18, *r, 25)
    assert petit < gros
    assert 880 <= gros <= 920  # 1 BNB dans 10 BNB ≈ 9 % d'impact


def test_minimum_integre_taxe_et_tolerance():
    assert minimum_accepte(10_000, 100) == 9_900
    assert minimum_accepte(10_000, 100, 500) == 9_405


@pytest.mark.parametrize("attendu,recu,taxe", [(1000, 1000, 0), (1000, 950, 500), (0, 0, 0), (1000, 1200, 0)])
def test_taxe_mesuree(attendu, recu, taxe):
    assert taxe_mesuree_bps(attendu, recu) == taxe


def test_erreurs():
    with pytest.raises(ValueError):
        montant_sortie(0, 1, 1, 25)
    with pytest.raises(ValueError):
        montant_sortie(1, 0, 1, 25)
    with pytest.raises(ValueError):
        minimum_accepte(1, 10_000)
