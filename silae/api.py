"""Client de l'API REST « Silae Paie » : qui travaille où.

Lit, pour chaque dossier de paie, les établissements, les salariés actifs à
une date, la fiche de chacun et son emploi en cours. Aucun montant n'est lu.
Documentation officielle : https://silae-api.document360.io

- Authentification OAuth2 « client credentials » sur `payroll-api-auth.silae.fr`,
  jeton réutilisé tant qu'il vit (Silae limite à 60 jetons par minute).
- Chaque appel est un POST JSON sur `payroll-api.silae.fr/payroll`, avec les
  en-têtes `Authorization`, `Ocp-Apim-Subscription-Key` et `dossiers`.
- **Liste blanche** (`CHAMPS`) : la fiche Silae porte le numéro de sécurité
  sociale, la date de naissance, la nationalité… rien de cela ne sort de
  `_garde()`.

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
}

# Ce qui est gardé d'une fiche salarié, et rien d'autre. Clé locale ← champ
# de `LectureInformationsSalarie`.
CHAMPS = {
    "nom": ("nomUsuel", "nomMarital", "nomNaissance"),   # le premier non vide
    "prenom": ("prenom",),
    "mel": ("mel",),
    "mel_perso": ("melPerso",),
    "telephone": ("telPortable", "telPortablePro", "telBureau"),
}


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


def appel(cfg, chemin, corps, dossier=None):
    """POST JSON sur `<url_api><chemin>` ; renvoie la réponse décodée."""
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


def emplois(cfg, dossier, matricule):
    """Emplois en cours ET archivés (`typeEmplois` 1) : `emploi_en_cours`
    choisit, et retombe sur le plus récent si aucun n'est en cours."""
    chemin = "/v1/SalarieEmplois/ListeSalarieEmplois"
    rep = appel(cfg, chemin, {"typeEmplois": 1, "matriculeSalarie": matricule,
                              "numeroDossier": dossier}, dossier)
    return _liste(rep, "listeSalarieEmplois", chemin)


def _garde(source):
    """La fiche réduite à la liste blanche. Rien d'autre ne sort d'ici."""
    ligne = {}
    for cle, champs in CHAMPS.items():
        ligne[cle] = next((str(source[c]).strip() for c in champs
                           if source.get(c) and str(source[c]).strip()), "")
    return ligne


def _salarie(cfg, dossier, base, jour):
    """Une ligne prête à écrire ; `None` si le matricule manque. Une fiche ou
    une liste d'emplois illisible n'écarte pas le salarié : il garde ce que
    `ListeSalaries` donnait déjà (nom affiché, courriels), et l'échec est
    compté."""
    matricule = str(base.get("matriculeSalarie") or "").strip()
    if not matricule:
        return None, None
    probleme = None
    ligne = {"nom": (base.get("nomAffiche") or "").strip(), "prenom": "",
             "mel": (base.get("mel") or "").strip(),
             "mel_perso": (base.get("melPerso") or "").strip(), "telephone": ""}
    try:
        detail = _garde(fiche(cfg, dossier, matricule))
        if detail["nom"] or detail["prenom"]:
            ligne["nom"], ligne["prenom"] = detail["nom"], detail["prenom"]
        for cle in ("mel", "mel_perso", "telephone"):
            ligne[cle] = detail[cle] or ligne[cle]
    except SilaeErreur as err:
        probleme = f"{matricule} (fiche) : {err}"
    emploi = None
    try:
        emploi = emploi_en_cours(emplois(cfg, dossier, matricule), jour)
    except SilaeErreur as err:
        probleme = probleme or f"{matricule} (emplois) : {err}"
    debut = _date_lue((emploi or {}).get("dateDebut"))
    ligne.update(
        dossier=dossier, matricule=matricule,
        etablissement=((emploi or {}).get("nomInterneEtablissement") or "").strip(),
        emploi=((emploi or {}).get("intituleEmploi") or "").strip(),
        date_entree=(debut.isoformat() if debut else ""),
    )
    return ligne, probleme


