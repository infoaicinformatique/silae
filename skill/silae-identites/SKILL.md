---
name: silae-identites
description: "Intègre dans n'importe quel projet un connecteur LÉGER et EN LECTURE SEULE vers la paie Silae (API REST mySilae Paie) pour récupérer l'identité des salariés actifs : matricule, civilité, nom, prénom, adresse, date et ville de naissance, téléphone, courriel, site/établissement, division, service, fonction, type de contrat, niveau-échelon, dates d'entrée et de sortie. Utilise ce skill dès qu'un projet doit lire des salariés, un annuaire, des effectifs ou des fiches du personnel depuis Silae — synchroniser Silae vers un SIRH, un annuaire, un badge, un outil de planning, n8n, un tableau de bord, une base ou un script — même si l'utilisateur dit seulement « récupérer les salariés de la paie », « brancher Silae » ou « les identités depuis Silae ». Le flux est à sens unique (Silae → extérieur) : ne s'utilise pas pour écrire dans Silae (heures, absences, création de salarié)."
---

# Connecteur d'identité Silae (lecture seule)

Ce skill apporte un connecteur éprouvé (`scripts/silae/`, Python, bibliothèque
standard + `openpyxl` pour l'export Excel) et la marche à suivre pour le
brancher dans un autre projet. Il a été construit contre la documentation
officielle Silae (silae-api.document360.io) ; les pièges rencontrés sont
consignés ici pour ne pas les redécouvrir.

## Trois règles qui ne se négocient pas

Elles valent quel que soit le mode d'intégration, y compris si tu réécris le
connecteur dans un autre langage. Explique-les à l'utilisateur s'il demande
de les assouplir : ce sont des choix délibérés du propriétaire des données.

1. **Sens unique : Silae → extérieur, jamais d'écriture dans Silae.** Toutes
   les fonctions Silae sont des `POST`, lectures comprises : le verbe HTTP ne
   protège donc de rien. La protection est une **liste fermée de chemins**
   (`LECTURES` dans `scripts/silae/api.py`), vérifiée avant même la demande
   de jeton. N'y ajoute un chemin qu'après avoir lu sa page de documentation
   en entier : `ListeSalarieEmplois`, qui a l'air d'une lecture, « initialise
   l'identifiant emploi » dans la fiche — c'est une écriture, elle est exclue.
   Côté Silae, la configuration d'accès API doit n'avoir que le groupe de
   fonctions **DATA001** (lectures) ; les écritures sont dans **MODIF01**.
2. **Liste blanche des données.** Les réponses Silae contiennent le NIR, la
   nationalité, le titre de séjour, le contact d'urgence, la surveillance
   médicale, le salaire et le taux horaire. Rien de cela n'est gardé
   (`_garde`, `_garde_carriere`). Ajouter un champ = l'ajouter à la liste
   blanche et au test qui vérifie que les secrets n'apparaissent pas. Le NIR
   en France a un usage légalement restreint (décret 2019-341) : ne l'ajoute
   pas sans que l'utilisateur ait confirmé la finalité.
3. **Une panne ne vide rien.** Une copie locale n'est remplacée que par une
   lecture complète et cohérente : liste absente de la réponse → erreur, pas
   liste vide ; zéro salarié alors que la copie en comptait → copie gardée.
   Un appel secondaire raté (fiche, carrière, axes) laisse le salarié avec
   des champs vides et compte l'incident, sans l'écarter.

## Choisir le mode d'intégration

Demande-toi d'abord où tournera le connecteur et qui consomme les données.

| Situation du projet | Mode | Ce que tu fais |
|---|---|---|
| Projet dans n'importe quel langage, ou outil no-code (n8n, Make, Power Automate), ou plusieurs consommateurs | **A. API HTTP** | Déployer le connecteur une fois (`python3 -m silae serveur`) et appeler `GET /salaries` depuis le projet |
| Projet Python qui veut les données en mémoire ou dans sa propre base | **B. Paquet embarqué** | Copier `scripts/silae/` dans le projet et appeler ses fonctions |
| Projet dans un autre langage qui ne peut pas dépendre d'un service | **C. Portage** | Réécrire en suivant `references/api-silae.md` et les trois règles |

Le mode A est le plus léger pour le projet client et garde un seul endroit
qui détient les secrets Silae : préfère-le quand tu hésites.

### Mode A — API HTTP

1. Déploie le connecteur sur une machine du réseau (voir « Installation »).
2. Synchronisation planifiée : `python3 -m silae synchronise-si-du` toutes
   les heures (systemd timer ou cron) ; il ne contacte Silae qu'une fois par
   jour, une heure après un échec, jamais entre 1 h et 5 h (maintenance Silae).
3. `python3 -m silae serveur` (ou le service systemd) ; jeton dans
   `SILAE_API_JETON` (24 caractères minimum, sinon refus de démarrer).
4. Dans le projet client : `GET /salaries` avec `Authorization: Bearer …`.
   Contrat complet, exemples curl / Python / JavaScript / n8n :
   `references/api-http.md`.

L'API écoute sur 127.0.0.1 par défaut. Si le client est sur une autre
machine, place-la derrière un proxy HTTPS (`SILAE_API_HOTE`) plutôt que de
l'exposer en clair : elle sert des adresses et des dates de naissance.

### Mode B — Paquet Python embarqué

1. Copie le dossier `scripts/silae/` du skill à la racine du projet (ou dans
   son paquet, en gardant le nom `silae`). Ajoute `openpyxl` aux dépendances
   seulement si l'export Excel sert.
2. Copie `scripts/.env.example` vers le `.env` du projet (ou fusionne ses
   variables `SILAE_…` dans la configuration existante) et ajoute `.env` et
   `data/` au `.gitignore`.
3. Utilisation :

```python
from datetime import date
from silae import api, synchro, stockage
from silae.envfile import charge

charge()                                # lit .env sans écraser l'environnement
cfg = api.get_config()

# a) Synchroniser dans la base SQLite du connecteur, puis lire la copie
print(synchro.synchronise(cfg))         # ne lève jamais ; renvoie un résumé
for s in stockage.salaries():           # dicts : nom, prenom, site, division…
    ...

# b) Ou lire directement, sans base locale (lignes déjà filtrées par la liste blanche)
jour = date.today()
for dossier in cfg["dossiers"]:
    axes = api.axes_analytiques(cfg, dossier, jour)
    for brut in api.salaries_actifs(cfg, dossier, jour):
        ligne, probleme = api._salarie(cfg, dossier, brut, jour, axes)
```

En b), ne garde que `ligne` (déjà réduite à la liste blanche) ; ne stocke
jamais `brut` ni le retour de `api.fiche()` : ce sont les réponses Silae
complètes, NIR compris.

4. Si le projet a ses propres tests, ajoute au moins : un appel hors
   `LECTURES` lève `api.EcritureInterdite` sans appel réseau ; une
   synchronisation ne laisse aucun NIR dans ce que le projet stocke.

### Mode C — Portage dans un autre langage

Lis `references/api-silae.md` (authentification, 5 appels, champs, erreurs).
Reproduis dans l'ordre : jeton mis en cache (60 jetons/minute au plus chez
Silae), liste fermée des chemins, les 5 lectures, choix de l'emploi en cours,
liste blanche, garde-fous de la règle 3. Reprends les cas de
`scripts/tests/test_silae.py` comme spécification : ils décrivent chaque
comportement attendu, et `FauxSilae` y montre la forme exacte des réponses.

## Installation et premier essai réel

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && chmod 600 .env      # puis renseigner les accès
.venv/bin/python -m silae essai              # essai à blanc : n'écrit rien
```

Les accès viennent de trois endroits, souvent à demander par mail :
- le **ClientID / ClientSecret** : Portail API Silae (api-portal.silae.fr) ;
- la **clé d'abonnement** : la configuration d'accès API, créée dans Silae
  par le gestionnaire de paie (cabinet ou partenaire) sur les dossiers voulus,
  **groupe DATA001 seul** ;
- les **numéros de dossier** de paie.

`essai` dit `[OK]` / `[!!]` à chaque étape avec la piste à suivre (ClientID
inconnu, secret expiré, clé d'une autre configuration, droits restreints…),
liste les axes analytiques trouvés et estime la durée d'une synchronisation
(2 appels par salarié + 3 par dossier). Fais-le lancer avant toute
synchronisation et lis son bilan avec l'utilisateur.

Division et service ne sont pas des champs de la fiche : ce sont des **axes
analytiques** dont le nom est choisi par le gestionnaire de paie. Si `essai`
signale un axe introuvable, règle `SILAE_AXE_DIVISION` / `SILAE_AXE_SERVICE`
sur les noms qu'il liste.

## Données rendues

| Champ | Origine Silae | Remarque |
|---|---|---|
| `matricule`, `dossier` | `ListeSalaries` | clé : (dossier, matricule) |
| `civilite` | fiche, code 1/2/3 | « M. », « Mme », « Mlle » |
| `nom`, `prenom` | fiche | nom usuel, sinon marital, sinon de naissance |
| `adresse`, `complement_adresse`, `code_postal`, `ville`, `pays` | fiche | adresse = n° + bis/ter + voie |
| `date_naissance`, `ville_naissance` | fiche | ISO `AAAA-MM-JJ` |
| `telephone`, `mel`, `mel_perso` | fiche | portable perso, sinon portable pro, bureau, domicile |
| `site` / `etablissement` | emploi de la fiche | `site` = libellé local s'il existe, sinon nom interne |
| `fonction` | emploi de la fiche | intitulé de l'emploi |
| `type_contrat`, `niveau_echelon` | `SalarieSyntheseCarriere` | niveau = coefficients de la convention (« Niveau III, Échelon 2 ») |
| `division`, `service`, `axes` | `LectureAxesAnalytiquesSalaries` | `axes` = tous les axes, pour les noms non standard |
| `date_entree` | fiche | début du **contrat**, pas de l'avenant |
| `date_sortie` | emploi de la fiche | fin prévue (CDD) ; vide pour un CDI |

Seuls les salariés **actifs à la date du jour** sont lus ; un salarié parti
disparaît à la synchronisation suivante (copie du jour, pas d'archive).

## Pièges déjà rencontrés

- **Date sans fuseau** : envoyer `2026-12-02T00:00:00`, pas `…Z` (sinon lue
  comme minuit UTC, soit 1 h ou 2 h du matin à Paris).
- **Fiche restreinte** : si l'utilisateur Silae de la configuration n'a que
  les « fiches salariés restreintes », adresse et naissance reviennent vides.
  `essai` le montre (« vide dans Silae : … »).
- **Authentification** : `invalid_grant` = secret expiré *ou* scope faux ;
  `AADB2C90018` = ClientID inconnu ; `invalidSubscriptionIdClientIdPair` =
  clé d'abonnement d'une autre configuration que ce ClientID.
- **Secrets injectés par un proxy** (environnements cloud qui n'injectent
  que des en-têtes) : Silae attend le ClientSecret dans le corps du
  formulaire ; l'en-tête `Authorization: Basic` semble accepté par son
  serveur d'authentification (Azure AD B2C) mais n'est pas confirmé avec un
  vrai compte. Ne le promets pas comme acquis.

## Fichiers du skill

- `scripts/silae/` — le connecteur (à copier tel quel). Commandes :
  `python3 -m silae {essai|synchronise|synchronise-si-du|serveur|effectifs|liste|export|libelle|etat}`.
- `scripts/tests/` + `scripts/run_tests.py` — la suite de tests (aucun appel
  réseau ; `FauxSilae` simule l'API). `python3 run_tests.py` depuis `scripts/`.
- `scripts/.env.example`, `scripts/requirements.txt`, `scripts/deploy/` —
  configuration commentée, dépendance, services systemd (synchro + API).
- `references/api-silae.md` — l'API Silae utilisée (lire pour le mode C ou
  pour ajouter un champ).
- `references/api-http.md` — le contrat de l'API HTTP locale (lire pour le
  mode A).
