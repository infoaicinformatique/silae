# Silae — effectifs par établissement

Lit dans la paie **Silae**, par son API REST officielle, **qui travaille où** :
les salariés actifs de chaque établissement, avec leur nom, prénom, emploi,
courriel professionnel et personnel, téléphone et date d'entrée.

**Aucun montant n'est lu.** Le numéro de sécurité sociale, la date de naissance,
la nationalité et l'adresse postale, présents dans la fiche Silae, ne sont
jamais enregistrés (`silae/api.py`, `CHAMPS` / `_garde`).

Pas de serveur web : une ligne de commande et une base SQLite locale.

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
python3 -m silae essai                 # essai à blanc contre Silae, n'écrit rien
python3 -m silae etat                  # réglages (sans secret), dernière synchro
python3 -m silae synchronise           # recopie les salariés actifs
python3 -m silae effectifs             # effectif par établissement
python3 -m silae liste                 # tous les salariés
python3 -m silae liste "Cuisine"       # ceux d'un établissement
python3 -m silae export effectifs.xlsx # classeur Excel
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

## Comment ça se comporte

- **Copie du jour, pas d'archive** : chaque dossier est réécrit en entier, un
  salarié parti disparaît à la synchronisation suivante.
- **Une panne ne vide rien** : si Silae ne répond pas pour un dossier, sa copie
  précédente reste en place, et `etat` dit que la dernière tentative a échoué.
  Il en va de même si la réponse n'a pas la forme attendue (liste absente),
  ou si Silae renvoie soudain zéro salarié pour un dossier qui en comptait.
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
| `/v1/SalarieEmplois/ListeSalarieEmplois` | emploi et établissement (`typeEmplois` 1 : en cours et archivés) |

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
