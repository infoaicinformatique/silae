"""Lance la suite : `python3 run_tests.py [module]`. Bibliothèque standard
seulement (unittest) ; openpyxl pour les tests d'export."""
import os
import sys
import unittest

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
sys.path.insert(0, os.path.join(ICI, "tests"))

if __name__ == "__main__":
    noms = sys.argv[1:]
    chargeur = unittest.defaultTestLoader
    suite = (chargeur.loadTestsFromNames(noms) if noms
             else chargeur.discover(os.path.join(ICI, "tests")))
    resultat = unittest.TextTestRunner(verbosity=1).run(suite)
    sys.exit(0 if resultat.wasSuccessful() else 1)
