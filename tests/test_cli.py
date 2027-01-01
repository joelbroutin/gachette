"""La ligne de commande, branchée sur la chaîne locale."""

from conftest import CLE_TRADER
from typer.testing import CliRunner

from gachette.cli import app

runner = CliRunner()


def _env(chaine, tmp_path):
    return {
        "GACHETTE_RPC": chaine.url,
        "GACHETTE_ROUTEUR": chaine.routeur.address,
        "GACHETTE_CLE_PRIVEE": CLE_TRADER,
        "GACHETTE_FICHIER_ARRET": str(tmp_path / "ARRET"),
        "COLUMNS": "200",
    }


def test_cli_verifier_verdicts(chaine, creer_jeton, tmp_path):
    env = _env(chaine, tmp_path)
    sain = runner.invoke(app, ["verifier", creer_jeton().address, "--reseau", "local"], env=env)
    assert sain.exit_code == 0 and "aucun piège" in sain.output
    piege = runner.invoke(app, ["verifier", creer_jeton(bloque=True).address, "--reseau", "local"], env=env)
    assert piege.exit_code == 2 and "BLOQUÉE" in piege.output


def test_cli_achat_vente_journal(chaine, creer_jeton, tmp_path):
    env = _env(chaine, tmp_path)
    j = creer_jeton().address
    db = str(tmp_path / "j.db")
    a = runner.invoke(app, ["acheter", j, "--bnb", "0.02", "--reseau", "local", "--journal", db], env=env)
    assert a.exit_code == 0, a.output
    v = runner.invoke(app, ["vendre", j, "--reseau", "local", "--journal", db], env=env)
    assert v.exit_code == 0, v.output
    jr = runner.invoke(app, ["journal", "--journal", db], env=env)
    assert jr.output.count("confirme") == 3  # achat, approbation, vente


def test_cli_sans_cle(chaine, creer_jeton, tmp_path):
    env = {**_env(chaine, tmp_path), "GACHETTE_CLE_PRIVEE": ""}
    r = runner.invoke(app, ["acheter", creer_jeton().address, "--bnb", "0.01", "--reseau", "local"], env=env)
    assert r.exit_code == 1 and "GACHETTE_CLE_PRIVEE" in r.output
