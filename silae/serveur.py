"""Petite API HTTP en lecture seule sur la copie locale : `python3 -m silae serveur`.

Elle lit la base SQLite, jamais Silae directement : elle répond même quand
Silae est en panne, et la synchronisation reste l'affaire de la tâche
planifiée.

  GET /sante                          état de la dernière synchronisation (sans jeton)
  GET /salaries                       tous les salariés actifs
      ?etablissement=…                filtre sur le site (nom interne ou libellé)
      ?q=…                            recherche nom, prénom, matricule ou courriel
  GET /salaries/{matricule}           un salarié (?dossier=… si le matricule
                                      existe dans plusieurs dossiers)
  GET /etablissements                 établissements et effectifs

Toutes les routes sauf /sante exigent `Authorization: Bearer <SILAE_API_JETON>`.
Sans jeton configuré, le serveur refuse de démarrer. Il écoute sur
127.0.0.1 par défaut : l'exposer sur le réseau (SILAE_API_HOTE=0.0.0.0) ne
se fait que derrière un proxy HTTPS.

Le journal n'écrit que la méthode, le chemin sans paramètres et le statut :
une recherche par nom ne laisse pas de trace.
"""
import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from . import stockage

HOTE = "127.0.0.1"
PORT = 8765
LONGUEUR_MIN_JETON = 24

# Ce que l'API rend d'un salarié, dans cet ordre. Rien d'autre.
CHAMPS = ("matricule", "dossier", "civilite", "nom", "prenom", "date_naissance",
          "ville_naissance", "adresse", "complement_adresse", "code_postal", "ville",
          "pays", "telephone", "mel", "mel_perso", "site", "etablissement", "siret",
          "division", "service", "fonction", "type_contrat", "niveau_echelon",
          "date_entree", "date_sortie", "axes", "vu_le")


def fiche(s):
    """Une ligne de la base → l'objet JSON rendu par l'API."""
    s = dict(s, fonction=s.get("emploi", ""))
    out = {k: s.get(k) or "" for k in CHAMPS}
    try:
        out["axes"] = json.loads(s.get("axes") or "{}")
    except ValueError:
        out["axes"] = {}
    return out


def _cherche(salaries, q):
    q = q.casefold().strip()
    return [s for s in salaries if any(
        q in (s.get(k) or "").casefold()
        for k in ("nom", "prenom", "matricule", "mel", "mel_perso"))]


class Gestionnaire(BaseHTTPRequestHandler):
    jeton = ""
    server_version = "silae-identites"
    sys_version = ""

    def log_message(self, format, *args):           # noqa: A002 — signature imposée
        pass

    def _journal(self, statut):
        print(f"{self.command} {urlsplit(self.path).path} {statut}", file=sys.stderr)

    def _repond(self, statut, corps):
        brut = json.dumps(corps, ensure_ascii=False, indent=1).encode("utf-8")
        self.send_response(statut)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(brut)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(brut)
        self._journal(statut)

    def _autorise(self):
        recu = self.headers.get("Authorization", "")
        attendu = "Bearer " + self.jeton
        return hmac.compare_digest(recu.encode("utf-8"), attendu.encode("utf-8"))

    def do_GET(self):                                # noqa: N802 — nom imposé
        url = urlsplit(self.path)
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        morceaux = [unquote(m) for m in url.path.strip("/").split("/") if m]
        try:
            if morceaux == ["sante"]:
                e = stockage.dernier_etat()
                return self._repond(200, {
                    "derniere_tentative": e.get("tente_le"),
                    "derniere_reussite": e.get("reussi_le"),
                    "dernier_ok": bool(e.get("dernier_ok")),
                    "salaries": len(stockage.salaries())})
            if not self._autorise():
                return self._repond(401, {"erreur": "jeton absent ou faux"})
            if morceaux == ["salaries"]:
                lignes = stockage.salaries(params.get("etablissement"))
                if params.get("q"):
                    lignes = _cherche(lignes, params["q"])
                return self._repond(200, [fiche(s) for s in lignes])
            if len(morceaux) == 2 and morceaux[0] == "salaries":
                lignes = [s for s in stockage.salaries() if s["matricule"] == morceaux[1]
                          and params.get("dossier", s["dossier"]) == s["dossier"]]
                if not lignes:
                    return self._repond(404, {"erreur": "matricule inconnu"})
                if len(lignes) > 1:
                    return self._repond(409, {
                        "erreur": "matricule présent dans plusieurs dossiers : ajoutez ?dossier=",
                        "dossiers": [s["dossier"] for s in lignes]})
                return self._repond(200, fiche(lignes[0]))
            if morceaux == ["etablissements"]:
                lignes, sans = stockage.effectifs()
                return self._repond(200, {"etablissements": lignes, "sans_etablissement": sans})
            return self._repond(404, {"erreur": "route inconnue"})
        except Exception as err:                     # noqa: BLE001
            return self._repond(500, {"erreur": type(err).__name__})

    def _refuse(self):
        self._repond(405, {"erreur": "lecture seule"})

    do_POST = do_PUT = do_DELETE = do_PATCH = _refuse  # noqa: N815


def config(env=None):
    env = os.environ if env is None else env
    return {"hote": (env.get("SILAE_API_HOTE") or HOTE).strip(),
            "port": int((env.get("SILAE_API_PORT") or PORT)),
            "jeton": (env.get("SILAE_API_JETON") or "").strip()}


def cree(cfg):
    """Le serveur, prêt à `serve_forever()` ; lève ValueError sans jeton sûr."""
    if len(cfg["jeton"]) < LONGUEUR_MIN_JETON:
        raise ValueError(f"SILAE_API_JETON absent ou trop court (au moins {LONGUEUR_MIN_JETON}"
                         " caractères ; par exemple : python3 -c \"import secrets;"
                         " print(secrets.token_urlsafe(32))\")")
    gestionnaire = type("G", (Gestionnaire,), {"jeton": cfg["jeton"]})
    return ThreadingHTTPServer((cfg["hote"], cfg["port"]), gestionnaire)


def lance():
    try:
        serveur = cree(config())
    except ValueError as err:
        print(err, file=sys.stderr)
        return 2
    hote, port = serveur.server_address[:2]
    print(f"API d'identité Silae sur http://{hote}:{port} (lecture seule)", file=sys.stderr)
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        serveur.server_close()
    return 0
