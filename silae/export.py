"""Export Excel des salariés.

Aucune cellule ne sort en formule : openpyxl écrit en formule toute chaîne
commençant par « = », et les libellés viennent tels quels de Silae."""
from io import BytesIO

COLONNES = (  # (en-tête, clé, largeur)
    ("Matricule", "matricule", 12), ("Civilité", "civilite", 8), ("Nom", "nom", 20),
    ("Prénom", "prenom", 18), ("Site", "site", 24), ("Division", "division", 16),
    ("Service", "service", 16), ("Fonction", "emploi", 24),
    ("Type de contrat", "type_contrat", 18), ("Niveau-Échelon", "niveau_echelon", 22),
    ("Entrée", "date_entree", 12), ("Sortie", "date_sortie", 12),
    ("Téléphone", "telephone", 16), ("Courriel pro", "mel", 30),
    ("Courriel perso", "mel_perso", 30), ("Adresse", "adresse", 30),
    ("Complément", "complement_adresse", 20), ("Code postal", "code_postal", 10),
    ("Ville", "ville", 18), ("Pays", "pays", 12), ("Date de naissance", "date_naissance", 14),
    ("Ville de naissance", "ville_naissance", 18), ("Dossier", "dossier", 10),
    ("Nom interne Silae", "etablissement", 22),
)
ENTETES = [c[0] for c in COLONNES]


def classeur(salaries):
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = "Effectifs"
    ws.append(ENTETES)
    for s in salaries:
        ws.append([s.get(cle) or "" for _, cle, _ in COLONNES])
    for i, (_, _, largeur) in enumerate(COLONNES, 1):
        ws.column_dimensions[get_column_letter(i)].width = largeur
    ws.freeze_panes = "A2"
    for row in ws.iter_rows():
        for cell in row:
            if cell.data_type == "f":
                cell.data_type = "s"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
