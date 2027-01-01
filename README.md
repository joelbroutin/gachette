# Gâchette

**Moteur d'exécution PancakeSwap v2 pour la BNB Chain.** Il cote, simule un achat *et* une revente avant de risquer le moindre BNB, applique des garde-fous, envoie les transactions de façon fiable (relance automatique si elles restent bloquées) et journalise tout.

Pensé pour le **testnet** : tout se teste avec de faux BNB, et toute la logique est vérifiée de bout en bout sur une blockchain locale, avec les vrais contrats v2.

![Tests](https://github.com/joelbroutin/gachette/actions/workflows/tests.yml/badge.svg)

```
$ gachette verifier 0xB7f8…4F5e --bnb 0.1
 Achat                possible
 Revente              BLOQUÉE
 Perte aller-retour   100.00 % (frais + taxes + impact)
 Raison               TransferHelper: TRANSFER_FROM_FAILED
Verdict : à éviter — REVENTE BLOQUÉE (piège)

$ gachette acheter 0xB7f8…4F5e --bnb 0.03
Refusé : Simulation négative : REVENTE BLOQUÉE (piège)
```

Sortie complète de la démonstration : [`docs/demo.txt`](docs/demo.txt).

---

## Ce qu'il fait

| | |
|---|---|
| **Cotation exacte** | Calcul local en entiers, identique au contrat, recoupé avec `getAmountsOut`. Frais du routeur retrouvés automatiquement (0,25 %, 0,3 %…). Impact sur le prix et liquidité de la paire. |
| **Détecteur de pièges** | Simule un achat puis une revente complète, gratuitement, sans rien envoyer. Repère les reventes bloquées (honeypots), mesure les taxes réelles à l'achat et à la revente, et le gaz consommé. |
| **Garde-fous** | Maximum par ordre, plafond sur 24 h, impact maximum, taxe maximum, liquidité minimum, liste noire, arrêt d'urgence par simple fichier. |
| **Minimum juste** | Le plancher envoyé au contrat intègre la taxe *mesurée* : un jeton taxé à 5 % passe avec 0,5 % de tolérance, là où un bot naïf échouerait. |
| **Envoi fiable** | Gaz estimé et plafonné, nonces gérés localement, remplacement automatique d'une transaction bloquée (+12,5 %), surveillance de toutes ses versions, échéance calée sur l'horloge de la chaîne. |
| **Bascule RPC** | Plusieurs nœuds : si l'un tombe ou limite les requêtes, la suite passe par le suivant. Vérification du chain id avant tout ordre. |
| **Automatismes** | `guetter` : attend l'ouverture d'une paire et achète dès que la liquidité suffit. `suivre` : revend à l'objectif, au stop ou au stop suiveur, sur la valeur nette de taxe. |
| **Journal** | Chaque ordre (confirmé, échoué, refusé, à blanc) dans SQLite, avec sa raison. |
| **Mode à blanc** | `--a-blanc` : tout est calculé, rien n'est envoyé. |

## Le détecteur de pièges, en détail

Le contrat [`Simulateur.sol`](contracts/Simulateur.sol) n'est **jamais déployé**. Gâchette injecte son bytecode à une adresse fictive grâce au *state override* d'`eth_call`, lui prête des BNB fictifs, et lui fait faire l'aller-retour complet sur le **vrai routeur**, avec le **vrai état** de la chaîne. Le nœud exécute tout en lecture seule : aucun frais, aucune trace.

```mermaid
sequenceDiagram
    participant G as Gâchette
    participant N as Nœud RPC
    participant S as Simulateur (injecté)
    participant R as Routeur PancakeSwap
    G->>N: eth_call + state override (code du simulateur, BNB fictifs)
    N->>S: simuler(routeur, jeton, WBNB)
    S->>R: achat (BNB → jeton)
    S->>S: jetons reçus vs annoncés → taxe à l'achat
    S->>R: revente (jeton → BNB)
    S->>S: BNB revenus vs annoncés → taxe à la revente
    S-->>G: résultat (ou raison de l'échec)
    Note over G: rien n'a été envoyé sur la chaîne
```

**Limite honnête :** un jeton qui traite différemment les contrats et les portefeuilles, ou dont le créateur change les règles après coup, peut passer ce test puis piéger plus tard. La simulation réduit fortement le risque, elle ne l'annule pas. C'est pourquoi `vendre` refait la simulation avant chaque revente (cas testé : revente bloquée *après* l'achat).

## Architecture

```mermaid
flowchart LR
    CLI[cli.py] --> EX[execution.py<br/>Exécuteur]
    STRAT[strategies.py<br/>guetter · suivre] --> EX
    EX --> M[marche.py<br/>cotation]
    EX --> SIM[simulation.py<br/>anti-piège]
    EX --> GF[garde.py<br/>garde-fous]
    EX --> ENV[Envoyeur<br/>nonce · gaz · relances]
    EX --> J[(journal.py<br/>SQLite)]
    M & SIM & ENV --> RPC[rpc.py<br/>bascule multi-nœuds]
```

Parcours d'un achat : **cotation → simulation → garde-fous → minimum accepté → estimation du gaz → envoi → relance si besoin → lecture du reçu → journal**.

## Installation

```bash
git clone https://github.com/joelbroutin/gachette && cd gachette
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Essai sur le testnet (faux BNB)

1. Crée un portefeuille **dédié au testnet** (jamais celui qui contient du vrai argent).
2. Récupère des BNB de test via l'un des robinets listés dans la doc officielle : <https://docs.bnbchain.org/bnb-smart-chain/developers/faucet/>.
3. Donne la clé à Gâchette **par variable d'environnement uniquement** :

```bash
export GACHETTE_CLE_PRIVEE="0x..."   # jamais dans un fichier versionné, jamais sur GitHub

gachette infos                                  # connexion, routeur, bloc
gachette cotation 0xJETON --bnb 0.01
gachette verifier 0xJETON --bnb 0.01            # gratuit, aucune clé nécessaire
gachette acheter  0xJETON --bnb 0.01 --a-blanc  # tout calculer sans envoyer
gachette acheter  0xJETON --bnb 0.01
gachette vendre   0xJETON --pourcent 100
gachette guetter  0xJETON --bnb 0.01 --liquidite-min 1
gachette suivre   0xJETON --entree 0.01 --objectif 50 --stop 20 --suiveur 15
gachette journal
```

La liquidité est rare sur le testnet. Le plus simple pour une démo : crée **ton propre jeton** et ouvre sa paire, sain, taxé ou piégé.

```bash
python scripts/creer_jeton_testnet.py --bnb 0.05                       # jeton sain
python scripts/creer_jeton_testnet.py --bnb 0.05 --taxe-vente 8        # jeton taxé
python scripts/creer_jeton_testnet.py --bnb 0.05 --piege               # piège de démonstration
```

Les garde-fous se règlent par variables d'environnement (voir [`.env.example`](.env.example)). Arrêt d'urgence : `touch ARRET` ; plus aucun ordre ne part tant que le fichier existe.

Le réseau principal (`--reseau mainnet`) existe, avec la simulation rendue obligatoire et un plafond de gaz serré. Ce projet reste une démonstration technique : aucune promesse de gain, et le trading de jetons récents est extrêmement risqué.

## Tests

37 tests, dont une vingtaine de bout en bout sur une vraie chaîne EVM locale ([anvil](https://book.getfoundry.sh/anvil/)) où sont déployés WBNB, l'usine et le routeur v2, puis des jetons réglables : **sain**, **taxé** et **piège**.

```bash
npm ci                 # contrats Uniswap v2 compilés (tests uniquement) + solc
pytest -q              # anvil doit être dans le PATH (Foundry)
python scripts/demo_locale.py   # la démonstration complète, en local
```

Ce qui est vérifié, entre autres :
- la cotation locale est identique au routeur, au wei près ;
- les taxes mesurées correspondent aux taxes programmées (5 % et 8 %) ;
- un piège est refusé **sans qu'aucun BNB ne soit dépensé** ;
- sans mesure de la taxe, l'ordre est stoppé dès l'estimation (nonce intact, rien payé) ;
- minage coupé : la transaction est remplacée plus cher et **un seul** nonce est consommé ;
- premier RPC hors service : bascule transparente sur le second ;
- frais mal configurés : les vrais frais du routeur sont retrouvés ;
- `guetter` achète au bloc où la liquidité arrive ; `suivre` vend à l'objectif et au stop suiveur.

Un détail trouvé grâce aux tests : le premier échange d'une paire dans un nouveau bloc écrit ses cumuls de prix (~40 000 gaz) que l'estimation, faite dans le bloc précédent, n'avait pas comptés. D'où une réserve fixe ajoutée à chaque limite de gaz (le gaz non consommé n'est jamais facturé).

## Sécurité

- La clé privée n'est lue que depuis `GACHETTE_CLE_PRIVEE` ; elle n'est jamais écrite, affichée ni journalisée.
- `.env`, `*.key`, les journaux et le fichier `ARRET` sont exclus de git.
- Approbations au montant exact par défaut (l'approbation illimitée est une option explicite).
- Les clés présentes dans les tests et la démo sont les comptes de développement **publics** d'anvil, sans aucune valeur.

## Licence

MIT. Les contrats Uniswap v2 utilisés pour les tests sont téléchargés via npm (licence GPL-3.0) et ne sont pas inclus dans ce dépôt.
