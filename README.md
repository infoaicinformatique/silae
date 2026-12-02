# Silae — connecteur d'identité des salariés

Connecteur léger qui lit dans la paie **Silae**, par son API REST officielle,
l'identité des salariés actifs, en garde une copie locale (SQLite) et la sert
par une **petite API HTTP en lecture seule**.

| Donnée | Source Silae |
|---|---|
| Matricule, civilité, nom, prénom | `LectureInformationsSalarie` |
| Adresse (voie, complément, code postal, ville, pays) | idem |
| Date et ville de naissance | idem |
| Téléphone, courriel pro et perso | idem |
| Site (établissement), fonction, dates d'entrée et de sortie | emploi en cours, dans la même fiche |
| Type de contrat, niveau-échelon | `SalarieSyntheseCarriere` (coefficients de la convention collective) |
| Division, service | `LectureAxesAnalytiquesSalaries` (axes analytiques, noms réglables) |

**Jamais enregistrés** : numéro de sécurité sociale, nationalité, titre de
séjour, situation familiale, contact d'urgence, données de santé, salaire et
taux horaire, bien que présents dans les réponses Silae (liste blanche :
`silae/api.py`, `_garde` / `_garde_carriere`). La date de sortie est la fin
prévue de l'emploi en cours (CDD…), vide pour un CDI.

## Sens unique : Silae → extérieur, rien n'entre dans Silae

Le connecteur **ne fait que lire** Silae. Deux verrous indépendants :

1. **Dans le code** : `silae/api.py` n'accepte que les 5 fonctions de lecture
   de `LECTURES`. Tout autre chemin est refusé avant même la demande de
   jeton, sans contacter Silae (testé). `ListeSalarieEmplois` en est exclue
   à dessein : sa documentation indique qu'elle « initialise l'identifiant
   emploi » dans la fiche salarié, c'est-à-dire qu'elle écrit.
2. **Chez Silae** (à demander au gestionnaire de paie) : la configuration
   d'accès API ne doit autoriser **que le groupe de fonctions DATA001**
   (lecture). Les écritures de Silae (création d'emploi, ajout d'heures,
   modification de fiche…) sont dans le groupe **MODIF01** : ne pas le
   cocher. Silae refusera alors toute écriture, quel que soit le client.

L'API HTTP locale est elle aussi en lecture seule (seul `GET` ; toute autre
méthode répond 405) et ne parle jamais à Silae : elle sert la copie locale.

## Installation

```bash
python3 -m pip install -r requirements.txt
cp .env.example .env   # puis renseigner les accès API
```

Les accès se créent en trois temps :

1. le gestionnaire de paie crée une **configuration d'accès API** sur les
   dossiers concernés, dans Silae, avec le **seul groupe DATA001** ;
2. le **Portail API Silae** (api-portal.silae.fr) donne le ClientID, le
   ClientSecret et la clé d'abonnement ;
3. ils vont dans `.env` avec les numéros de dossier (`SILAE_DOSSIERS`).

## Utilisation

```bash
python3 -m silae essai                 # essai à blanc contre Silae, n'écrit rien
python3 -m silae etat                  # réglages (sans secret), dernière synchro
python3 -m silae synchronise           # recopie les salariés actifs
python3 -m silae effectifs             # effectif par établissement
python3 -m silae liste                 # tous les salariés
python3 -m silae liste "Cuisine"       # ceux d'un établissement
python3 -m silae export effectifs.xlsx # classeur Excel (toutes les colonnes)
python3 -m silae serveur               # API HTTP locale (voir plus bas)
python3 -m silae libelle 12345 "ETAB NORD" "Agence de Nice"   # nom d'affichage
```

Pour une mise à jour quotidienne : `deploy/silae-synchro.timer` (systemd), ou
une ligne cron horaire sur `python3 -m silae synchronise-si-du`, qui ne
contacte Silae qu'une fois par jour (une heure après un échec) et jamais
pendant la maintenance nocturne de Silae (1 h – 5 h, heure de Paris).

## Première synchronisation réelle

1. Remplir `.env` (les quatre variables `SILAE_…`).
2. `python3 -m silae essai` : authentification, établissements, liste des
   salariés, puis fiche et emplois de **3 salariés par dossier**
   (`essai 10` pour en prendre 10). **Rien n'est écrit.** Chaque étape dit
   `[OK]` ou `[!!]` avec la piste à suivre (ClientID inconnu, secret expiré,
   clé d'abonnement d'une autre configuration, droits insuffisants…). L'essai
   vérifie aussi que les réponses ont bien les champs attendus (seuls des
   noms de champs sont affichés, jamais leurs valeurs), et estime la durée
   de la synchronisation complète.
3. Quand le bilan dit « tout passe » : `python3 -m silae synchronise`, puis
   `effectifs` pour comparer avec les effectifs connus dans Silae.

## API HTTP

`python3 -m silae serveur` (ou `deploy/silae-api.service`) écoute sur
`127.0.0.1:8765`. Elle lit la copie locale, jamais Silae : elle répond même
pendant une panne de Silae. Toutes les routes sauf `/sante` exigent
`Authorization: Bearer <SILAE_API_JETON>` ; sans jeton configuré, le serveur
ne démarre pas.

| Route | Réponse |
|---|---|
| `GET /sante` | dernière synchronisation, nombre de salariés (sans jeton) |
| `GET /salaries` | tous les salariés ; `?etablissement=…`, `?q=…` (nom, prénom, matricule, courriel) |
| `GET /salaries/{matricule}` | un salarié (`?dossier=…` si le matricule existe dans plusieurs dossiers) |
| `GET /etablissements` | établissements et effectifs |

```bash
curl -H "Authorization: Bearer $SILAE_API_JETON" http://127.0.0.1:8765/salaries/00042
```

```json
{"matricule": "00042", "dossier": "12345", "civilite": "Mme", "nom": "Martin",
 "prenom": "Léa", "date_naissance": "1985-05-01", "ville_naissance": "Lyon",
 "adresse": "12 B rue des Lilas", "complement_adresse": "", "code_postal": "06000",
 "ville": "Nice", "pays": "France", "telephone": "0600000000",
 "mel": "lea@exemple.fr", "mel_perso": "", "site": "Agence de Nice",
 "etablissement": "ETAB NORD", "siret": "…", "division": "Sud", "service": "Salle",
 "fonction": "Serveuse", "type_contrat": "CDI", "niveau_echelon": "Niveau III, Échelon 2",
 "date_entree": "2023-06-15", "date_sortie": "", "axes": {"Division": "Sud",
 "Service": "Salle"}, "vu_le": "2026-12-02 06:00:00"}
```

Lecture seule (toute autre méthode : 405). Le journal ne garde que la
méthode, le chemin sans paramètres et le statut. Pour l'exposer au-delà de la
machine : derrière un proxy HTTPS seulement (`SILAE_API_HOTE`).

## Comment ça se comporte

- **Copie du jour, pas d'archive** : chaque dossier est réécrit en entier, un
  salarié parti disparaît à la synchronisation suivante.
- **Une panne ne vide rien** : si Silae ne répond pas pour un dossier, sa copie
  précédente reste en place, et `etat` dit que la dernière tentative a échoué.
  Il en va de même si la réponse n'a pas la forme attendue (liste absente),
  ou si Silae renvoie soudain zéro salarié pour un dossier qui en comptait.
- **L'établissement est celui de l'emploi en cours** (commencé, pas terminé,
  pas archivé ; à défaut le plus récent) — jamais le premier de la liste.
- **Un appel illisible n'écarte personne** : sans fiche, le salarié garde le
  nom et les courriels de la liste ; sans synthèse de carrière, contrat et
  niveau restent vides ; sans axes analytiques, division et service restent
  vides. L'incident est compté dans le résumé.
- Le jeton OAuth2 est réutilisé pendant son heure de validité (Silae limite la
  délivrance à 60 jetons par minute). Silae est en maintenance chaque nuit de
  1 h à 5 h : éviter d'y planifier la synchronisation.

## API Silae utilisée

Base `https://payroll-api.silae.fr/payroll`, POST JSON, en-têtes
`Authorization: Bearer …`, `Ocp-Apim-Subscription-Key` et `dossiers`.

| Appel | Pour |
|---|---|
| `/v1/FicheSociete/ListeEtablissementsDossierPaie` | établissements (nom interne, SIRET) |
| `/v1/InfosSalaries/ListeSalaries` | salariés actifs à la date du jour |
| `/v1/InfosSalaries/LectureInformationsSalarie` | identité, adresse, naissance, contact, emploi en cours |
| `/v1/InfosSalaries/SalarieSyntheseCarriere` | type de contrat, niveau-échelon |
| `/v1/AxesAnalytiques/LectureAxesAnalytiquesSalaries` | division, service (un appel par dossier) |

Formats revérifiés le 2026-12-02 contre la documentation en ligne
(silae-api.document360.io) ; les adresses d'authentification, le scope et
l'API répondent. Deux appels par salarié : prévoir quelques minutes pour
quelques centaines de salariés. **Pas encore éprouvé avec de vrais accès** :
c'est le rôle de `essai`.

## Tests

```bash
python3 run_tests.py
```

`unittest` seulement ; aucun test ne joint Silae (`FauxSilae` remplace
`silae.api._http`).

## Données personnelles

`data/` (la base) et `.env` (les secrets) sont exclus du dépôt. La base contient
des données personnelles : la protéger comme le reste du système de paie, et ne
pas en recopier le contenu ailleurs que pour joindre les équipes.

## Skill « silae-identites » (réutiliser le connecteur ailleurs)

`skill/silae-identites/` est un skill Claude qui apprend à intégrer ce
connecteur dans un autre projet : par l'API HTTP (tout langage, n8n…), en
embarquant le paquet Python, ou en le portant, toujours en lecture seule et
avec la même liste blanche. Il ne contient dans le dépôt que ses textes ;
le code y est copié à l'assemblage, et ses tests sont relancés sur la copie :

```bash
python3 outils/construire_skill.py
```

Produit `dist/silae-identites.skill` (à importer dans Claude : Paramètres →
Capacités → Skills) et `dist/silae-identites/` (à copier dans
`~/.claude/skills/` pour Claude Code, ou dans `.claude/skills/` d'un projet).
Relancer l'assemblage après toute modification du connecteur.
