# GXY

GXY récupère les rapports **13F-HR** que les grands gestionnaires américains déposent sur
EDGAR (SEC), les stocke en local, analyse leurs mouvements et en tire des indices synthétiques
d'actions, le tout depuis une interface web qui tourne sur votre machine.

C'est un projet personnel d'apprentissage et de démonstration du traitement de données, pas un
outil professionnel. Feel free to fork!

## Démarrage rapide

Il faut Python 3.11 ou plus, [uv](https://docs.astral.sh/uv/), Node 22 ou plus et un clone git
complet. Les commandes se lancent à la racine du projet.

```sh
uv sync
uv run gxy demo                                  # données d'exemple tirées de l'historique git
(cd frontend && npm install && npm run build)
uv run gxy serve                                 # http://127.0.0.1:8000
```

La démonstration n'interroge pas EDGAR. Les indices ont besoin de cours, demandés à Yahoo
Finance au premier calcul puis gardés en cache.

En développement : `uv run gxy serve` dans un terminal, `npm run dev` dans `frontend/` dans un
autre (Vite relaie `/api` vers le port 8000).

Autres commandes : `uv run gxy --help` (liste, recherche, collecte, import de XML, indices).

## Collecter depuis EDGAR

La SEC exige un contact avec chaque requête. Il est lu uniquement dans l'environnement :

```sh
export GXY_SEC_CONTACT="votre-nom votre-adresse@exemple.org"
uv run gxy ingest 1067983 --limit 8              # ou la page « Collecte »
```

La base est `data/gxy.db` (variable `GXY_DB` pour la placer ailleurs).

## Architecture

- `src/gxy/` : client EDGAR, lecture des XML, stockage SQLite, analyses, indices, puis l'API
  FastAPI et la ligne de commande.
- `frontend/` : interface Vite + React + TypeScript.
- Tests sans réseau : `uv run pytest`, et `npm test` dans `frontend/`.

L'API n'écoute que sur 127.0.0.1 et n'est pas faite pour être exposée.

## Limites connues

- Un 13F ne montre que les positions **longues** sur titres américains cotés : ni ventes à
  découvert, ni liquidités, ni la plupart des actifs étrangers.
- Il est publié jusqu'à **45 jours** après la fin du trimestre.
- Les divisions d'actions sont **devinées** (nombre d'actions et prix implicite) : « Division
  probable » peut se tromper.
- Les tickers viennent d'une liste de la SEC ; un ticker **réattribué** à une autre société peut
  donner de faux cours. Les titres sans ticker ou sans cours sont exclus des indices (voir le
  taux de couverture).
- **Rien ici n'est un conseil en investissement**, et aucun résultat n'est garanti.
