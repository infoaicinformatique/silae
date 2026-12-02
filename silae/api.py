"""Client de l'API REST « Silae Paie » : l'identité des salariés actifs.

Lit, pour chaque dossier de paie, les établissements, les salariés actifs à
une date, puis pour chacun sa fiche (avec son emploi), sa synthèse de
carrière (contrat, classification) ; et par dossier les axes analytiques
(division, service). Aucun montant n'est gardé.
Documentation officielle : https://silae-api.document360.io

- Authentification OAuth2 « client credentials » sur `payroll-api-auth.silae.fr`,
  jeton réutilisé tant qu'il vit (Silae limite à 60 jetons par minute).
- Chaque appel est un POST JSON sur `payroll-api.silae.fr/payroll`, avec les
  en-têtes `Authorization`, `Ocp-Apim-Subscription-Key` et `dossiers`.
- **Lecture seule, sens unique Silae → extérieur** : `appel()` refuse tout
  chemin absent de `LECTURES`, avant même de demander un jeton. Rien ne peut
  être écrit dans Silae par ce code. `ListeSalarieEmplois` n'y figure pas :
  sa documentation dit qu'elle « initialise l'identifiant emploi » dans la
  fiche — une écriture ; l'emploi en cours est lu dans la fiche.
- **Liste blanche** (`_garde`, `_garde_carriere`) : la fiche Silae porte le
  numéro de sécurité sociale, la nationalité, le titre de séjour…, la
  synthèse de carrière porte le salaire : rien de cela n'en sort.

`urllib` de la bibliothèque standard ; `_http` est remplacé par les tests.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime


URL_API = "https://payroll-api.silae.fr/payroll"
URL_JETON = "https://payroll-api-auth.silae.fr/oauth2/v2.0/token"
# Valeur fixe donnée par la documentation Silae (page « Authentification »).
SCOPE = ("https://silaecloudb2c.onmicrosoft.com/"
         "36658aca-9556-41b7-9e48-77e90b006f34/.default")
DELAI = 30                       # secondes, par appel
MARGE_JETON = 300                # on renouvelle 5 min avant l'expiration (60 min)

ENV = {
    "client_id": "SILAE_CLIENT_ID",
    "client_secret": "SILAE_CLIENT_SECRET",
    "cle": "SILAE_CLE_ABONNEMENT",
    "dossiers": "SILAE_DOSSIERS",
    "url_api": "SILAE_URL_API",
    "url_jeton": "SILAE_URL_JETON",
    "scope": "SILAE_SCOPE",
    "axe_division": "SILAE_AXE_DIVISION",
    "axe_service": "SILAE_AXE_SERVICE",
}

# Ce qui est gardé d'une fiche salarié, et rien d'autre. Clé locale ← champ
# de `LectureInformationsSalarie`.
CHAMPS = {
    "nom": ("nomUsuel", "nomMarital", "nomNaissance"),   # le premier non vide
    "prenom": ("prenom",),
    "mel": ("mel",),
    "mel_perso": ("melPerso",),
    "telephone": ("telPortable", "telPortablePro", "telBureau", "telDomicile"),
    "ville_naissance": ("communeNaissance",),
}
# Civilité, adresse et date de naissance sont aussi gardées (`_garde`).
# Jamais : NIR, nationalité, titre de séjour, situation familiale, contact
# d'urgence, données de santé, salaire.
CIVILITES = {1: "M.", 2: "Mme", 3: "Mlle"}


class SilaeErreur(Exception):
    """Réponse d'erreur de Silae, ou Silae injoignable."""


# ---------------------------------------------------------------- réglages

def get_config(env=None):
    env = os.environ if env is None else env

    def lu(cle):
        return (env.get(ENV[cle]) or "").strip()

    return {
        "client_id": lu("client_id"),
        "client_secret": env.get(ENV["client_secret"]) or "",
        "cle": env.get(ENV["cle"]) or "",
        "dossiers": [d for d in re.split(r"[\s,;]+", lu("dossiers")) if d],
        "url_api": (lu("url_api") or URL_API).rstrip("/"),
        "url_jeton": lu("url_jeton") or URL_JETON,
        "scope": lu("scope") or SCOPE,
        "axe_division": lu("axe_division") or "Division",
        "axe_service": lu("axe_service") or "Service",
    }


def configure(cfg):
    return bool(cfg["client_id"] and cfg["client_secret"] and cfg["cle"]
                and cfg["dossiers"])


def manquants(cfg):
    """Variables absentes, pour dire à l'écran ce qu'il reste à poser."""
    return [ENV[k] for k in ("client_id", "client_secret", "cle", "dossiers")
            if not cfg[k]]


def etat(cfg=None):
    """Une phrase sans secret : /admin et journal de démarrage."""
    cfg = cfg or get_config()
    if not configure(cfg):
        return "non configuré (" + ", ".join(manquants(cfg)) + " manquant)"
    return f"{len(cfg['dossiers'])} dossier(s) : {', '.join(cfg['dossiers'])}"


# ------------------------------------------------------------------- HTTP

def _http(methode, url, corps, entetes):
    """Un appel HTTP ; renvoie (statut, octets). Remplacé par les tests."""
    req = urllib.request.Request(url, data=corps, headers=entetes, method=methode)
    try:
        with urllib.request.urlopen(req, timeout=DELAI) as rep:
            return rep.status, rep.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def _message_erreur(statut, brut):
    """Le message lisible d'une réponse d'erreur (`ApiErrors` ou OAuth2)."""
    try:
        donnees = json.loads(brut.decode("utf-8", "replace") or "{}")
    except ValueError:
        donnees = {}
    if isinstance(donnees, dict):
        erreurs = donnees.get("errors")
        if isinstance(erreurs, list) and erreurs:
            return "; ".join(str(e.get("message") or e.get("code") or e)
                             for e in erreurs if isinstance(e, dict)) or f"HTTP {statut}"
        for cle in ("error_description", "error", "message"):
            if donnees.get(cle):
                return str(donnees[cle]).splitlines()[0][:200]
    return f"HTTP {statut}"


_jeton = {"valeur": None, "expire": 0.0, "client": None}
_verrou_jeton = threading.Lock()


def _jeton_acces(cfg):
    """Jeton OAuth2 (client credentials), réutilisé tant qu'il vit : Silae
    limite la délivrance à 60 jetons par minute."""
    with _verrou_jeton:
        if (_jeton["valeur"] and _jeton["client"] == cfg["client_id"]
                and time.time() < _jeton["expire"] - MARGE_JETON):
            return _jeton["valeur"]
        corps = urllib.parse.urlencode({
            "grant_type": "client_credentials",
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "scope": cfg["scope"],
        }).encode()
        try:
            statut, brut = _http("POST", cfg["url_jeton"], corps,
                                 {"Content-Type": "application/x-www-form-urlencoded"})
        except OSError as err:
            raise SilaeErreur(f"authentification injoignable : {err}") from err
        if statut != 200:
            raise SilaeErreur("authentification refusée : " + _message_erreur(statut, brut))
        try:
            donnees = json.loads(brut)
            valeur = donnees["access_token"]
            duree = float(donnees.get("expires_in") or 3600)
        except (ValueError, KeyError, TypeError) as err:
            raise SilaeErreur("réponse d'authentification illisible") from err
        _jeton.update(valeur=valeur, expire=time.time() + duree, client=cfg["client_id"])
        return valeur


def oublie_jeton():
    with _verrou_jeton:
        _jeton.update(valeur=None, expire=0.0, client=None)


# Les seuls appels permis : des lectures (groupe de fonctions DATA001 de
# Silae ; les écritures sont dans MODIF01). Ajouter un chemin ici, c'est
# vérifier d'abord dans la documentation qu'il ne modifie rien.
LECTURES = frozenset({
    "/v1/FicheSociete/ListeEtablissementsDossierPaie",
    "/v1/InfosSalaries/ListeSalaries",
    "/v1/InfosSalaries/LectureInformationsSalarie",
    "/v1/InfosSalaries/SalarieSyntheseCarriere",
    "/v1/AxesAnalytiques/LectureAxesAnalytiquesSalaries",
})


class EcritureInterdite(SilaeErreur):
    """Appel hors de `LECTURES` : refusé sans contacter Silae."""


def appel(cfg, chemin, corps, dossier=None):
    """POST JSON sur `<url_api><chemin>` ; renvoie la réponse décodée. Le
    verbe est POST pour toutes les fonctions Silae, lectures comprises : c'est
    `LECTURES` qui garantit qu'on ne fait que lire."""
    if chemin not in LECTURES:
        raise EcritureInterdite(f"{chemin} : appel refusé, ce connecteur ne fait que lire Silae")
    entetes = {
        "Authorization": "Bearer " + _jeton_acces(cfg),
        "Ocp-Apim-Subscription-Key": cfg["cle"],
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if dossier:
        entetes["dossiers"] = dossier
    try:
        statut, brut = _http("POST", cfg["url_api"] + chemin,
                             json.dumps(corps).encode("utf-8"), entetes)
    except OSError as err:
        raise SilaeErreur(f"Silae injoignable : {err}") from err
    if statut == 401:
        oublie_jeton()                  # le prochain appel en redemandera un
    if statut != 200:
        raise SilaeErreur(f"{chemin.rsplit('/', 1)[-1]} : " + _message_erreur(statut, brut))
    try:
        return json.loads(brut.decode("utf-8") or "{}")
    except ValueError as err:
        raise SilaeErreur(f"{chemin} : réponse illisible") from err


def _date_api(d):
    """Format des exemples de la documentation, sans fuseau : un « Z » ferait
    lire minuit UTC, soit 1 h ou 2 h du matin à Paris."""
    return f"{d.isoformat()}T00:00:00"


def _date_lue(valeur):
    """'2024-03-01T00:00:00' → date ; vide ou illisible → None."""
    if not valeur:
        return None
    try:
        return date.fromisoformat(str(valeur)[:10])
    except ValueError:
        return None


def en_maintenance(maintenant=None):
    """Silae se met à jour chaque nuit de 1 h à 5 h (heure de Paris) : les
    appels y échouent souvent."""
    if maintenant is None:
        try:
            from zoneinfo import ZoneInfo
            maintenant = datetime.now(ZoneInfo("Europe/Paris"))
        except Exception:                            # noqa: BLE001
            maintenant = datetime.now()
    return 1 <= maintenant.hour < 5


def _liste(rep, cle, chemin):
    """La liste `cle` de la réponse. Clé absente = format inattendu : on lève
    plutôt que de prendre une liste vide, qui viderait la copie locale."""
    if not isinstance(rep, dict) or cle not in rep:
        recues = ", ".join(sorted(rep)) if isinstance(rep, dict) else type(rep).__name__
        raise SilaeErreur(f"{chemin.rsplit('/', 1)[-1]} : réponse inattendue,"
                          f" « {cle} » absent (reçu : {recues or 'rien'})")
    return rep[cle] or []


# ---------------------------------------------------------- lecture Silae

def etablissements(cfg, dossier):
    chemin = "/v1/FicheSociete/ListeEtablissementsDossierPaie"
    rep = appel(cfg, chemin, {"numeroDossier": dossier}, dossier)
    return [{"nom_interne": (e.get("nomInterne") or "").strip(),
             "siret": (e.get("siret") or "").strip(),
             "principal": 1 if e.get("etablissementPrincipal") else 0}
            for e in _liste(rep, "informationsEtablissements", chemin)
            if (e.get("nomInterne") or "").strip()]


def salaries_actifs(cfg, dossier, jour):
    chemin = "/v1/InfosSalaries/ListeSalaries"
    rep = appel(cfg, chemin,
                {"listeSalariesOptions": {"optionActifALaDate": _date_api(jour)},
                 "numeroDossier": dossier}, dossier)
    return _liste(rep, "listeSalariesInformations", chemin)


def fiche(cfg, dossier, matricule):
    rep = appel(cfg, "/v1/InfosSalaries/LectureInformationsSalarie",
                {"matricule": matricule, "numeroDossier": dossier}, dossier)
    salarie = rep.get("salarie") if isinstance(rep, dict) else None
    if not isinstance(salarie, dict):
        raise SilaeErreur("LectureInformationsSalarie : réponse inattendue, « salarie » absent")
    return salarie


def emploi_en_cours(emplois, jour):
    """L'emploi qui vaut aujourd'hui : commencé, pas fini, pas archivé ; à
    défaut, le plus récemment commencé. Un salarié a plusieurs emplois au fil
    des avenants — prendre le premier de la liste le rangerait parfois dans
    l'établissement qu'il a quitté."""
    def debut(e):
        return _date_lue(e.get("dateDebut")) or date.min

    def courant(e):
        fin = _date_lue(e.get("dateFin"))
        return (not e.get("emploiArchive") and debut(e) <= jour
                and (fin is None or fin >= jour))

    candidats = [e for e in emplois if courant(e)] or list(emplois)
    return max(candidats, key=debut) if candidats else None


def synthese_carriere(cfg, dossier, matricule):
    """Une ligne par emploi : type de contrat, coefficients de la convention
    collective. La réponse porte aussi le salaire : rien de cela ne sort de
    `_garde_carriere`."""
    chemin = "/v1/InfosSalaries/SalarieSyntheseCarriere"
    rep = appel(cfg, chemin, {"matriculeSalarie": matricule, "numeroDossier": dossier},
                dossier)
    return _liste(rep, "syntheseCarriere", chemin)


def axes_analytiques(cfg, dossier, jour):
    """{matricule: {nom de l'axe: libellé}} pour la période de paie du jour.
    Un seul appel par dossier. C'est là que Silae range division, service…"""
    chemin = "/v1/AxesAnalytiques/LectureAxesAnalytiquesSalaries"
    rep = appel(cfg, chemin, {"periode": _date_api(jour.replace(day=1)),
                              "numeroDossier": dossier}, dossier)
    out = {}
    for s in _liste(rep, "axesAnalytiqueSalarie", chemin):
        m = str((s or {}).get("matriculeSalarie") or "").strip()
        if not m:
            continue
        out[m] = {}
        for a in s.get("affectationAnalytique") or []:
            titre = str(a.get("titreCategorie") or "").strip()
            valeur = str(a.get("libelleSousCategorie") or a.get("sousCategorieParDefaut")
                         or "").strip()
            if titre:
                out[m][titre] = valeur
    return out


def _texte(source, *champs):
    return next((str(source[c]).strip() for c in champs
                 if source.get(c) is not None and str(source[c]).strip()), "")


def _iso(valeur):
    d = _date_lue(valeur)
    return d.isoformat() if d else ""


def _garde(source):
    """La fiche réduite à la liste blanche. Rien d'autre ne sort d'ici."""
    ligne = {cle: _texte(source, *champs) for cle, champs in CHAMPS.items()}
    try:
        ligne["civilite"] = CIVILITES.get(int(source.get("civilite") or 0), "")
    except (TypeError, ValueError):
        ligne["civilite"] = ""
    ligne["date_naissance"] = _iso(source.get("dateNaissance"))
    voie = " ".join(x for x in (_texte(source, "numVoie"), _texte(source, "btqc"),
                                _texte(source, "nomVoie")) if x)
    ligne.update(adresse=voie, complement_adresse=_texte(source, "complementAdresse"),
                 code_postal=_texte(source, "codePostal"),
                 ville=_texte(source, "nomVille", "commune"),
                 pays=_texte(source, "nomPays"))
    return ligne


def _garde_carriere(element):
    """Type de contrat et niveau/échelon d'un élément de synthèse ; jamais
    le salaire ni le taux horaire."""
    if not element:
        return {"type_contrat": "", "niveau_echelon": ""}
    morceaux = []
    for n in range(1, 5):
        valeur = _texte(element, f"coeff{n}")
        if valeur:
            libelle = _texte(element, f"libelleCoeff{n}")
            morceaux.append(f"{libelle} {valeur}" if libelle else valeur)
    return {"type_contrat": _texte(element, "typeContrat"),
            "niveau_echelon": ", ".join(morceaux)}


def _element_courant(synthese, emploi):
    """L'élément de synthèse de l'emploi en cours (même identifiant), à
    défaut le plus récent."""
    ident = (emploi or {}).get("identifiantEmploi")
    meme = [e for e in synthese if ident is not None and e.get("identifiantEmploi") == ident]
    if meme:
        return meme[0]
    return max(synthese, key=lambda e: _date_lue(e.get("dateDebut")) or date.min,
               default=None)


def _date_entree(fiche_brute, emploi):
    """Début du contrat (`dateDebutContrat` de la fiche) plutôt que début de
    l'emploi, qui change à chaque avenant."""
    ident = (emploi or {}).get("identifiantEmploi")
    candidats = (fiche_brute or {}).get("emplois") or []
    meme = [e for e in candidats if e.get("identifiantEmploi") == ident] or candidats
    for e in meme:
        if _iso(e.get("dateDebutContrat")):
            return _iso(e.get("dateDebutContrat"))
    return _iso((emploi or {}).get("dateDebut"))


VIDE = dict.fromkeys(("prenom", "telephone", "civilite", "date_naissance", "ville_naissance",
                      "adresse", "complement_adresse", "code_postal", "ville", "pays",
                      "type_contrat", "niveau_echelon", "division", "service",
                      "etablissement", "emploi", "date_entree", "date_sortie"), "")


def _salarie(cfg, dossier, base, jour, axes=None):
    """Une ligne prête à écrire ; `None` si le matricule manque. Un appel
    illisible n'écarte pas le salarié : il garde ce que `ListeSalaries`
    donnait déjà (nom affiché, courriels), et l'échec est compté."""
    matricule = str(base.get("matriculeSalarie") or "").strip()
    if not matricule:
        return None, None
    problemes = []
    ligne = dict(VIDE, nom=(base.get("nomAffiche") or "").strip(),
                 mel=(base.get("mel") or "").strip(),
                 mel_perso=(base.get("melPerso") or "").strip())
    brute = None
    try:
        brute = fiche(cfg, dossier, matricule)
        detail = _garde(brute)
        if not (detail["nom"] or detail["prenom"]):
            detail.pop("nom"), detail.pop("prenom")
        ligne.update({k: v for k, v in detail.items()
                      if v or k not in ("mel", "mel_perso")})
    except SilaeErreur as err:
        problemes.append(f"{matricule} (fiche) : {err}")
    emploi = emploi_en_cours((brute or {}).get("emplois") or [], jour)
    try:
        ligne.update(_garde_carriere(
            _element_courant(synthese_carriere(cfg, dossier, matricule), emploi)))
    except SilaeErreur as err:
        problemes.append(f"{matricule} (carrière) : {err}")
    e = emploi or {}
    ligne.update(
        dossier=dossier, matricule=matricule,
        etablissement=_texte(e, "nomInterneEtablissement"),
        emploi=_texte(e, "intituleEmploi"),
        date_entree=_date_entree(brute, emploi),
        date_sortie=_iso(e.get("dateFin")),
    )
    mes_axes = (axes or {}).get(matricule, {})
    ligne["division"] = _axe(mes_axes, cfg.get("axe_division", "Division"))
    ligne["service"] = _axe(mes_axes, cfg.get("axe_service", "Service"))
    ligne["axes"] = json.dumps(mes_axes, ensure_ascii=False, sort_keys=True)
    return ligne, (problemes[0] if problemes else None)


def _axe(axes, nom):
    cible = (nom or "").casefold().strip()
    return next((v for k, v in axes.items() if k.casefold().strip() == cible), "")
