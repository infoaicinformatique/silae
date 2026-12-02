"""Recopie des salariés actifs de Silae dans la base locale.

- **Un dossier est réécrit en entier** : un salarié parti disparaît.
- **Une panne ne vide rien** : si la liste d'un dossier échoue, ses lignes
  précédentes restent telles quelles.
- **Une fiche illisible n'écarte pas le salarié** : il garde ce que
  `ListeSalaries` donnait (nom affiché, courriels) et l'échec est compté.
- **Zéro salarié n'efface pas une copie non vide** : un dossier ne se vide
  pas d'un jour à l'autre ; c'est bien plus probablement un droit retiré ou
  une réponse mal comprise. La copie reste, l'échec est signalé.
- `synchronise()` ne lève jamais : elle tourne dans une tâche planifiée
  qu'une exception arrêterait sans bruit.
"""
from datetime import date, datetime, timedelta

from . import api
from .api import SilaeErreur
from .stockage import COLONNES, base, dernier_etat

PERIODE_H = 24                   # une synchronisation par jour suffit
REESSAI_H = 1                    # après un échec, on retente plus tôt
MAX_ERREURS_LISTEES = 5


def synchronise_dossier(cfg, dossier, jour=None):
    """Recopie un dossier ; lève `SilaeErreur` si la liste elle-même échoue —
    la base n'est alors pas touchée. Renvoie (nombre, problèmes)."""
    jour = jour or date.today()
    etabs = api.etablissements(cfg, dossier)
    lignes, problemes = [], []
    try:
        axes = api.axes_analytiques(cfg, dossier, jour)
    except SilaeErreur as err:          # division et service resteront vides
        axes = {}
        problemes.append(f"axes analytiques : {err}")
    for brut in api.salaries_actifs(cfg, dossier, jour):
        ligne, probleme = api._salarie(cfg, dossier, brut, jour, axes)
        if ligne:
            lignes.append(ligne)
        if probleme:
            problemes.append(probleme)
    with base() as conn:
        if not lignes:
            avant = conn.execute("SELECT COUNT(*) FROM salaries WHERE dossier=?",
                                 (dossier,)).fetchone()[0]
            if avant:
                raise SilaeErreur(f"Silae ne renvoie aucun salarié actif alors que la"
                                  f" copie en compte {avant} : copie conservée")
        for e in etabs:
            conn.execute(
                "INSERT INTO etablissements (dossier, nom_interne, siret, principal, vu_le)"
                " VALUES (?,?,?,?,datetime('now')) ON CONFLICT(dossier, nom_interne)"
                " DO UPDATE SET siret=excluded.siret, principal=excluded.principal,"
                " vu_le=excluded.vu_le",
                (dossier, e["nom_interne"], e["siret"], e["principal"]))
        noms = [e["nom_interne"] for e in etabs]
        if noms:
            conn.execute(
                f"DELETE FROM etablissements WHERE dossier=? AND nom_interne NOT IN"
                f" ({','.join('?' * len(noms))})", (dossier, *noms))
        conn.execute("DELETE FROM salaries WHERE dossier=?", (dossier,))
        cols = ("dossier", "matricule", "nom", "prenom", "mel", "mel_perso", "telephone",
                "emploi", "etablissement", "date_entree") + COLONNES
        conn.executemany(
            f"INSERT INTO salaries ({', '.join(cols)}, vu_le)"
            f" VALUES ({', '.join(':' + c for c in cols)}, datetime('now'))", lignes)
        conn.commit()
    return len(lignes), problemes


def synchronise(cfg=None, jour=None):
    """Tous les dossiers ; ne lève jamais. Renvoie le résumé enregistré."""
    cfg = cfg or api.get_config()
    if not api.configure(cfg):
        return "non configuré (" + ", ".join(api.manquants(cfg)) + " manquant)"
    morceaux, problemes, echec = [], [], False
    for dossier in cfg["dossiers"]:
        try:
            n, probs = synchronise_dossier(cfg, dossier, jour)
            morceaux.append(f"{dossier} : {n} salarié(s)")
            problemes += probs
        except SilaeErreur as err:
            echec = True
            morceaux.append(f"{dossier} : échec — {err}")
        except Exception as err:                     # noqa: BLE001
            echec = True
            morceaux.append(f"{dossier} : erreur — {err}")
    resume = " ; ".join(morceaux)
    if problemes:
        resume += (f" — {len(problemes)} fiche(s) incomplète(s) : "
                   + " | ".join(problemes[:MAX_ERREURS_LISTEES]))
    _note(resume, not echec)
    return resume


def _note(resume, reussi):
    try:
        with base() as conn:
            conn.execute(
                "INSERT INTO etat (id, tente_le, reussi_le, dernier_ok, resultat)"
                " VALUES (1, datetime('now'), CASE WHEN ? THEN datetime('now') END, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET tente_le=excluded.tente_le,"
                " reussi_le=COALESCE(excluded.reussi_le, etat.reussi_le),"
                " dernier_ok=excluded.dernier_ok, resultat=excluded.resultat",
                (1 if reussi else 0, 1 if reussi else 0, resume[:1000]))
            conn.commit()
    except Exception:                                # noqa: BLE001
        pass


def synchronise_si_du(maintenant=None):
    """Pour une tâche planifiée lancée souvent : synchronise une fois par jour,
    une heure après un échec. Renvoie le résumé, ou None si rien n'était dû."""
    try:
        cfg = api.get_config()
        if not api.configure(cfg) or api.en_maintenance():
            return None
        maintenant = maintenant or datetime.utcnow()
        e = dernier_etat()
        tente = e.get("tente_le")
        if tente:
            delai = PERIODE_H if e.get("dernier_ok") else REESSAI_H
            if maintenant - datetime.fromisoformat(tente) < timedelta(hours=delai):
                return None
        return synchronise(cfg)
    except Exception:                                # noqa: BLE001
        return None
