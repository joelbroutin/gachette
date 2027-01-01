"""Interface en ligne de commande : ``gachette --help``."""

from __future__ import annotations

import logging
from decimal import Decimal
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from .config import charger_limites, charger_reseau
from .execution import Envoyeur, Executeur, OrdreEchoue, ResultatOrdre
from .garde import Garde, OrdreRefuse
from .journal import Journal
from .marche import Marche, PaireAbsente
from .portefeuille import CleAbsente, charger_compte
from .rpc import connecter
from .simulation import verifier
from .strategies import EtatSuivi, EvenementGuet, guetter, suivre

app = typer.Typer(
    help="Gâchette — moteur d'exécution PancakeSwap v2 (BNB Chain).", no_args_is_help=True, add_completion=False
)
console = Console()
WEI = 10**18

OptReseau = typer.Option("testnet", "--reseau", "-r", help="testnet | mainnet | local")
OptJournal = typer.Option(Path("gachette.db"), "--journal", help="Fichier SQLite du journal")


def _wei(bnb: float) -> int:
    return int(Decimal(str(bnb)) * WEI)


def _bnb(wei: int) -> str:
    return f"{wei / WEI:.6f}"


def _contexte(reseau: str, journal: Path, avec_cle: bool, a_blanc: bool = False):
    r = charger_reseau(reseau)
    if r.reel:
        console.print("[bold red]Réseau principal : vrai argent.[/] Simulation anti-piège imposée.")
    w3 = connecter(r.rpcs, r.chain_id)
    marche = Marche(w3, r)
    if not avec_cle:
        return r, w3, marche, None
    compte = charger_compte()
    j = Journal(journal)
    ex = Executeur(w3, r, compte, marche, Garde(charger_limites(), r, j), j, Envoyeur(w3, r, compte), a_blanc=a_blanc)
    return r, w3, marche, ex


def _erreur(e: Exception) -> None:
    style = "yellow" if isinstance(e, OrdreRefuse) else "red"
    titre = "Refusé" if isinstance(e, OrdreRefuse) else "Erreur"
    console.print(f"[bold {style}]{titre} :[/] {e}")
    raise typer.Exit(1)


def _afficher_resultat(res: ResultatOrdre, decimales: int) -> None:
    t = Table(show_header=False, box=None)
    if res.a_blanc:
        t.add_row("Mode", "[cyan]à blanc : rien n'a été envoyé[/]")
    t.add_row("Sens", res.sens)
    t.add_row("Jeton", f"{res.symbole} ({res.jeton})")
    if res.sens == "achat":
        t.add_row("BNB dépensés", _bnb(res.bnb_wei))
        t.add_row("Jetons reçus", f"{res.jetons_unites / 10**decimales:,.4f}")
        t.add_row("Minimum garanti", f"{res.minimum_unites / 10**decimales:,.4f}")
    else:
        t.add_row("Jetons vendus", f"{res.jetons_unites / 10**decimales:,.4f}")
        t.add_row("BNB reçus", _bnb(res.bnb_wei))
        t.add_row("Minimum garanti", _bnb(res.minimum_unites))
    if not res.a_blanc:
        t.add_row("Gaz payé", f"{_bnb(res.gaz_bnb_wei)} BNB")
        t.add_row("Relances", str(res.relances))
        t.add_row("Transaction", res.lien)
    console.print(t)


@app.callback()
def principal(verbeux: bool = typer.Option(False, "--verbeux", "-v", help="Affiche le détail des envois")) -> None:
    logging.basicConfig(level=logging.INFO if verbeux else logging.WARNING, format="%(levelname)s %(message)s")


@app.command()
def infos(reseau: str = OptReseau) -> None:
    """Vérifie la connexion et affiche routeur, usine, WBNB et bloc courant."""
    try:
        r, w3, marche, _ = _contexte(reseau, Path("-"), avec_cle=False)
    except Exception as e:
        _erreur(e)
    t = Table(show_header=False, box=None)
    t.add_row("Réseau", f"{r.nom} (chain id {r.chain_id})")
    t.add_row("RPC actif", w3.provider.url_active)
    t.add_row("Bloc", str(w3.eth.block_number))
    t.add_row("Gaz", f"{w3.eth.gas_price / 1e9:.2f} gwei (plafond {r.gaz_max_gwei})")
    t.add_row("Routeur", marche.routeur.address)
    t.add_row("Usine", marche.usine.address)
    t.add_row("WBNB", marche.wbnb)
    console.print(t)


@app.command()
def cotation(jeton: str, bnb: float = typer.Option(0.01, help="Montant en BNB"), reseau: str = OptReseau) -> None:
    """Combien de jetons pour X BNB, impact sur le prix, liquidité de la paire."""
    try:
        _, _, marche, _ = _contexte(reseau, Path("-"), avec_cle=False)
        info = marche.info(jeton)
        c = marche.coter_achat(jeton, _wei(bnb))
    except (PaireAbsente, Exception) as e:
        _erreur(e)
    t = Table(show_header=False, box=None)
    t.add_row("Jeton", f"{info.symbole} ({info.adresse})")
    t.add_row("Paire", c.paire.adresse)
    t.add_row("Liquidité", f"{_bnb(c.paire.reserve_bnb)} BNB")
    t.add_row("Prix", f"{c.paire.prix_bnb_par_jeton(info.decimales):.10f} BNB / jeton")
    t.add_row(f"Pour {bnb} BNB", f"{c.attendu / 10**info.decimales:,.4f} {info.symbole} (hors taxe)")
    t.add_row("Impact", f"{c.impact_bps / 100:.2f} %")
    console.print(t)


@app.command(name="verifier")
def cmd_verifier(
    jeton: str, bnb: float = typer.Option(0.01, help="Montant simulé en BNB"), reseau: str = OptReseau
) -> None:
    """Simule un achat PUIS une revente : détecte les pièges et mesure les taxes. Gratuit."""
    try:
        _, _, marche, _ = _contexte(reseau, Path("-"), avec_cle=False)
        info = marche.info(jeton)
        d = verifier(marche, jeton, _wei(bnb))
    except Exception as e:
        _erreur(e)
    t = Table(show_header=False, box=None)
    t.add_row("Jeton", f"{info.symbole} ({info.adresse})")
    t.add_row("Achat", "[green]possible[/]" if d.achat_ok else "[red]impossible[/]")
    t.add_row("Revente", "[green]possible[/]" if d.vente_ok else "[bold red]BLOQUÉE[/]")
    t.add_row("Taxe à l'achat", f"{d.taxe_achat_bps / 100:.2f} %")
    t.add_row("Taxe à la revente", f"{d.taxe_vente_bps / 100:.2f} %")
    t.add_row("Perte aller-retour", f"{d.perte_aller_retour_bps / 100:.2f} % (frais + taxes + impact)")
    t.add_row("Gaz achat / revente", f"{d.gaz_achat:,} / {d.gaz_vente:,}")
    if d.raison:
        t.add_row("Raison", d.raison)
    console.print(t)
    alertes = d.alertes(charger_limites().taxe_max_bps)
    if alertes:
        console.print("[bold red]Verdict : à éviter[/] — " + " ; ".join(alertes))
        raise typer.Exit(2)
    console.print("[bold green]Verdict : aucun piège détecté[/] (ce qui ne garantit pas que le projet soit sain).")


@app.command()
def acheter(
    jeton: str,
    bnb: float = typer.Option(..., help="Montant à dépenser en BNB"),
    slippage: float | None = typer.Option(None, help="Tolérance en %, ex. 1 pour 1 %"),
    sans_simulation: bool = typer.Option(False, "--sans-simulation", help="Déconseillé (interdit sur mainnet)"),
    a_blanc: bool = typer.Option(False, "--a-blanc", help="Tout calculer sans rien envoyer"),
    reseau: str = OptReseau,
    journal: Path = OptJournal,
) -> None:
    """Achète un jeton contre des BNB, après simulation et garde-fous."""
    try:
        _, _, marche, ex = _contexte(reseau, journal, avec_cle=True, a_blanc=a_blanc)
        res = ex.acheter(
            jeton, _wei(bnb), None if slippage is None else int(slippage * 100), simuler=not sans_simulation
        )
    except (OrdreRefuse, OrdreEchoue, CleAbsente, Exception) as e:
        _erreur(e)
    _afficher_resultat(res, marche.info(jeton).decimales)


@app.command()
def vendre(
    jeton: str,
    pourcent: float = typer.Option(100.0, help="Part du solde à vendre"),
    slippage: float | None = typer.Option(None, help="Tolérance en %"),
    approbation_illimitee: bool = typer.Option(False, help="Approuve une fois pour toutes (moins sûr)"),
    a_blanc: bool = typer.Option(False, "--a-blanc"),
    reseau: str = OptReseau,
    journal: Path = OptJournal,
) -> None:
    """Revend tout ou partie d'un jeton contre des BNB."""
    try:
        _, _, marche, ex = _contexte(reseau, journal, avec_cle=True, a_blanc=a_blanc)
        res = ex.vendre(
            jeton,
            pourcent=pourcent,
            slippage_bps=None if slippage is None else int(slippage * 100),
            approbation_illimitee=approbation_illimitee,
        )
    except Exception as e:
        _erreur(e)
    _afficher_resultat(res, marche.info(jeton).decimales)


@app.command()
def solde(jeton: str | None = typer.Argument(None), reseau: str = OptReseau) -> None:
    """Solde BNB du portefeuille (et d'un jeton si précisé)."""
    try:
        r, w3, marche, _ = _contexte(reseau, Path("-"), avec_cle=False)
        compte = charger_compte()
    except Exception as e:
        _erreur(e)
    console.print(f"Adresse : {compte.address}")
    console.print(f"BNB : {_bnb(w3.eth.get_balance(compte.address))}")
    if jeton:
        info = marche.info(jeton)
        console.print(f"{info.symbole} : {marche.solde(jeton, compte.address) / 10**info.decimales:,.4f}")


@app.command(name="guetter")
def cmd_guetter(
    jeton: str,
    bnb: float = typer.Option(..., help="Montant à acheter à l'ouverture"),
    liquidite_min: float = typer.Option(1.0, help="BNB minimum dans la paire avant d'acheter"),
    delai: float = typer.Option(600, help="Abandon après N secondes"),
    reseau: str = OptReseau,
    journal: Path = OptJournal,
) -> None:
    """Attend l'ouverture de la paire (liquidité suffisante), vérifie, puis achète."""
    try:
        _, _, marche, ex = _contexte(reseau, journal, avec_cle=True)
    except Exception as e:
        _erreur(e)

    def rapport(ev: EvenementGuet) -> None:
        couleur = {"achat": "green", "refus": "yellow", "liquidite": "cyan"}.get(ev.etape, "dim")
        console.print(f"[{couleur}]bloc {ev.bloc} · {ev.etape} · {ev.detail}[/]")

    try:
        res = guetter(ex, jeton, _wei(bnb), _wei(liquidite_min), delai_max_s=delai, rapport=rapport)
    except KeyboardInterrupt:
        raise typer.Exit(130) from None
    except Exception as e:
        _erreur(e)
    if res is None:
        console.print("[yellow]Délai écoulé sans achat.[/]")
        raise typer.Exit(1)
    _afficher_resultat(res, marche.info(jeton).decimales)


@app.command(name="suivre")
def cmd_suivre(
    jeton: str,
    entree: float = typer.Option(..., help="BNB investis dans la position (référence)"),
    objectif: float | None = typer.Option(50.0, help="Vendre à +X %"),
    stop: float | None = typer.Option(20.0, help="Vendre à −Y %"),
    suiveur: float | None = typer.Option(None, help="Stop suiveur : −Z % sous le plus haut"),
    reseau: str = OptReseau,
    journal: Path = OptJournal,
) -> None:
    """Surveille la position et la revend à l'objectif, au stop ou au stop suiveur."""
    try:
        _, _, marche, ex = _contexte(reseau, journal, avec_cle=True)
    except Exception as e:
        _erreur(e)

    def rapport(e: EtatSuivi) -> None:
        couleur = "green" if e.variation_pct >= 0 else "red"
        console.print(
            f"bloc {e.bloc} · valeur {_bnb(e.valeur_wei)} BNB · [{couleur}]{e.variation_pct:+.2f} %[/]"
            + (f" · [bold]{e.declencheur}[/]" if e.declencheur else "")
        )

    try:
        res = suivre(ex, jeton, _wei(entree), objectif, stop, suiveur, rapport=rapport)
    except KeyboardInterrupt:
        raise typer.Exit(130) from None
    except Exception as e:
        _erreur(e)
    if res:
        _afficher_resultat(res, marche.info(jeton).decimales)


@app.command(name="journal")
def cmd_journal(n: int = typer.Option(20, help="Nombre de lignes"), journal: Path = OptJournal) -> None:
    """Derniers ordres : confirmés, échoués, refusés, à blanc."""
    j = Journal(journal)
    t = Table("Date", "Réseau", "Sens", "Jeton", "BNB", "Statut", "Détail")
    import datetime as dt

    couleurs = {"confirme": "green", "echoue": "red", "refuse": "yellow", "a_blanc": "cyan"}
    for o in j.derniers(n):
        date = dt.datetime.fromtimestamp(o.horodatage).strftime("%d/%m %H:%M:%S")
        c = couleurs.get(o.statut, "white")
        t.add_row(
            date,
            o.reseau,
            o.sens,
            o.symbole or o.jeton[:10],
            _bnb(o.bnb_wei) if o.bnb_wei else "",
            f"[{c}]{o.statut}[/]",
            (o.detail or o.tx_hash)[:70],
        )
    console.print(t)


if __name__ == "__main__":
    app()
