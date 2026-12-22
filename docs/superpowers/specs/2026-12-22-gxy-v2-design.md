# GXY v2 : specs

But : projet perso de **démo**. Récupérer les 13F-HR des grands fonds sur EDGAR, les stocker, analyser les mouvements, en tirer des indices synthétiques, et piloter le tout depuis un frontend web local.

Non-buts : multi-utilisateur, déploiement public, conseil en investissement, temps réel, 13D/13G, rapports d'avant l'ère XML (mi-2013).
Échec même si ça tourne : des chiffres faux affichés sans avertissement, ou une démo inutilisable hors ligne.

## Approches
1. Prolonger les scripts existants : rapide, mais effets de bord à l'import et bugs d'identification.
2. **Retenue** : package Python testé + SQLite + FastAPI + Vite/React. Simple à lancer, sans service externe.
3. Postgres + file de tâches : disproportionné pour une démo locale.

## Contraintes globales
- Python >= 3.11, `uv`, layout `src/gxy/`, `pytest`, `ruff`. SQLite via `sqlite3` stdlib. Pas d'ORM. Dépendances : requests, pydantic, fastapi, uvicorn, yfinance (seulement dans le fournisseur de prix) ; dev : pytest, httpx, ruff.
- Docstrings, messages et UI en français ; identifiants de code en anglais.
- Aucun effet de bord à l'import. Aucun test ne touche le réseau.
- Aucune donnée personnelle dans le code, les tests, la doc ou les logs. Le contact exigé par la SEC vient UNIQUEMENT de la variable d'environnement `GXY_SEC_CONTACT` ; absente => erreur claire avant toute requête.
- Montants en dollars entiers. Dates ISO `YYYY-MM-DD`. CIK stocké en chaîne sans zéros de tête, comparé par égalité exacte, jamais par sous-chaîne.
- Un avertissement de qualité de données est stocké et affiché, jamais avalé.

## Spec 1 : Socle (`config.py`, `funds.py`)
- `pyproject.toml` remplace Pipfile et Pipfile.lock ; les anciens scripts racine sont supprimés une fois remplacés. Conserver `CIK_LIST_FULL.txt`, `FTD_LIST_UNIQUE.txt`, `json_data/`.
- `Settings` : `GXY_DB` (défaut `data/gxy.db`), `GXY_SEC_CONTACT`, chemin du fichier FTD. `data/` dans `.gitignore`.
- `funds.py` : registre de fonds suivis `Fund(cik, name, successor_ciks)`. Défauts : Berkshire Hathaway, Vanguard Group (102909), BlackRock (1364742), Bridgewater, Renaissance, Pershing Square, Scion, Vanguard Personalized Indexing (1767306, données hors ligne). Chaque CIK est vérifié dans `CIK_LIST_FULL.txt`. Recherche par nom : sous-chaîne insensible à la casse, renvoie des candidats, ne sélectionne jamais seule.

## Spec 2 : Collecte (`edgar.py`)
- `EdgarClient(session, contact, max_rps=5)` : limite de débit, timeout, retries avec backoff sur 429/5xx et erreurs réseau, 403 expliqué. Session, horloge et sleep injectables.
- `list_filings(cik)` : fusionne `filings.recent` et TOUTES les pages `filings.files`, dédoublonne par accession, garde `13F-HR` et `13F-HR/A`.
- `download(filing)` : une seule requête pour le `.txt` complet. Sélectionne en-tête et table d'après leur élément racine XML, pas leur position. Texte brut mis en cache dans `data/raw/<cik>/<accession>.txt` par écriture atomique.
- Les rapports sans XML sont comptés comme ignorés, sans faire échouer la collecte.

## Spec 3 : Parsing (`parser.py`, `models.py`)
- Namespaces quelconques (préfixés ou non). XML non fiable : utiliser `defusedxml` (dépendance ajoutée).
- `ParsedFiling` : accession, cik, form, period, filing_date, is_amendment, amendment_type (`RESTATEMENT`/`NEW HOLDINGS`/None), positions, warnings, totaux déclarés.
- Agrégation par `(cusip, put_call, share_type)` : somme de value et shares. CUSIP : 9 caractères, majuscules, zéros de tête conservés. Les options ne sont jamais mélangées aux actions.
- Unité : dépôt avant 2023-01-03 => milliers, multiplier par 1000 ; ensuite => dollars. Se baser sur la DATE DE DÉPÔT.
- Contrôles => warnings : nombre de lignes et valeur vs en-tête ; prix implicite médian aberrant (unité probablement fausse).

## Spec 4 : Stockage (`db.py`)
- Tables : `funds`, `filings` (accession PK, status `parsed|skipped|error`, warnings JSON), `positions` (PK accession, cusip, put_call, share_type), `securities` (cusip PK, ticker, name), `prices` (ticker, date, adj_close), `jobs`. Clés étrangères actives, WAL, `PRAGMA user_version`.
- Import d'un rapport transactionnel et idempotent.
- `effective_positions(cik, period, as_of=None)` : base = dernier 13F-HR ou RESTATEMENT déposé (<= as_of), plus les NEW HOLDINGS déposés après cette base.
- `ingest.py` : `ingest_fund(...)` avec callback de progression, un rapport en erreur n'arrête pas les autres ; `import_directory(...)` pour importer hors ligne des couples `<accession18>.xml` + `<accession18>-header.xml` (la date de dépôt vient de `json_data/`, sinon le rapport est refusé avec un message).

## Spec 5 : Analyse (`analysis.py`)
- Actions seules (`put_call=''`, `share_type='SH'`) ; les options sont un total séparé.
- Par trimestre : valeur, nombre de lignes, HHI, poids du top 10.
- Mouvements vs trimestre précédent disponible : `NEW`, `EXIT`, `ADD`, `REDUCE`, `HOLD` d'après le nombre d'actions, pas la valeur. Les divisions d'actions probables (ratio d'actions proche d'un ratio usuel et prix implicite inverse) sont marquées `SPLIT`. Un trimestre manquant entre les deux est signalé.
- Consensus : titres les plus détenus entre fonds sur une période.

## Spec 6 : Indices (`index.py`, `prices.py`)
- Indice = fonds (1..n), top N, pondération `value` ou `equal`. Plusieurs fonds : moyenne des poids de chaque fonds, pour que Vanguard n'écrase pas les autres.
- Aucun biais d'anticipation : rééquilibrage à la première séance STRICTEMENT après la date de dépôt, avec les positions connues à cette date (`as_of`).
- Base 100, poids dérivant entre deux rééquilibrages, cours ajustés, comparaison à SPY.
- Interface `PriceProvider` ; implémentation yfinance avec cache SQLite ; tests avec un faux fournisseur. Titre sans ticker ou sans cours : exclu, poids renormalisés, taux de couverture par rééquilibrage exposé.
- Sorties : série, rendement total, annualisé, volatilité, drawdown max.

## Spec 7 : CLI et API (`cli.py`, `jobs.py`, `api.py`)
- CLI `gxy` : `funds`, `search NOM`, `ingest CIK... [--limit N]`, `import-dir`, `show CIK`, `index`, `serve`, `demo`.
- `gxy demo` : extrait de l'historique git (commits `1abdce4^` et `9ce55f6^`, dossier `xml_forms13f/`) les rapports de Vanguard Group, BlackRock Inc. et Vanguard Personalized Indexing dans un dossier temporaire, puis les importe. Aucun accès à EDGAR. Historique absent => message clair.
- `serve` et `ingest` inscrivent les fonds par défaut en base s'ils manquent. Les rapports `skipped`/`error` d'une période sont visibles dans les avertissements.
- `gxy serve` écoute sur 127.0.0.1:8000, sert aussi `frontend/dist` s'il existe. Pas de shell ni d'arguments libres : l'API ne lance que des collectes de CIK validés. Vérification du Host et de l'Origin (localhost) contre les requêtes cross-site.
- Un seul job à la fois (409 sinon). Jobs persistés ; ceux restés `running` au démarrage passent en `error`.

### Contrat API (`/api`, JSON, erreurs `{"detail": "..."}`)
- `GET /status` -> `{sec_contact_configured: bool, funds: int, filings: int}`
- `GET /funds` -> `[{cik, name, filings, latest_period|null, latest_value|null}]`
- `GET /funds/search?q=` -> `[{cik, name}]` (20 max) ; `POST /funds {cik}` -> 201 fonds
- `POST /jobs {ciks: [str], limit: int|null}` -> 202 job ; 400 si contact absent ; 409 si job actif
- `GET /jobs` -> `[job]` récents d'abord ; `GET /jobs/{id}` -> `job`
- `job` = `{id, status: queued|running|done|error, ciks, done, total, message, log: [str], created_at, finished_at|null}`
- `GET /funds/{cik}/periods` -> `[{period, filing_date, value, positions, hhi, top10_weight, options_value, warnings: [str]}]` par période croissante
- `GET /funds/{cik}/holdings?period=&limit=&offset=` -> `{period, total, items: [{cusip, ticker|null, name, shares, value, weight}]}`
- `GET /funds/{cik}/moves?period=` -> `{period, previous_period|null, gap: bool, items: [{cusip, ticker|null, name, kind, shares_before, shares_after, value_before, value_after}]}`
- `GET /consensus?period=` -> `{period, items: [{cusip, ticker|null, name, funds, value}]}` ; period facultatif
- `POST /index {ciks, top_n, weighting: value|equal, start|null}` -> `{series: [{date, index, benchmark|null}], stats: {total_return, annualized, volatility, max_drawdown}, benchmark_stats|null, rebalances: [{date, coverage, constituents: [{ticker, name, weight}]}], warnings: [str]}`
- Poids, rendements et couverture sont des fractions (0.12 = 12 %).

## Spec 8 : Frontend (`frontend/`, Vite + React + TypeScript)
- Proxy dev `/api` -> 127.0.0.1:8000. npm, react-router, recharts ; CSS maison, thème clair/sombre, responsive, accessible au clavier.
- **Collecte** : choix des fonds, recherche et ajout, limite de rapports, lancement, progression et journal en direct (polling 1 s seulement pendant un job), historique. Contact SEC absent => explication, bouton désactivé.
- **Fonds** : évolution de la valeur et de la concentration, positions paginées, mouvements filtrables, sélecteur de période, avertissements de données visibles.
- **Indices** : formulaire, courbe vs SPY, statistiques, composition et couverture par rééquilibrage.
- États chargement, vide et erreur partout. Tests vitest sur le client API, le formatage et l'écran de collecte.

## Lots
A = specs 1-4 ; B = specs 5-6 ; C = spec 8 (contre le contrat) ; D = spec 7 et README. B et C en parallèle après A, puis D. Relecture entre les lots.
