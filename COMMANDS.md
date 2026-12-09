# ReCode : les commandes à retenir

Toutes les commandes se lancent depuis le dossier ReCode, environnement activé :

```bash
cd ~/Documents/Aarthur/Code/ReCode
source .venv/bin/activate
```

## Installer / mettre à jour

```bash
pip install -e ".[visual,dev]"      # ReCode + vérificateur visuel + tests
playwright install chromium         # le navigateur des captures (une seule fois)
pytest -q                           # lancer les tests
```

## Refaire un site

```bash
recode https://www.restaurant-au-tracteur.com --provider gemini --live
```

| Option | Ce qu'elle fait |
|---|---|
| `--provider gemini` | utiliser Gemini (sinon Claude par défaut) |
| `--live` | ouvre le tableau de bord tout seul et le garde ouvert à la fin (chat de retouches, e-mail) |
| `--reviews` | ajoute les avis Google (clé `GOOGLE_PLACES_API_KEY` dans `.env`) |
| `--flex` | mode économique Gemini : -50 %, mais plusieurs heures (idéal la nuit) |
| `--max-budget 3` | plafond de dépense en $ par agent |
| `--max-rounds 3` | tours max de la boucle Vérificateur ↔ Builder |
| `--design editorial` | forcer un style : `editorial`, `affiche`, `artisan`, `graphique`, `boutique`, `neo-retro`, `classique` |
| `--no-visual` | sans vérification visuelle (captures + agent qui les regarde) |
| `--model <nom>` | changer de modèle (défaut Gemini : `gemini-3.8-flash`) |
| `--max-pages 40` | nombre max de pages lues sur l'ancien site |
| `--port 8765` | port du tableau de bord |
| `--out output` | dossier de sortie |

Sans `--live`, le tableau de bord tourne quand même : son adresse s'affiche au lancement.

## Reprendre sans tout refaire

Les étapes : `crawl` → `scan` → `build` → `verify`. On réutilise les fichiers déjà produits :

```bash
recode https://www.restaurant-au-tracteur.com --provider gemini --start-at verify   # revérifier + corriger
recode https://www.restaurant-au-tracteur.com --provider gemini --start-at build    # reconstruire le site
recode https://www.restaurant-au-tracteur.com --provider gemini --start-at scan     # réextraire les données
```

## Revoir, retoucher, envoyer

```bash
recode https://www.restaurant-au-tracteur.com --show
```

Rouvre le tableau de bord du dernier lancement (avec la même IA) : chat de retouches, rapport,
e-mail au commerçant avec les captures en pièces jointes, suivi des commerces tout en bas.

## Suivi des commerces seul

```bash
recode --suivi
```

## Publier le site (ton feu vert)

```bash
recode https://www.restaurant-au-tracteur.com --publish          # demande confirmation
recode https://www.restaurant-au-tracteur.com --publish --yes    # sans confirmation
```

Repo **public** `restaurant-au-tracteur` + GitHub Pages ; le lien se met dans le mail.
Relance la même commande après des retouches pour mettre le site en ligne à jour.
Garder seulement le code, en privé, sans rien mettre en ligne : `--push` (pendant un lancement).

## GitHub Actions (agents sur les serveurs de GitHub)

1. Sur github.com, repo ReCode : *Settings → Secrets and variables → Actions*
   (secret `GEMINI_API_KEY`, variable `RECODE_URL` = le site à faire).
2. *Actions → ReCode → Run workflow*.
3. Le lendemain, sur ton Mac :

```bash
gh run list --workflow recode.yml                    # retrouver l'identifiant du lancement
gh run download <id> -n <site> -D output             # ex. -n restaurant-au-tracteur-com
recode https://www.restaurant-au-tracteur.com --show
```

## Garder le Mac éveillé pendant un long lancement (mode --flex)

```bash
caffeinate -i recode https://www.restaurant-au-tracteur.com --provider gemini --flex
```

## Aide

```bash
recode --help
```
