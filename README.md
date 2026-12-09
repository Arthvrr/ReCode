<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="logos/recode-logo-dark.svg">
    <img src="logos/recode-logo-light.svg" alt="Logo ReCode" width="96">
  </picture>
</p>

# ReCode

ReCode refait automatiquement le site web d'un petit commerce à partir de son ancien site.
On lui donne une URL, il produit un nouveau site moderne (HTML, CSS, JS, responsive) qui reprend
fidèlement tout le contenu de l'ancien : textes, photos, logo, horaires, coordonnées, réseaux sociaux,
mentions légales.

```bash
recode https://www.linspiration.be
```

Le travail est fait par **trois agents IA**, enchaînés par un **orchestrateur** en Python.
Les agents peuvent tourner avec **Claude** (via le [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/overview), par défaut)
ou avec **Gemini** (via le SDK `google-genai`) : `--provider gemini`.

---

## Installation

Il faut Python 3.10 ou plus récent.

```bash
cd ReCode
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Ensuite, il faut la clé API du fournisseur choisi :

- Claude : `ANTHROPIC_API_KEY` (à créer sur https://platform.claude.com, section *API keys*) ;
- Gemini : `GEMINI_API_KEY` (à créer sur https://aistudio.google.com/apikey).

```bash
cp .env.example .env      # puis colle ta clé dans .env
# ou : export GEMINI_API_KEY=...
```

Le fichier `.env` est ignoré par git : la clé ne part jamais sur GitHub.

## Utilisation

```bash
recode https://www.linspiration.be                    # tout le pipeline, avec Claude
recode https://www.linspiration.be --provider gemini  # avec Gemini (modèle gemini-3.8-flash par défaut)
recode https://www.linspiration.be --start-at build   # rejoue à partir du Builder (garde le crawl et content.json)
recode https://www.linspiration.be --start-at verify  # relance seulement la boucle de vérification
recode https://www.linspiration.be --max-rounds 2 --max-budget 5   # moins de tours, plafond de 5 $ par agent
recode https://www.linspiration.be --push             # + pousse le site dans un repo GitHub PRIVÉ (via gh)
recode https://www.linspiration.be --live             # + tableau de bord en direct dans le navigateur
recode https://www.linspiration.be --reviews          # + avis Google (clé GOOGLE_PLACES_API_KEY dans .env)
recode https://www.linspiration.be --show             # revoit le tableau de bord d'un lancement passé
```

Avec `--live`, une page s'ouvre sur http://127.0.0.1:8765 : les 3 agents, ce qu'ils font en ce moment,
le fil de leurs actions, le site qui se construit sous tes yeux, les photos, les tours de vérification,
les coûts. Bouton clair / sombre en haut à droite. À la fin, la page reste ouverte jusqu'à Ctrl+C.

Pour voir le résultat : ouvre `output/linspiration-be/site/index.html` dans ton navigateur
(ou `python3 -m http.server -d output/linspiration-be/site 8000` puis http://localhost:8000).

Tests (gratuits, sans IA) : `python -m pytest`

---

## Architecture

```
            ┌───────────── ORCHESTRATEUR (orchestrator.py, du Python normal) ─────────────┐
            │                                                                             │
  URL ──►  [1a. Crawler] ──► raw/ ──► [1b. Agent Scanner] ──► content.json ──► [2. Agent Builder] ──► site/
           (code, pas d'IA)           (lit, comprend, classe)                    (écrit HTML/CSS/JS)     │
                                                                                     ▲                  │
                                                                         problèmes   │                  ▼
                                                                                     └──── [3. Agent Vérificateur]
                                                                                           (contrôles auto + IA,
                                                                                            max 3 tours)
```

Les agents ne se parlent jamais directement : ils communiquent **par des fichiers**.
Chaque étape lit des fichiers et en écrit d'autres. C'est simple à comprendre, on peut
ouvrir chaque fichier intermédiaire pour voir ce qui s'est passé, et on peut rejouer une étape
seule (`--start-at`).

### Ce que produit un lancement

```
output/linspiration-be/
├── raw/                  # 1a. Crawler : l'ancien site tel quel
│   ├── pages/*.html      #     HTML brut de chaque page
│   ├── pages/*.txt       #     texte visible de chaque page
│   ├── images/           #     toutes les images (logo, photos, fonds CSS, favicon)
│   └── crawl.json        #     inventaire : pages, images, liens tel:/mailto:, réseaux sociaux, JSON-LD
├── content.json          # 1b. Scanner : toutes les infos du commerce, structurées
├── content.md            #     la même chose en Markdown (comme ton contenu_pour_ia.md)
├── site/                 # 2.  Builder : LE NOUVEAU SITE
│   ├── index.html, ...
│   ├── styles.css, script.js
│   └── assets/img/
├── reports/round-N.json  # 3.  Vérificateur : problèmes trouvés à chaque tour
├── logs/*.jsonl          #     journal de chaque agent (chaque outil utilisé)
├── REPORT.md             #     résumé final lisible
└── summary.json          #     coûts, durée, problèmes restants
```

### Les fichiers du code

| Fichier | Rôle | IA ? |
|---|---|---|
| `recode/cli.py` | La commande `recode <url>` : lit les options, lance l'orchestrateur | non |
| `recode/orchestrator.py` | Enchaîne les étapes et pilote la boucle vérification → correction | non |
| `recode/crawler.py` | Parcourt le site, télécharge pages et images | non |
| `recode/agents/base.py` | Brique commune : `run_agent()` choisit le fournisseur d'IA | — |
| `recode/agents/claude_backend.py` | Moteur Claude : le Claude Agent SDK fournit boucle et outils | — |
| `recode/agents/gemini_backend.py` | Moteur Gemini : boucle et outils écrits à la main | — |
| `recode/agents/scanner.py` | Agent 1 : transforme `raw/` en `content.json` | oui |
| `recode/agents/builder.py` | Agent 2 : écrit le site à partir de `content.json`, et le corrige | oui |
| `recode/agents/verifier.py` | Agent 3 : compare ancien site / nouveau site, liste les problèmes | oui |
| `recode/images.py` | Doublons et miniatures des photos (Python), puis un petit agent par photo pour la décrire | en partie |
| `recode/checks.py` | Contrôles automatiques : ancrage de content.json dans l'ancien site, coordonnées, horaires... | non |
| `recode/live/events.py` | Le « bus d'événements » : chaque étape publie ce qu'elle fait (et l'écrit dans `events.jsonl`) | non |
| `recode/live/server.py` | Petit serveur web local (sans dépendance) : sert la page et pousse les événements en direct (SSE) | non |
| `recode/live/dashboard.html` | La page du tableau de bord (HTML + CSS + JS, un seul fichier) | non |
| `recode/publish.py` | Option `--push` : crée un repo GitHub privé avec le site | non |

---

## Les idées importantes (celles à expliquer en entretien)

### 1. Ne mettre de l'IA que là où il faut du jugement

Télécharger un site est mécanique : du code classique le fait mieux (rapide, gratuit, toujours
pareil). L'IA intervient pour ce qui demande de **comprendre** : quelle photo est un doublon,
quel texte est une info du commerce et lequel est un menu, comment présenter tout ça joliment,
est-ce qu'une phrase du nouveau site est inventée.

### 2. Qu'est-ce qu'un agent, concrètement ?

Un agent, c'est le modèle placé dans une boucle : il lit sa consigne, choisit un outil (lire un
fichier, écrire un fichier, chercher un mot), voit le résultat, et recommence jusqu'à avoir fini.
Le Claude Agent SDK fournit cette boucle et les outils ; on définit pour chaque agent :

- **son rôle** : le *system prompt* (voir `SYSTEM_PROMPT` dans chaque fichier d'agent) ;
- **ses outils**, selon le principe du moindre privilège :
  - Scanner et Vérificateur : `Read`, `Glob`, `Grep` (lecture seule) ;
  - Builder : en plus `Write` et `Edit`, mais seulement dans `site/` ;
- **le format de sa réponse** quand du code doit la relire.

### 2 bis. Deux moteurs, une seule interface

Les trois agents appellent `run_agent(...)` sans savoir quel modèle tourne derrière.

- **Claude** (`claude_backend.py`) : le Claude Agent SDK fournit tout, la boucle *et* les outils
  (`Read`, `Write`, `Edit`, `Glob`, `Grep`). Peu de code, beaucoup de choses gérées pour toi.
- **Gemini** (`gemini_backend.py`) : l'API Gemini ne fait qu'une chose, répondre à un message,
  éventuellement en demandant un outil. La boucle (`while` : appeler le modèle → exécuter les outils
  demandés → renvoyer les résultats) et les outils eux-mêmes sont écrits à la main, avec les mêmes
  noms que chez Claude pour que les prompts marchent tels quels. **C'est le fichier à lire pour
  comprendre ce qu'est un agent sous le capot.**

C'est aussi une bonne question d'entretien : *framework d'agent* (beaucoup offert, moins de contrôle)
contre *boucle maison* (plus de code, contrôle total).

### 3. Les sorties structurées

Le Scanner et le Vérificateur ne répondent pas en texte libre : ils doivent rendre un JSON
conforme à un schéma (`CONTENT_SCHEMA`, `ISSUES_SCHEMA`). Le SDK refuse une réponse qui ne
respecte pas le schéma. Le code Python peut donc s'y fier sans deviner (par exemple compter les
problèmes « bloquants » pour décider de relancer le Builder).

### 4. Un garde-fou par hook

Dans `agents/base.py`, un *hook* `PreToolUse` est appelé avant chaque écriture de fichier.
S'il vise un fichier hors de `site/`, il refuse. Même si l'agent se trompe, il ne peut pas
abîmer les données d'entrée (`raw/`, `content.json`).

### 5. La boucle d'auto-correction (le côté vraiment « agentique »)

```
tour 1 : Vérificateur → 5 problèmes → Builder corrige
tour 2 : Vérificateur → 1 problème  → Builder corrige
tour 3 : Vérificateur → 0 problème  → fin
```

L'orchestrateur s'arrête dès qu'il ne reste aucun problème *bloquant* ou *important*, ou après
3 tours (pour ne pas boucler ni dépenser sans fin). Les problèmes restants sont dans `REPORT.md`.

### 6. Vérifier en deux couches

- **Contrôles automatiques** (`checks.py`) : chaque téléphone, e-mail, morceau d'adresse et
  horaire est-il présent ? Y a-t-il un numéro ou un e-mail qui n'existe pas sur l'ancien site
  (invention) ? Les images référencées existent-elles ? Ces contrôles sont gratuits et infaillibles.
- **Agent Vérificateur** : relit tout avec jugement (textes oubliés, légendes inversées,
  affirmations inventées du genre « 20 ans d'expérience »).

Il compare avec **l'ancien site** (`raw/`) et pas seulement avec `content.json` : si le Scanner
a oublié quelque chose, le Vérificateur peut encore le rattraper.

### 6 bis. L'ancrage : chaque texte doit exister sur l'ancien site

Leçon du premier lancement : le Scanner avait « résumé » les légendes des photos en une
description du commerce qui n'existait pas, et toute la chaîne l'a crue (une erreur en amont se
propage). Désormais le Scanner doit fournir une **citation exacte** (`source_quote`) pour chaque
service ou fait, et Python retire de `content.json` tout texte introuvable mot pour mot sur
l'ancien site (`ground_content()` dans `checks.py`). Ce qui a été retiré est listé dans `REPORT.md`.

Le Builder peut **enrichir** le site (carte, boutons d'appel, statut ouvert/fermé, mise en page,
titres neutres), mais jamais ajouter un **fait** sur le commerce.

### 6 ter. Économiser les tokens sans perdre en qualité

Un agent renvoie toute sa conversation au modèle à chaque tour : ce qui entre tôt dans
l'historique est payé à chaque tour suivant. D'où :
- les photos sont décrites **une par une** par de petits agents de 2 tours (miniatures 800 px),
  et le Scanner ne reçoit que les descriptions ;
- les données utiles (textes des pages, `content.json`, résumé du nouveau site) sont **mises
  directement dans la consigne**, au lieu d'être cherchées outil par outil ;
- avec Gemini, les **lectures périmées** d'un fichier (relu ou modifié depuis) sont effacées de
  l'historique ;
- le coût et la part servie par le **cache** (10 fois moins chère) sont affichés pour chaque agent.

### 7. Séparer les agents évite les biais

Le Builder ne voit jamais l'ancien site, seulement `content.json`. Il ne peut pas recopier la
vieille mise en page, et tout ce qu'il affiche passe par des données vérifiables.
Le Vérificateur n'a pas écrit le site : il n'a pas de raison de « se défendre ».

### 7 bis. Éviter le « site fait par une IA »

Sans consigne, un modèle produit toujours le site moyen qu'il a vu mille fois (même police,
même héros centré, mêmes cartes à ombre) : tous les sites se ressembleraient. `design.py`
donne au Builder une **direction artistique** différente par site (7 au choix : éditorial,
affiche de bistrot, artisan, graphique, boutique, néo-rétro, classique), choisie à partir du
nom de domaine, et une **palette tirée du logo** du commerce (Pillow). Le Builder a aussi une
liste de « signes d'IA » à éviter. Forcer une direction : `--design affiche`.

### 7 ter. Le mail au commerçant, sans IA

Quand le site est fini, le tableau de bord affiche le mail de prospection prêt à relire :
`outreach.py` remplit ton modèle (`recode/templates/email_prospection.txt`, ou ta version
`email_template.txt` à la racine) avec le nom du commerce, son adresse e-mail, son domaine et
le lien du nouveau site. Pas d'IA : le texte est le tien, c'est gratuit et prévisible.
Trois boutons : copier, ouvrir dans ta messagerie, ou envoyer directement (Gmail avec un
« mot de passe d'application »). L'envoi demande une confirmation, n'est possible qu'une
fois par commerce (`email_sent.json`) et est protégé par un jeton secret : un autre site
ouvert dans ton navigateur ne peut pas déclencher d'envoi à ta place (protection CSRF).

### 7 quater. Les avis Google : une API, pas un agent

`reviews.py` appelle l'API officielle Google Places (copier les avis depuis Google Maps est
interdit) : il trouve la fiche du commerce (nom + adresse, en vérifiant le code postal pour
éviter un homonyme), puis récupère la note, le nombre d'avis et jusqu'à 5 avis. On garde les
4-5 étoiles avec un texte, mot pour mot. Le Builder les affiche avec l'auteur et la mention
Google ; le Vérificateur contrôle qu'aucun avis n'a été modifié. Pas d'IA pour aller chercher
des données qu'une API fournit proprement.

### 8. Rendre les agents observables

Un agent qui tourne 10 minutes sans rien montrer, c'est une boîte noire. Chaque module appelle
`emit("tool_call", agent=..., tool="Write", target="site/index.html")` : un simple événement.
Le bus les garde en mémoire, les écrit dans `events.jsonl` et les pousse au navigateur par
**Server-Sent Events** (une connexion HTTP qui reste ouverte, le serveur y écrit une ligne par événement).
Le code des agents ne sait rien de la page : on pourrait brancher demain un autre affichage
(Slack, logs, monitoring) sur les mêmes événements. C'est ce qu'on appelle l'**observabilité** ;
en production on utilise des outils comme LangSmith, Langfuse ou OpenTelemetry pour la même chose.

---

## Vérificateur visuel (Playwright)

Le vérificateur texte lit le HTML : il ne voit pas qu'un numéro de téléphone passe sur deux lignes
ou qu'une photo est floue. À chaque tour de vérification, ReCode ouvre donc le site dans un vrai
navigateur (Chromium, via Playwright), en largeur téléphone (375 px), tablette (768 px) et ordinateur (1280 px) :

1. **Contrôles automatiques, sans IA** (`recode/visual.py`) : page qui déborde sur le côté, lien du menu,
   bouton, téléphone ou prix coupé sur plusieurs lignes, image cassée ou agrandie au-delà de sa taille
   réelle (floue), erreur JavaScript.
2. **Un agent qui regarde les captures** (`visuel-N`) comme un directeur artistique : alignements,
   galeries avec des trous, contrastes, hiérarchie, finitions.

Il tourne **en parallèle** du vérificateur texte ; ses défauts rejoignent le même rapport, que le
Builder corrige au tour suivant. Les captures sont dans `reports/captures-tour-N/` et sur le tableau de bord.

```bash
pip install -e ".[visual]"
playwright install chromium
```

Sans Playwright, ReCode continue sans vérification visuelle. `--no-visual` la désactive.
Coût estimé : environ 0,10 à 0,30 $ par tour (12 à 20 captures).

## Retouches par chat (dans le tableau de bord)

Quand le site est fini, une zone de chat apparaît entre le rapport et l'e-mail. Tu écris
« mets la carte avant la galerie » ou « le vert du bandeau est trop vif », et :

1. ReCode garde une copie du site (bouton **Annuler la dernière retouche**) ;
2. un agent **retouche** (le Builder, mêmes règles, écriture limitée à `site/`) fait seulement ce qui est demandé ;
3. les contrôles sans IA repassent (coordonnées, inventions, mise en page dans un vrai navigateur) ;
   si la retouche a créé un **nouveau** problème grave, le Builder le corrige aussitôt ;
4. la réponse s'affiche dans le chat, l'aperçu se recharge, la retouche est notée dans `REPORT.md`.

Seul le Builder travaille : le Scanner a déjà extrait les données et le grand Vérificateur coûte cher.
C'est du **human-in-the-loop** : un humain relit et corrige le travail des agents avant l'envoi.

Aucune info inventée : pour ajouter un fait absent de l'ancien site (« on fait aussi des plats à
emporter »), coche **Info confirmée par le commerçant**. Le fait est alors rangé dans `content.json`
(`merchant_facts`) et accepté par les vérifications.

Le chat marche à la fin d'un lancement avec `--live`, ou plus tard avec `recode <site> --show`
(qui reprend automatiquement l'IA utilisée pour ce site). Historique : `chat.json` ; copies : `versions/`.

## Mode économique `--flex` (Gemini)

```bash
recode https://www.exemple.be --provider gemini --flex
```

Les agents passent par le niveau **Flex** de Gemini : **50 % moins cher**, mais chaque réponse du modèle
prend de 1 à 15 minutes au lieu de quelques secondes. Un lancement complet dure donc plusieurs heures :
parfait pour la nuit. Si les serveurs Flex de Google sont saturés, ReCode réessaie, puis refait cet
appel au tarif normal plutôt que d'échouer. Sans `--flex`, tout tourne au tarif normal, en quelques secondes par réponse.
Les retouches du chat ne passent jamais en Flex (tu attends la réponse).

Pourquoi Flex et pas la vraie « Batch API » ? La Batch API (Gemini comme Anthropic, -50 % aussi)
traite des requêtes **isolées** en différé, jusqu'à 24 h. Or nos agents font des dizaines d'allers-retours
(le modèle demande un outil, on lui répond, il continue) : chaque aller-retour attendrait son tour.
Flex donne la même remise en gardant la conversation. Avec `--provider claude`, `--flex` est refusé.

## Lancer ReCode sur GitHub Actions (en plus de ton Mac)

Le lancement sur ton Mac (`recode <url>`) ne change pas. En plus, le workflow
`.github/workflows/recode.yml` fait tourner les mêmes agents sur un ordinateur de GitHub :

1. **Une seule fois** : dans le repo ReCode sur github.com, *Settings → Secrets and variables → Actions* :
   - onglet **Secrets** : `GEMINI_API_KEY` (et `GOOGLE_PLACES_API_KEY` pour les avis Google) ;
   - onglet **Variables** : `RECODE_URL`.
2. **Pour un site** : mets son adresse dans la variable `RECODE_URL`, puis *Actions → ReCode → Run workflow*
   (case « Flex » cochée par défaut : -50 %, plusieurs heures). Si `RECODE_URL` est vide, rien ne se lance.
3. **Le résultat** : sur la page du lancement, un résumé (coût, problèmes, rapport) et un zip au nom du site.
   Sur ton Mac : `gh run download <id> -n <site> -D output` puis `recode <url> --show`
   (tableau de bord complet, chat de retouches, e-mail). Le zip est gardé 7 jours.

Garde le repo ReCode **privé** : les zips et journaux d'un repo public sont visibles par tous.

## Publier le site (ton feu vert)

```bash
recode https://www.restaurant-au-tracteur.com --publish
```

Crée le repo **public** `restaurant-au-tracteur` sur ton compte GitHub, y pousse le site et active
**GitHub Pages** : le site est en ligne sur `https://<toi>.github.io/restaurant-au-tracteur/` en une à deux
minutes, et ce lien remplace automatiquement `{site_url}` dans le mail. Aucun agent n'est relancé. Après des
retouches, relance la même commande : le repo est mis à jour et Pages republie tout seul. Sur le plan gratuit
de GitHub, Pages n'existe que pour les repos publics ; le site garde sa balise `noindex` (absent de Google).
Il faut `gh` installé et connecté (`brew install gh && gh auth login`).

## Captures en pièces jointes du mail

À la fin de chaque lancement (et après chaque retouche), ReCode prend une capture du haut de **chaque page**
du site (format ordinateur, 1440×900) et une de l'accueil sur téléphone, dans le dossier `apercu/`.
Elles s'affichent sous le mail dans le tableau de bord et partent en pièces jointes quand tu cliques
« Envoyer » (case « Joindre les captures »). Nécessite la vérification visuelle (Playwright).

## Suivi des commerces

Tout en bas du tableau de bord (raccourci « Suivi des commerces » en haut), ou seul avec `recode --suivi`. Tu ajoutes toi-même
chaque commerce et tu coches chaque étape (À faire → Site généré → Contacté → Relance → En discussion →
Gagné (payé) / Perdu) : la date du jour s'inscrit (modifiable) et ça dessine sa ligne du temps. Notes et lien
de l'aperçu par commerce. Un badge « à relancer » apparaît 7 jours après « Contacté » sans suite. Rien n'est
coché automatiquement. Tout est dans `output/suivi.json`.

## Coûts et durée

Avec Claude, chaque agent affiche son coût en dollars, et `summary.json` fait le total.
Avec Gemini, ReCode affiche le nombre de tokens (le prix dépend de ton offre Google ; voir ton tableau de bord AI Studio).
Pour un petit site de 2 à 5 pages, compte quelques dollars et une dizaine de minutes
(le Builder est l'étape la plus longue). `--max-budget` plafonne la dépense de chaque agent,
et `--model` permet d'essayer un autre modèle (par ex. `--model claude-sonnet-5-5`, ou `--provider gemini --model gemini-4-argon`).
`--max-budget` ne fonctionne qu'avec Claude.

## Limites connues de la V1

- Seul le site lui-même est parcouru. Les photos de la page Facebook (comme celles de ton
  `fb_images/` pour L'Inspiration) ne sont pas récupérées.
- Les sites construits entièrement en JavaScript (Wix récents, etc.) peuvent sortir presque vides
  du crawler : il faudrait un vrai navigateur (Playwright).
- Si un agent échoue (clé API invalide, budget dépassé...), le pipeline s'arrête avec un message ;
  on peut reprendre avec `--start-at`.

## Prochaines étapes

- **V2 : exécution dans le cloud** avec GitHub Actions (`recode --cloud <url>`), Mac fermé.
- Mise en ligne via GitHub Pages, seulement après accord du commerçant.

---

## Le logo

Le logo (`logos/`) représente **le réseau d'agents** de ReCode : au centre, l'orchestrateur, marqué de
l'étincelle ✦ (le symbole courant de l'IA), relié à trois agents aux couleurs du tableau de bord :
indigo pour le Scanner, ambre pour le Builder, vert pour le Vérificateur. Le triangle autour montre que
les agents travaillent ensemble sur le même site, via l'orchestrateur.

| Fichier | Usage |
|---|---|
| `recode-logo.svg` | s'adapte tout seul au mode clair ou sombre du système (favicon) |
| `recode-logo-light.svg` | R foncé, pour fond clair |
| `recode-logo-dark.svg` | R clair, pour fond sombre |
| `recode-logo-mono.svg` | une seule couleur (`currentColor`), étincelle évidée, pour du texte ou un tampon |
