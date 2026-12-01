# ActuMonde

Agrégateur d'actualités (onglets Monde et France). Python 3.9+, aucune dépendance obligatoire
(Python 3.10+ pour `truststore`).

## Lancer

    python app.py --check     # teste les sources
    python app.py             # puis ouvrir http://localhost:8000

Sous Linux, utiliser `python3`.

Options : `--port 8080`, `--interval 10` (minutes), `--host 0.0.0.0` (accès depuis le réseau local,
sans authentification ni HTTPS : ne pas exposer sur Internet tel quel).

## Docker

    docker compose up -d --build

Puis ouvrir http://localhost:8000.

## Erreur CERTIFICATE_VERIFY_FAILED (Windows)

    python -m pip install -r requirements.txt

## Sources

Modifier `sources.json` (`zone` : `monde` ou `france`). Relu à chaque mise à jour.
Les articles sont gardés 30 jours dans `cache.json`.

## Limites

- Catégories attribuées par mots-clés : il y aura des erreurs de classement.
- Dossiers regroupés selon les mots communs des titres.
- Pas de résumé par IA.

## Tests

    python -m unittest discover tests

## Crédits

Idées de fonctionnalités inspirées de [NewsAI](https://github.com/neosoda/news) par neosoda.
Aucun code n'en est repris.
