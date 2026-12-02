"""Copie locale des effectifs, en SQLite.

Les consultations lisent cette copie et non Silae : elles marchent même quand
l'API ne répond pas, et disent de quand date la copie. Liste blanche de
colonnes — jamais de numéro de sécurité sociale, de date de naissance ni
d'adresse postale."""
import os
import sqlite3
from contextlib import contextmanager

from .envfile import RACINE

SCHEMA = """
-- Salariés actifs au jour de la dernière synchronisation, dossier par dossier.
-- Réécrit en entier : un salarié parti disparaît, rien n'est archivé.
CREATE TABLE IF NOT EXISTS salaries (
    dossier TEXT NOT NULL,
    matricule TEXT NOT NULL,
    nom TEXT NOT NULL DEFAULT '',
    prenom TEXT NOT NULL DEFAULT '',
    mel TEXT NOT NULL DEFAULT '',
    mel_perso TEXT NOT NULL DEFAULT '',
    telephone TEXT NOT NULL DEFAULT '',
    emploi TEXT NOT NULL DEFAULT '',
    etablissement TEXT NOT NULL DEFAULT '',     -- nomInterne Silae
    date_entree TEXT NOT NULL DEFAULT '',
    vu_le TEXT NOT NULL,
    PRIMARY KEY (dossier, matricule)
);
-- Établissements Silae. `libelle` : nom d'affichage choisi localement (le
-- restaurant, le site…) ; vide = on affiche le nom interne Silae. Il survit
-- aux synchronisations.
CREATE TABLE IF NOT EXISTS etablissements (
    dossier TEXT NOT NULL,
    nom_interne TEXT NOT NULL,
    siret TEXT NOT NULL DEFAULT '',
    principal INTEGER NOT NULL DEFAULT 0,
    libelle TEXT NOT NULL DEFAULT '',
    vu_le TEXT NOT NULL,
    PRIMARY KEY (dossier, nom_interne)
);
-- Dernière synchronisation (une ligne).
CREATE TABLE IF NOT EXISTS etat (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    tente_le TEXT,
    reussi_le TEXT,
    dernier_ok INTEGER NOT NULL DEFAULT 0,
    resultat TEXT
);
"""


def chemin():
    return os.environ.get("SILAE_DB_PATH") or os.path.join(RACINE, "data", "silae.db")


def connexion():
    fichier = chemin()
    os.makedirs(os.path.dirname(os.path.abspath(fichier)), exist_ok=True)
    conn = sqlite3.connect(fichier, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def base():
    conn = connexion()
    try:
        yield conn
    finally:
        conn.close()


def dernier_etat():
    with base() as conn:
        row = conn.execute("SELECT * FROM etat WHERE id=1").fetchone()
        return dict(row) if row else {}


def salaries(etablissement=None):
    """Salariés, avec le libellé d'affichage de leur établissement. Filtre
    facultatif sur le nom interne ou le libellé (sans casse)."""
    with base() as conn:
        rows = conn.execute(
            "SELECT s.*, e.siret, COALESCE(NULLIF(e.libelle, ''), s.etablissement) AS site"
            " FROM salaries s LEFT JOIN etablissements e"
            " ON e.dossier = s.dossier AND e.nom_interne = s.etablissement"
            " ORDER BY site COLLATE NOCASE, s.nom COLLATE NOCASE, s.prenom COLLATE NOCASE"
        ).fetchall()
    out = [dict(r) for r in rows]
    if etablissement:
        cible = etablissement.casefold()
        out = [s for s in out
               if cible in (s["etablissement"].casefold(), (s["site"] or "").casefold())]
    return out


def effectifs():
    """Effectif par établissement, établissements vides compris (un site sans
    personne doit se voir, pas disparaître)."""
    with base() as conn:
        rows = conn.execute(
            "SELECT e.dossier, e.nom_interne, e.siret, e.libelle,"
            " (SELECT COUNT(*) FROM salaries s WHERE s.dossier=e.dossier"
            "  AND s.etablissement=e.nom_interne) AS effectif"
            " FROM etablissements e ORDER BY e.dossier, e.nom_interne").fetchall()
        sans = conn.execute(
            "SELECT COUNT(*) FROM salaries s WHERE NOT EXISTS (SELECT 1 FROM etablissements e"
            " WHERE e.dossier=s.dossier AND e.nom_interne=s.etablissement)").fetchone()[0]
    return [dict(r) for r in rows], sans


def pose_libelle(dossier, nom_interne, libelle):
    with base() as conn:
        n = conn.execute("UPDATE etablissements SET libelle=? WHERE dossier=? AND nom_interne=?",
                         (libelle.strip(), dossier, nom_interne)).rowcount
        conn.commit()
    return n
