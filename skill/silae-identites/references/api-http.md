# API HTTP locale du connecteur (mode A)

`python3 -m silae serveur` — lecture seule sur la copie SQLite. Elle ne
parle jamais à Silae : elle répond même pendant une panne Silae, et c'est la
tâche planifiée (`synchronise-si-du`) qui tient la copie à jour.

## Réglages (`.env`)

| Variable | Défaut | Rôle |
|---|---|---|
| `SILAE_API_JETON` | — (obligatoire) | jeton Bearer, 24 caractères au moins ; sinon refus de démarrer |
| `SILAE_API_HOTE` | `127.0.0.1` | adresse d'écoute ; autre chose seulement derrière un proxy HTTPS |
| `SILAE_API_PORT` | `8765` | port |

Jeton : `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`.

## Routes

Toutes en `GET` ; toute autre méthode répond 405. Toutes exigent
`Authorization: Bearer <SILAE_API_JETON>`, sauf `/sante`.

| Route | Réponse |
|---|---|
| `/sante` | `{"derniere_tentative", "derniere_reussite", "dernier_ok", "salaries"}` — aucune donnée personnelle |
| `/salaries` | liste d'objets salarié |
| `/salaries?etablissement=…` | filtre sur le nom interne ou le libellé du site (sans casse, égalité) |
| `/salaries?q=…` | contient (sans casse) dans nom, prénom, matricule ou courriel |
| `/salaries/{matricule}` | un objet ; 404 si inconnu ; 409 + `dossiers` si le matricule existe dans plusieurs dossiers → ajouter `?dossier=…` |
| `/etablissements` | `{"etablissements": [{dossier, nom_interne, siret, libelle, effectif}], "sans_etablissement": n}` |

Codes : 200, 401 (jeton absent ou faux), 404, 405, 409, 500 (`{"erreur": "<type>"}`
sans détail). Corps JSON UTF-8, `Cache-Control: no-store`.

## Objet salarié

```json
{
 "matricule": "00042", "dossier": "12345",
 "civilite": "Mme", "nom": "Martin", "prenom": "Léa",
 "date_naissance": "1985-05-01", "ville_naissance": "Lyon",
 "adresse": "12 B rue des Lilas", "complement_adresse": "", "code_postal": "06000",
 "ville": "Nice", "pays": "France",
 "telephone": "0600000000", "mel": "lea@exemple.fr", "mel_perso": "",
 "site": "Agence de Nice", "etablissement": "ETAB NORD", "siret": "…",
 "division": "Sud", "service": "Salle", "fonction": "Serveuse",
 "type_contrat": "CDI", "niveau_echelon": "Niveau III, Échelon 2",
 "date_entree": "2023-06-15", "date_sortie": "",
 "axes": {"Division": "Sud", "Service": "Salle"},
 "vu_le": "2026-12-02 06:00:00"
}
```

Toutes les valeurs sont des chaînes (vides si Silae n'a rien), sauf `axes`
(objet). Dates en ISO `AAAA-MM-JJ`. `vu_le` : UTC, moment de la
synchronisation qui a écrit la ligne — à comparer pour savoir si la copie
est fraîche. Clé unique : (`dossier`, `matricule`).

## Exemples clients

curl :
```bash
curl -s -H "Authorization: Bearer $SILAE_API_JETON" "http://127.0.0.1:8765/salaries?etablissement=ETAB%20NORD"
```

Python (bibliothèque standard) :
```python
import json, os, urllib.request
req = urllib.request.Request("http://127.0.0.1:8765/salaries",
                             headers={"Authorization": "Bearer " + os.environ["SILAE_API_JETON"]})
with urllib.request.urlopen(req, timeout=10) as rep:
    salaries = json.load(rep)
```

JavaScript (Node 18+) :
```js
const rep = await fetch("http://127.0.0.1:8765/salaries", {
  headers: { Authorization: `Bearer ${process.env.SILAE_API_JETON}` },
});
if (!rep.ok) throw new Error(`Silae identités : HTTP ${rep.status}`);
const salaries = await rep.json();
```

n8n : nœud **HTTP Request**, méthode GET, URL `http://<hôte>:8765/salaries`,
authentification *Generic Credential Type → Header Auth* (nom
`Authorization`, valeur `Bearer <jeton>`) ; la réponse est un tableau, un
item par salarié. Stocker le jeton dans les credentials n8n, pas dans le nœud.

## Bonnes pratiques côté client

- Appeler `/sante` avant une importation et refuser une copie trop ancienne
  ou dont `dernier_ok` est faux, plutôt que d'importer des données périmées.
- Identifier un salarié par (`dossier`, `matricule`), jamais par le nom.
- Ne pas journaliser les réponses : adresses et dates de naissance.
- Un salarié absent de `/salaries` est parti (ou n'est plus actif) : c'est
  au client de décider s'il le désactive chez lui.
