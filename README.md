# Silae — effectifs par établissement

Lit dans la paie **Silae**, par son API REST officielle, **qui travaille où** :
les salariés actifs de chaque établissement, avec leur nom, prénom, emploi,
courriel professionnel et personnel, téléphone et date d'entrée.

**Aucun montant n'est lu.** Le numéro de sécurité sociale, la date de naissance,
la nationalité et l'adresse postale, présents dans la fiche Silae, ne sont
jamais enregistrés (`silae/api.py`, `CHAMPS` / `_garde`).

Extrait du projet *restaurant-dashboard* (module `silae.py`), rendu autonome :
pas de serveur web, une ligne de commande et une base SQLite locale.

## Installation

```bash
python3 -m pip install -r requirements.txt
cp .env.example .env   # puis renseigner les accès API
```

Les accès se créent en trois temps :

1. le gestionnaire de paie crée une **configuration d'accès API** sur les
   dossiers concernés, dans Silae ;
2. le **Portail API Silae** (api-portal.silae.fr) donne le ClientID, le
   ClientSecret et la clé d'abonnement ;
3. ils vont dans `.env` avec les numéros de dossier (`SILAE_DOSSIERS`).

## Utilisation

```bash
python3 -m silae etat                  # réglages (sans secret), dernière synchro
python3 -m silae synchronise           # recopie les salariés actifs
python3 -m silae effectifs             # effectif par établissement
python3 -m silae liste                 # tous les salariés
python3 -m silae liste "Cuisine"       # ceux d'un établissement
python3 -m silae export effectifs.xlsx # classeur Excel
python3 -m silae libelle D1 Cuisine "Restaurant Mer"   # nom d'affichage
```

Pour une mise à jour quotidienne : `deploy/silae-synchro.timer` (systemd), ou
une ligne cron horaire sur `python3 -m silae synchronise-si-du`, qui ne
contacte Silae qu'une fois par jour (une heure après un échec).

## Comment ça se comporte

- **Copie du jour, pas d'archive** : chaque dossier est réécrit en entier, un
  salarié parti disparaît à la synchronisation suivante.
- **Une panne ne vide rien** : si Silae ne répond pas pour un dossier, sa copie
  précédente reste en place, et `etat` dit que la dernière tentative a échoué.
- **L'établissement est celui de l'emploi en cours** (commencé, pas terminé,
  pas archivé ; à défaut le plus récent) — jamais le premier de la liste.
- **Une fiche illisible n'écarte personne** : le salarié garde le nom et les
  courriels de la liste, et l'incident est compté dans le résumé.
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
| `/v1/InfosSalaries/LectureInformationsSalarie` | nom, prénom, courriels, téléphone |
| `/v1/SalarieEmplois/ListeSalarieEmplois` | emploi et établissement en cours |

Les formats viennent du fichier OpenAPI officiel (2026-11-13, documentation
sur silae-api.document360.io). **Pas encore éprouvé contre le vrai Silae** :
la première synchronisation réelle sert de vérification.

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
