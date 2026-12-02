"""Essai à blanc contre le vrai Silae : `python3 -m silae essai [NOMBRE]`.

Fait les appels d'une synchronisation, étape par étape, sur un échantillon de
NOMBRE salariés (3 par défaut), et dit pour chacune si elle passe. **N'écrit
rien** : la base locale n'est pas ouverte.

Il vérifie aussi que les réponses ont la forme attendue : un champ absent
(pas vide : absent) veut dire que Silae ne répond pas comme le dit sa
documentation, et qu'une synchronisation perdrait cette information sans
bruit. Seuls des **noms de champs** sont affichés à ce titre, jamais leurs
valeurs : la fiche porte le numéro de sécurité sociale.
"""
import time
from datetime import date

from . import api
from .api import SilaeErreur

# Champs dont la synchronisation se sert, par réponse.
ATTENDUS = {
    "ListeSalaries": ("matriculeSalarie", "nomAffiche", "mel", "melPerso"),
    "LectureInformationsSalarie": ("nomUsuel", "prenom", "mel", "melPerso", "telPortable",
                                   "emplois"),
    "emplois de la fiche": ("dateDebut", "dateDebutContrat", "dateFin", "intituleEmploi", "emploiArchive",
                            "nomInterneEtablissement"),
    "ListeEtablissementsDossierPaie": ("nomInterne", "siret", "etablissementPrincipal"),
    "SalarieSyntheseCarriere": ("identifiantEmploi", "typeContrat", "coeff1", "libelleCoeff1"),
}

# Ce que l'essai dit renseigné ou vide, salarié par salarié (sans les valeurs).
REMPLISSAGE = (("civilité", "civilite"), ("naissance", "date_naissance"),
               ("ville de naissance", "ville_naissance"), ("adresse", "adresse"),
               ("téléphone", "telephone"), ("courriel", "mel"),
               ("contrat", "type_contrat"), ("niveau", "niveau_echelon"))


def _absents(element, nom):
    if not isinstance(element, dict):
        return list(ATTENDUS[nom])
    return [c for c in ATTENDUS[nom] if c not in element]


def essai(cfg=None, nombre=3, jour=None, dire=print):
    """Renvoie le nombre de problèmes trouvés (0 = prêt)."""
    cfg = cfg or api.get_config()
    jour = jour or date.today()
    problemes = 0

    def ok(texte, niveau=1):
        dire("  " * niveau + "[OK] " + texte)

    def ko(texte, niveau=1):
        nonlocal problemes
        problemes += 1
        dire("  " * niveau + "[!!] " + texte)

    dire("Essai à blanc : rien n'est écrit dans la base.")
    if not api.configure(cfg):
        dire("Silae " + api.etat(cfg) + " : remplissez .env (voir .env.example).")
        return 1
    dire(f"Silae : {api.etat(cfg)} ; API {cfg['url_api']}")
    if cfg["url_api"] != api.URL_API:
        dire("  (environnement de test)")
    if api.en_maintenance():
        dire("  Attention : Silae est en maintenance de 1 h à 5 h, des échecs sont à prévoir.")

    api.oublie_jeton()
    try:
        api._jeton_acces(cfg)
        ok("authentification : jeton obtenu", 0)
    except SilaeErreur as err:
        ko(f"{err}", 0)
        dire(_conseil_auth(str(err)))
        return problemes

    for dossier in cfg["dossiers"]:
        dire(f"Dossier {dossier}")
        try:
            etabs = api.etablissements(cfg, dossier)
            noms = {e["nom_interne"] for e in etabs}
            ok(f"{len(etabs)} établissement(s) : " + ", ".join(
                f"{e['nom_interne']} (SIRET {e['siret'] or '—'}"
                f"{', principal' if e['principal'] else ''})" for e in etabs))
        except SilaeErreur as err:
            ko(f"établissements : {err}")
            dire(_conseil_appel(str(err)))
            continue
        try:
            axes = api.axes_analytiques(cfg, dossier, jour)
            titres = sorted({t for a in axes.values() for t in a})
            if titres:
                ok("axes analytiques : " + ", ".join(titres))
            else:
                dire("    [--] aucun axe analytique : division et service resteront vides")
            for role, nom in (("division", cfg["axe_division"]), ("service", cfg["axe_service"])):
                if titres and nom.casefold() not in {t.casefold() for t in titres}:
                    ko(f"{role} : axe « {nom} » introuvable ; réglez SILAE_AXE_"
                       f"{role.upper()} sur l'un de : {', '.join(titres)}")
        except SilaeErreur as err:
            axes = {}
            ko(f"axes analytiques : {err} (division et service resteront vides)")
        try:
            actifs = api.salaries_actifs(cfg, dossier, jour)
        except SilaeErreur as err:
            ko(f"salariés : {err}")
            dire(_conseil_appel(str(err)))
            continue
        if not actifs:
            ko(f"aucun salarié actif au {jour.isoformat()} : dossier vide, ou droits"
               " de la configuration d'accès API trop restreints ?")
            continue
        ok(f"{len(actifs)} salarié(s) actif(s) au {jour.isoformat()}")
        absents = _absents(actifs[0], "ListeSalaries")
        if absents:
            ko("ListeSalaries : champ(s) absent(s) de la réponse : " + ", ".join(absents))

        echantillon = actifs[:max(0, nombre)]
        dire(f"  Échantillon de {len(echantillon)} salarié(s) :")
        debut = time.monotonic()
        for brut in echantillon:
            _un_salarie(cfg, dossier, brut, jour, noms, axes, ok, ko)
        if echantillon:
            par_salarie = (time.monotonic() - debut) / len(echantillon)
            dire(f"  Durée estimée de la synchronisation de ce dossier :"
                 f" ~{_duree(par_salarie * len(actifs))}"
                 f" ({len(actifs)} × 2 appels, {par_salarie:.1f} s par salarié)")

    dire("")
    if problemes:
        dire(f"Bilan : {problemes} problème(s). Corrigez avant de synchroniser.")
    else:
        dire("Bilan : tout passe. Prochaine étape : python3 -m silae synchronise")
    return problemes


def _un_salarie(cfg, dossier, brut, jour, etablissements_connus, axes, ok, ko):
    matricule = str(brut.get("matriculeSalarie") or "").strip()
    if not matricule:
        ko("un salarié sans matricule dans ListeSalaries", 2)
        return
    try:
        f = api.fiche(cfg, dossier, matricule)
        manque = _absents(f, "LectureInformationsSalarie")
        liste = f.get("emplois") or []
    except SilaeErreur as err:
        ko(f"{matricule} : {err}", 2)
        return
    try:
        synthese = api.synthese_carriere(cfg, dossier, matricule)
    except SilaeErreur as err:
        synthese = None
        ko(f"{matricule} : synthèse de carrière : {err} (contrat et niveau resteront vides)", 2)
    emploi = api.emploi_en_cours(liste, jour) or {}
    ident = dict(api._garde(f), **api._garde_carriere(
        api._element_courant(synthese or [], emploi)))
    etab = api._texte(emploi, "nomInterneEtablissement")
    a = axes.get(matricule, {})
    rempli = [n for n, cle in REMPLISSAGE if ident.get(cle)]
    vides = [n for n, cle in REMPLISSAGE if not ident.get(cle)]
    nom = f"{ident['nom']} {ident['prenom']}".strip() or (brut.get("nomAffiche") or "?")
    ok(f"{matricule} {nom} — {emploi.get('intituleEmploi') or 'fonction ?'} — {etab or '?'}"
       f" — {ident['type_contrat'] or 'contrat ?'}"
       f" — division {api._axe(a, cfg['axe_division']) or '?'},"
       f" service {api._axe(a, cfg['axe_service']) or '?'}", 2)
    if vides:
        ok("renseigné : " + (", ".join(rempli) or "rien") + " ; vide dans Silae : "
           + ", ".join(vides), 3)
    if manque:
        ko("fiche : champ(s) absent(s) de la réponse : " + ", ".join(manque), 3)
    if synthese and _absents(synthese[0], "SalarieSyntheseCarriere"):
        ko("synthèse : champ(s) absent(s) de la réponse : "
           + ", ".join(_absents(synthese[0], "SalarieSyntheseCarriere")), 3)
    if not liste:
        ko("aucun emploi renvoyé : établissement inconnu", 3)
    elif _absents(liste[0], "emplois de la fiche"):
        ko("emplois de la fiche : champ(s) absent(s) de la réponse : "
           + ", ".join(_absents(liste[0], "emplois de la fiche")), 3)
    if etab and etab not in etablissements_connus:
        ko(f"établissement « {etab} » absent de la liste des établissements"
           " (l'effectif ne le comptera pas)", 3)


def _duree(secondes):
    if secondes < 90:
        return f"{secondes:.0f} s"
    return f"{secondes / 60:.0f} min"


def _conseil_auth(message):
    m = message.lower()
    if "aadb2c90018" in m or "not registered" in m:
        return "  → SILAE_CLIENT_ID inconnu de Silae : recopiez-le du Portail API."
    if "client_secret" in m or "aadb2c90081" in m:
        return "  → SILAE_CLIENT_SECRET ne correspond pas au ClientID : régénérez-le au Portail API."
    if "invalid_grant" in m or "internal error" in m:
        return ("  → ClientSecret expiré, ou SILAE_SCOPE faux (laissez-le vide en production).")
    if "injoignable" in m:
        return "  → Réseau : payroll-api-auth.silae.fr doit être joignable en HTTPS."
    return "  → Vérifiez SILAE_CLIENT_ID et SILAE_CLIENT_SECRET (Portail API Silae)."


def _conseil_appel(message):
    m = message.lower()
    if "subscription" in m or "abonnement" in m:
        return ("  → SILAE_CLE_ABONNEMENT : clé de la configuration d'accès API, rattachée"
                " au même ClientID (Portail API, menu de la configuration).")
    if "autorisation" in m or "403" in m or "droit" in m:
        return ("  → Ce dossier n'est peut-être pas dans la configuration d'accès API,"
                " ou l'utilisateur Silae de la configuration n'a pas les droits"
                " « fiches salariés ».")
    return ""
