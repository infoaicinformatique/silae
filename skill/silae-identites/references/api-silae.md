# API REST Silae Paie — ce que le connecteur utilise

Source : documentation officielle https://silae-api.document360.io (index
machine : `/llms.txt`, chaque page existe en `.md`). Vérifiée le 2026-12-02.
Relis la page d'une fonction avant d'en ajouter une : la description peut
révéler un effet de bord (cf. `ListeSalarieEmplois`).

## Sommaire
1. Authentification
2. Appel d'une fonction
3. Les 5 lectures utilisées
4. Erreurs courantes
5. Groupes de fonctions et sens unique
6. Codes utiles

## 1. Authentification

OAuth2 *client credentials* sur Azure AD B2C.

```
POST https://payroll-api-auth.silae.fr/oauth2/v2.0/token
Content-Type: application/x-www-form-urlencoded

grant_type=client_credentials
&client_id=<ClientID du Portail API>
&client_secret=<ClientSecret>
&scope=https://silaecloudb2c.onmicrosoft.com/36658aca-9556-41b7-9e48-77e90b006f34/.default
```

Réponse : `access_token`, `expires_in` (3600), `not_before`, `expires_on`.
Jeton valable 60 minutes : le réutiliser. **Limite : 60 jetons par minute**
— un jeton par appel finit en refus. Le connecteur le renouvelle 5 minutes
avant l'expiration et l'oublie sur un 401.

Environnement de test : URL de jeton, d'API et scope propres, envoyés par
Silae à la création (`SILAE_URL_JETON`, `SILAE_URL_API`, `SILAE_SCOPE`).

## 2. Appel d'une fonction

```
POST https://payroll-api.silae.fr/payroll<chemin>
Authorization: Bearer <access_token>
Ocp-Apim-Subscription-Key: <clé de la configuration d'accès API>
dossiers: <numéro du dossier>
Content-Type: application/json
```

La clé d'abonnement désigne la configuration d'accès API, donc les dossiers
lisibles. Les dates partent au format `AAAA-MM-JJT00:00:00`, **sans `Z`**.
Maintenance quotidienne de 1 h à 5 h (heure de Paris) : pas d'appel planifié
dans ce créneau.

## 3. Les 5 lectures utilisées (groupe DATA001)

### `/v1/FicheSociete/ListeEtablissementsDossierPaie` — une fois par dossier
Requête `{"numeroDossier": "…"}`.
Réponse `informationsEtablissements[]` : `nomInterne`, `siret`, `etablissementPrincipal`.

### `/v1/InfosSalaries/ListeSalaries` — une fois par dossier
Requête :
```json
{"listeSalariesOptions": {"optionActifALaDate": "2026-12-02T00:00:00"},
 "numeroDossier": "…"}
```
(`optionActifSurPeriode` : période de paie `AAAA-MM-01`, autre filtre possible.)
Réponse `listeSalariesInformations[]` : `matriculeSalarie`, `nomAffiche`,
`mel`, `melPerso`, **`numeroSecuriteSociale` (à ne pas garder)**.

### `/v1/InfosSalaries/LectureInformationsSalarie` — une fois par salarié
Requête `{"matricule": "…", "numeroDossier": "…"}`. Réponse `salarie` :

| Gardés | Champs Silae |
|---|---|
| identité | `civilite` (int), `nomUsuel`, `nomMarital`, `nomNaissance`, `prenom` |
| naissance | `dateNaissance`, `communeNaissance` |
| adresse | `numVoie`, `btqc`, `nomVoie`, `complementAdresse`, `codePostal`, `nomVille` (ou `commune`), `nomPays` |
| contact | `telPortable`, `telPortablePro`, `telBureau`, `telDomicile`, `mel`, `melPerso` |
| emploi | `emplois[]` : `identifiantEmploi`, `dateDebut`, `dateDebutContrat`, `dateFin`, `intituleEmploi`, `emploiArchive`, `nomInterneEtablissement` |

**Jamais gardés** (présents dans la réponse) : `numeroSecuriteSociale`,
`paysNationalite(ISO)`, `paysNaissance(ISO)`, `departementNaissance`,
`situationFamiliale`, `titreSejour*`, `personneAContacterUrgence*`,
`surveillanceMedRenforcee`, études, tailles de vêtements, périodes d'essai.

`emplois` ne contient que le dernier emploi (en cours ou archivé). Le
connecteur choisit celui qui est commencé, non terminé et non archivé, à
défaut le plus récent — jamais le premier de la liste.

Erreurs propres : « Vous n'avez pas l'autorisation de lire la fiche salarié
de ce dossier » (droits de l'utilisateur Silae de la configuration) ;
« Aucun salarié ne correspond au matricule … ». Avec un accès « fiches
salariés restreintes », certains champs reviennent vides.

### `/v1/InfosSalaries/SalarieSyntheseCarriere` — une fois par salarié
Requête `{"matriculeSalarie": "…", "numeroDossier": "…"}`.
Réponse `syntheseCarriere[]`, un élément par emploi :

| Gardés | Jamais gardés |
|---|---|
| `identifiantEmploi`, `dateDebut`, `typeContrat`, `coeff1..4`, `libelleCoeff1..4` | `salaireDeBase`, `salaireDeBaseETP`, `tauxHeuresNormales`, `heuresContractuelles` |

L'élément retenu est celui dont `identifiantEmploi` égale celui de l'emploi
en cours, à défaut le plus récent. Niveau-échelon =
`"<libelleCoeffN> <coeffN>"` des coefficients non vides, joints par « , ».

### `/v1/AxesAnalytiques/LectureAxesAnalytiquesSalaries` — une fois par dossier
Requête `{"periode": "2026-12-01T00:00:00", "numeroDossier": "…"}` (premier
du mois). Réponse `axesAnalytiqueSalarie[]` : `matriculeSalarie`,
`affectationAnalytique[]` de `titreCategorie` (nom de l'axe) et
`libelleSousCategorie` / `sousCategorieParDefaut` (valeur). Division et
service sont les axes dont le nom égale (sans casse) `SILAE_AXE_DIVISION` /
`SILAE_AXE_SERVICE`. `sousCategoriesEnPC` (répartition en %) n'est pas lu.

## 4. Erreurs courantes

Format d'erreur API : `{"errors": [{"code": "…", "message": "…"}]}` ;
authentification : `{"error": "…", "error_description": "…"}`.

| Message | Cause |
|---|---|
| `AADB2C90018 … client id … not registered` | ClientID faux |
| `invalid_client … client_secret does not match` | secret faux |
| `invalid_grant … AADB2C90085 internal error` | secret expiré, ou scope faux |
| `AADB2C90079 Clients must send a client_secret` | secret absent |
| `SubscriptionKeyNotFound` (401, source Proxy) | en-tête `Ocp-Apim-Subscription-Key` absent |
| `invalidSubscriptionIdClientIdPair` | clé d'une configuration non rattachée à ce ClientID |

## 5. Groupes de fonctions et sens unique

- **DATA001** : lectures (les 5 ci-dessus, et `ListeSalarieEmplois`).
- **MODIF01** : écritures (`CreationSalarieEmplois`, `SalarieAjouterHeures`,
  `ModificationTeletravailFicheSalarie`…).

La configuration d'accès API ne doit cocher que DATA001. Côté code, la liste
fermée `LECTURES` exclut aussi `ListeSalarieEmplois` (DATA001, mais elle
« initialise l'identifiant emploi » de chaque emploi de la fiche).

Autres lectures DATA001 qui peuvent servir un jour (non utilisées, à
vérifier avant ajout) : `LectureEffectifEtablissement` (effectif légal),
`ListeSalariesExternes`, `LectureSalarieProtege`.

## 6. Codes utiles

Civilité : 0 vide, 1 Monsieur, 2 Madame, 3 Mademoiselle.
