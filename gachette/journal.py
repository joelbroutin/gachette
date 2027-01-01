"""Journal SQLite de tous les ordres : envoyés, confirmés, échoués, refusés par les garde-fous."""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS ordres (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    horodatage REAL NOT NULL,
    reseau TEXT NOT NULL,
    sens TEXT NOT NULL,              -- achat | vente | approbation
    jeton TEXT NOT NULL,
    symbole TEXT,
    bnb_wei TEXT,                    -- BNB dépensés (achat) ou reçus (vente), en wei
    jetons_unites TEXT,              -- jetons reçus (achat) ou vendus (vente), en unités de base
    minimum_unites TEXT,
    gaz_bnb_wei TEXT,
    tx_hash TEXT,
    statut TEXT NOT NULL,            -- confirme | echoue | refuse | a_blanc
    detail TEXT
);
CREATE INDEX IF NOT EXISTS ordres_jour ON ordres (reseau, sens, horodatage);
"""


@dataclass
class Ordre:
    reseau: str
    sens: str
    jeton: str
    statut: str
    symbole: str = ""
    bnb_wei: int = 0
    jetons_unites: int = 0
    minimum_unites: int = 0
    gaz_bnb_wei: int = 0
    tx_hash: str = ""
    detail: str = ""
    horodatage: float = 0.0


class Journal:
    def __init__(self, chemin: str | Path = "gachette.db") -> None:
        self.chemin = str(chemin)
        self._verrou = threading.Lock()
        self._cx = sqlite3.connect(self.chemin, check_same_thread=False)
        self._cx.executescript(SCHEMA)

    def noter(self, o: Ordre) -> int:
        with self._verrou:
            cur = self._cx.execute(
                "INSERT INTO ordres (horodatage, reseau, sens, jeton, symbole, bnb_wei, jetons_unites,"
                " minimum_unites, gaz_bnb_wei, tx_hash, statut, detail)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    o.horodatage or time.time(),
                    o.reseau,
                    o.sens,
                    o.jeton.lower(),
                    o.symbole,
                    str(o.bnb_wei),
                    str(o.jetons_unites),
                    str(o.minimum_unites),
                    str(o.gaz_bnb_wei),
                    o.tx_hash,
                    o.statut,
                    o.detail,
                ),
            )
            self._cx.commit()
            return int(cur.lastrowid)

    def depense_depuis(self, reseau: str, depuis: float) -> int:
        """BNB dépensés en achats confirmés depuis un instant donné (wei)."""
        with self._verrou:
            lignes = self._cx.execute(
                "SELECT bnb_wei FROM ordres WHERE reseau=? AND sens='achat' AND statut='confirme' AND horodatage>=?",
                (reseau, depuis),
            ).fetchall()
        return sum(int(x[0]) for x in lignes)

    def derniers(self, n: int = 20) -> list[Ordre]:
        with self._verrou:
            lignes = self._cx.execute(
                "SELECT reseau, sens, jeton, statut, symbole, bnb_wei, jetons_unites, minimum_unites,"
                " gaz_bnb_wei, tx_hash, detail, horodatage FROM ordres ORDER BY id DESC LIMIT ?",
                (n,),
            ).fetchall()
        return [
            Ordre(
                r[0],
                r[1],
                r[2],
                r[3],
                r[4] or "",
                int(r[5]),
                int(r[6]),
                int(r[7]),
                int(r[8]),
                r[9] or "",
                r[10] or "",
                r[11],
            )
            for r in lignes
        ]

    def fermer(self) -> None:
        self._cx.close()
