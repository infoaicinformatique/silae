"""Ligne de commande : `python3 -m silae <commande>`.

  etat                       réglages (sans secret) et dernière synchronisation
  essai [NOMBRE]             essai à blanc contre Silae (rien n'est écrit),
                             sur NOMBRE salariés par dossier (3 par défaut)
  synchronise                recopie les salariés actifs depuis Silae
  synchronise-si-du          idem, au plus une fois par jour (tâche planifiée)
  serveur                    petite API HTTP en lecture seule (voir silae/serveur.py)
  effectifs                  effectif par établissement
  liste [ETABLISSEMENT]      salariés, éventuellement d'un seul établissement
  export FICHIER.xlsx [ETAB] classeur Excel des salariés
  libelle DOSSIER NOM_INTERNE "Libellé"
                             nom d'affichage d'un établissement (vide = aucun)
"""
import sys

from . import api, essai, export, stockage, synchro
from .envfile import charge


def _etat():
    print("Silae :", api.etat())
    print("Base  :", stockage.chemin())
    e = stockage.dernier_etat()
    if e.get("tente_le"):
        print(f"Dernière synchronisation : {e['tente_le']} UTC"
              f" ({'réussie' if e.get('dernier_ok') else 'ÉCHEC'})")
        print("  ", e.get("resultat") or "")
        if not e.get("dernier_ok") and e.get("reussi_le"):
            print(f"Dernière réussite : {e['reussi_le']} UTC")
    else:
        print("Aucune synchronisation pour l'instant.")
    return 0


def _effectifs():
    lignes, sans = stockage.effectifs()
    total = sum(l["effectif"] for l in lignes) + sans
    for l in lignes:
        nom = l["libelle"] or l["nom_interne"]
        extra = f"  ({l['nom_interne']})" if l["libelle"] else ""
        print(f"{l['effectif']:>5}  {nom}{extra}  [dossier {l['dossier']}, SIRET {l['siret'] or '—'}]")
    if sans:
        print(f"{sans:>5}  (établissement inconnu ou emploi illisible)")
    print(f"{total:>5}  TOTAL")
    return 0


def _liste(etab=None):
    for s in stockage.salaries(etab):
        print(" | ".join([s["site"] or "?", f"{s['nom']} {s['prenom']}".strip(),
                          s["emploi"] or "—", s["mel"] or "—", s["mel_perso"] or "—",
                          s["telephone"] or "—", s["date_entree"] or "—"]))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    charge()
    if not argv or argv[0] in ("-h", "--help", "aide"):
        print(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    if cmd == "etat":
        return _etat()
    if cmd == "essai":
        nombre = int(args[0]) if args and args[0].isdigit() else 3
        return 1 if essai.essai(nombre=nombre) else 0
    if cmd == "synchronise":
        if api.en_maintenance():
            print("Attention : Silae est en maintenance de 1 h à 5 h.", file=sys.stderr)
        resume = synchro.synchronise()
        print(resume)
        return 0 if stockage.dernier_etat().get("dernier_ok") else 1
    if cmd == "synchronise-si-du":
        resume = synchro.synchronise_si_du()
        if resume:
            print(resume)
        return 0
    if cmd == "serveur":
        from . import serveur
        return serveur.lance()
    if cmd == "effectifs":
        return _effectifs()
    if cmd == "liste":
        return _liste(args[0] if args else None)
    if cmd == "export" and args:
        lignes = stockage.salaries(args[1] if len(args) > 1 else None)
        with open(args[0], "wb") as f:
            f.write(export.classeur(lignes))
        print(f"{len(lignes)} salarié(s) écrit(s) dans {args[0]}")
        return 0
    if cmd == "libelle" and len(args) == 3:
        n = stockage.pose_libelle(*args)
        print("libellé posé" if n else "établissement inconnu (lancez d'abord une synchronisation)")
        return 0 if n else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
