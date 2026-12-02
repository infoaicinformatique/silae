"""Assemble le skill « silae-identites » : `python3 outils/construire_skill.py`.

Le skill (`skill/silae-identites/`) ne contient dans le dépôt que ses textes ;
le connecteur y est copié à l'assemblage, depuis les sources du dépôt, pour
qu'il n'existe jamais deux versions du code. Résultat :

  dist/silae-identites/          le dossier du skill, prêt à copier dans
                                 ~/.claude/skills/ ou .claude/skills/ d'un projet
  dist/silae-identites.skill     la même chose en archive, à importer dans
                                 Claude (Paramètres → Capacités → Skills)

Les tests du connecteur sont relancés depuis la copie : un skill dont le code
embarqué ne passe pas ses tests n'est pas produit.
"""
import os
import shutil
import subprocess
import sys
import zipfile

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOM = "silae-identites"
SOURCE = os.path.join(RACINE, "skill", NOM)
DIST = os.path.join(RACINE, "dist")
CIBLE = os.path.join(DIST, NOM)
# Ce qui va dans scripts/ : (source dans le dépôt, nom dans le skill).
EMBARQUE = ["silae", "tests", "deploy", "run_tests.py", "requirements.txt", ".env.example"]
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "data", ".env", "*.db", "*.xlsx")


def construit():
    shutil.rmtree(CIBLE, ignore_errors=True)
    shutil.copytree(SOURCE, CIBLE, ignore=IGNORE)
    scripts = os.path.join(CIBLE, "scripts")
    os.makedirs(scripts, exist_ok=True)
    for nom in EMBARQUE:
        src = os.path.join(RACINE, nom)
        dst = os.path.join(scripts, nom)
        if os.path.isdir(src):
            shutil.copytree(src, dst, ignore=IGNORE)
        else:
            shutil.copy2(src, dst)

    essai = subprocess.run([sys.executable, "run_tests.py"], cwd=scripts,
                           capture_output=True, text=True)
    shutil.rmtree(os.path.join(scripts, "tests", "__pycache__"), ignore_errors=True)
    for dossier, _, _ in os.walk(scripts):
        shutil.rmtree(os.path.join(dossier, "__pycache__"), ignore_errors=True)
    if essai.returncode != 0:
        sys.stderr.write(essai.stdout + essai.stderr)
        sys.exit("tests en échec dans la copie embarquée : skill non produit")

    archive = os.path.join(DIST, NOM + ".skill")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for dossier, _, fichiers in os.walk(CIBLE):
            for f in sorted(fichiers):
                chemin = os.path.join(dossier, f)
                z.write(chemin, os.path.relpath(chemin, DIST))
    print(f"{CIBLE}\n{archive}")


if __name__ == "__main__":
    construit()
