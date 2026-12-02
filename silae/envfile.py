"""Lecture du fichier `.env` à la racine du projet.

Syntaxe de systemd (`EnvironmentFile=`) et rien de plus : `CLE=valeur`,
commentaires `#`, guillemets facultatifs, pas d'`export` ni de `$VAR`. Une
variable déjà présente dans l'environnement n'est jamais écrasée — c'est ce
qui permet au même fichier d'être lu par systemd et par Python sans que les
deux ne se contredisent."""
import os
import re
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOM = ".env"
_LIGNE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


def lit(texte):
    paires, rebuts = [], []
    for numero, brute in enumerate(texte.splitlines(), 1):
        ligne = brute.strip()
        if not ligne or ligne.startswith("#"):
            continue
        trouve = _LIGNE.match(ligne)
        if not trouve:
            rebuts.append((numero, ligne))
            continue
        cle, valeur = trouve.group(1), trouve.group(2).strip()
        if len(valeur) >= 2 and valeur[0] == valeur[-1] and valeur[0] in "\"'":
            valeur = valeur[1:-1]
        paires.append((cle, valeur))
    return paires, rebuts


def charge(racine=None, env=None, journal=None):
    """Pose les variables du fichier qui manquent encore ; renvoie leurs clés.
    Fichier absent : rien, en silence."""
    env = os.environ if env is None else env
    journal = sys.stderr if journal is None else journal
    try:
        with open(os.path.join(racine or RACINE, NOM), encoding="utf-8") as f:
            texte = f.read()
    except FileNotFoundError:
        return []
    except OSError as err:
        print(f"{NOM} : non lu ({err})", file=journal)
        return []
    paires, rebuts = lit(texte)
    for numero, ligne in rebuts:
        print(f"{NOM}:{numero} : ligne ignorée (CLE=valeur attendu) : {ligne}", file=journal)
    posees = []
    for cle, valeur in paires:
        if cle not in env:
            env[cle] = valeur
            posees.append(cle)
    return posees
