"""Export Excel des salariés.

Aucune cellule ne sort en formule : openpyxl écrit en formule toute chaîne
commençant par « = », et les libellés viennent tels quels de Silae."""
from io import BytesIO

ENTETES = ["Établissement", "Nom", "Prénom", "Emploi", "Courriel pro", "Courriel perso",
           "Téléphone", "Entrée", "Matricule", "Dossier", "Nom interne Silae"]
LARGEURS = (24, 20, 18, 24, 30, 30, 16, 12, 12, 10, 22)


def classeur(salaries):
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = "Effectifs"
    ws.append(ENTETES)
    for s in salaries:
        ws.append([s["site"] or "", s["nom"], s["prenom"], s["emploi"], s["mel"],
                   s["mel_perso"], s["telephone"], s["date_entree"], s["matricule"],
                   s["dossier"], s["etablissement"]])
    for i, largeur in enumerate(LARGEURS, 1):
        ws.column_dimensions[get_column_letter(i)].width = largeur
    ws.freeze_panes = "A2"
    for row in ws.iter_rows():
        for cell in row:
            if cell.data_type == "f":
                cell.data_type = "s"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
