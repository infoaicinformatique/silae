"""Ce qui doit tenir : rien d'autre que la liste blanche n'est écrit (la fiche
Silae porte le numéro de sécurité sociale), un salarié parti disparaît, une
panne ne vide rien, l'établissement est celui de l'emploi en cours. Aucun
test ne joint Silae : `FauxSilae` remplace `api._http`."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from io import BytesIO
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from silae import api, essai, export, stockage, synchro          # noqa: E402
from silae.__main__ import main                            # noqa: E402
from silae.envfile import charge                           # noqa: E402

ENV = {"SILAE_CLIENT_ID": "id-client", "SILAE_CLIENT_SECRET": "TresSecret",
       "SILAE_CLE_ABONNEMENT": "cle-abo", "SILAE_DOSSIERS": "D1"}
JOUR = date(2026, 12, 2)
NIR = "1850575123456"


class FauxSilae:
    """L'API, en mémoire. `salaries` : matricule → (fiche, emplois).
    `pannes` : chemins qui répondent 500."""

    def __init__(self, salaries, etabs=(("Cuisine", "111"), ("Plage", "222")), pannes=(),
                 renomme=None):
        self.salaries, self.etabs, self.pannes = salaries, etabs, set(pannes)
        self.renomme = renomme or {}      # clé de réponse → autre nom (format changé)
        self.appels, self.corps, self.jetons = [], [], 0

    def __call__(self, methode, url, corps, entetes):
        if url == api.URL_JETON:
            self.jetons += 1
            return 200, json.dumps({"access_token": "J", "expires_in": 3600}).encode()
        chemin = url[len(api.URL_API):]
        self.appels.append((chemin, entetes))
        if chemin in self.pannes:
            return 500, json.dumps({"errors": [{"code": "X", "message": "panne"}]}).encode()
        req = json.loads(corps)
        self.corps.append((chemin, req))
        if chemin.endswith("ListeEtablissementsDossierPaie"):
            rep = {"informationsEtablissements": [
                {"nomInterne": n, "siret": s, "etablissementPrincipal": i == 0}
                for i, (n, s) in enumerate(self.etabs)]}
        elif chemin.endswith("ListeSalaries"):
            rep = {"listeSalariesInformations": [
                {"matriculeSalarie": m, "nomAffiche": f["nomUsuel"].upper(),
                 "mel": f.get("mel"), "melPerso": f.get("melPerso"),
                 "numeroSecuriteSociale": NIR}
                for m, (f, _) in self.salaries.items()]}
        elif chemin.endswith("LectureInformationsSalarie"):
            rep = {"salarie": dict(self.salaries[req["matricule"]][0],
                                   numeroSecuriteSociale=NIR,
                                   dateNaissance="1985-05-01T00:00:00",
                                   nomVoie="rue secrète")}
        elif chemin.endswith("ListeSalarieEmplois"):
            rep = {"listeSalarieEmplois": self.salaries[req["matriculeSalarie"]][1]}
        else:
            return 404, b"{}"
        rep = {self.renomme.get(k, k): v for k, v in rep.items()}
        return 200, json.dumps(rep).encode()


def _emploi(etab, debut="2024-01-01T00:00:00", fin=None, archive=False, titre="Serveur"):
    return {"identifiantEmploi": 1, "dateDebut": debut, "dateFin": fin,
            "intituleEmploi": titre, "emploiArchive": archive,
            "nomInterneEtablissement": etab}


def _fiche(nom, prenom, perso=""):
    return {"nomUsuel": nom, "prenom": prenom, "mel": f"{prenom.lower()}@pro.example",
            "melPerso": perso, "telPortable": "0600000000"}


def _deux():
    return {"M1": (_fiche("Martin", "Léa", "lea@perso.example"), [_emploi("Cuisine")]),
            "M2": (_fiche("Durand", "Paul"), [_emploi("Plage")])}


class _Base(unittest.TestCase):

    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {
            "SILAE_DB_PATH": os.path.join(self.dossier, "t.db")})
        self.env.start()
        api.oublie_jeton()
        self.cfg = api.get_config(ENV)

    def tearDown(self):
        self.env.stop()

    def _sync(self, faux, jour=JOUR):
        with mock.patch.object(api, "_http", faux):
            return synchro.synchronise(self.cfg, jour)

    def _salaries(self):
        return {s["matricule"]: s for s in stockage.salaries()}


class ConfigTest(unittest.TestCase):

    def test_les_quatre_variables_sont_l_interrupteur(self):
        self.assertTrue(api.configure(api.get_config(ENV)))
        for cle in ENV:
            cfg = api.get_config({k: v for k, v in ENV.items() if k != cle})
            self.assertFalse(api.configure(cfg))
            self.assertIn(cle, api.etat(cfg))

    def test_l_etat_ne_dit_pas_le_secret(self):
        texte = api.etat(api.get_config(ENV))
        self.assertNotIn("TresSecret", texte)
        self.assertNotIn("cle-abo", texte)

    def test_non_configure_ne_contacte_rien(self):
        faux = FauxSilae({})
        with mock.patch.object(api, "_http", faux):
            self.assertIn("non configuré", synchro.synchronise(api.get_config({})))
        self.assertEqual(faux.jetons, 0)


class EnvFileTest(unittest.TestCase):

    def test_syntaxe_systemd_sans_ecraser(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, ".env"), "w") as f:
            f.write("# commentaire\nA=1\nB=\"deux mots\"\nexport C=3\nD=existant\n")
        env = {"D": "garde"}
        import io
        posees = charge(d, env, io.StringIO())
        self.assertEqual(posees, ["A", "B"])
        self.assertEqual(env, {"A": "1", "B": "deux mots", "D": "garde"})


class SynchronisationTest(_Base):

    def test_seule_la_liste_blanche_est_ecrite(self):
        self._sync(FauxSilae(_deux()))
        with stockage.base() as conn:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(salaries)")]
            texte = repr([tuple(r) for r in conn.execute("SELECT * FROM salaries")])
        for interdit in ("numero", "naissance", "adresse", "voie", "nir"):
            self.assertFalse([c for c in cols if interdit in c.lower()], interdit)
        self.assertNotIn(NIR, texte)
        self.assertNotIn("rue secrète", texte)
        self.assertNotIn("1985", texte)
        s = self._salaries()["M1"]
        self.assertEqual((s["nom"], s["prenom"], s["mel_perso"], s["etablissement"]),
                         ("Martin", "Léa", "lea@perso.example", "Cuisine"))
        self.assertEqual(s["date_entree"], "2024-01-01")

    def test_les_entetes_de_l_api(self):
        faux = FauxSilae(_deux())
        self._sync(faux)
        for _, entetes in faux.appels:
            self.assertEqual(entetes["Authorization"], "Bearer J")
            self.assertEqual(entetes["Ocp-Apim-Subscription-Key"], "cle-abo")
            self.assertEqual(entetes["dossiers"], "D1")
        self.assertEqual(faux.jetons, 1, "un jeton sert toute l'heure")

    def test_un_salarie_parti_disparait(self):
        self._sync(FauxSilae(_deux()))
        restants = _deux()
        del restants["M2"]
        self._sync(FauxSilae(restants))
        self.assertEqual(set(self._salaries()), {"M1"})

    def test_une_panne_ne_vide_rien(self):
        self._sync(FauxSilae(_deux()))
        resume = self._sync(FauxSilae({}, pannes={"/v1/InfosSalaries/ListeSalaries"}))
        self.assertIn("échec", resume)
        self.assertEqual(set(self._salaries()), {"M1", "M2"})
        e = stockage.dernier_etat()
        self.assertEqual(e["dernier_ok"], 0)
        self.assertTrue(e["reussi_le"], "la dernière réussite reste datée")

    def test_une_fiche_illisible_garde_le_salarie(self):
        resume = self._sync(FauxSilae(
            _deux(), pannes={"/v1/InfosSalaries/LectureInformationsSalarie"}))
        self.assertIn("incomplète", resume)
        s = self._salaries()["M1"]
        self.assertEqual(s["nom"], "MARTIN")
        self.assertEqual(s["etablissement"], "Cuisine")

    def test_le_libelle_survit_a_la_synchronisation(self):
        self._sync(FauxSilae(_deux()))
        self.assertEqual(stockage.pose_libelle("D1", "Cuisine", "Site Mer"), 1)
        self._sync(FauxSilae(_deux()))
        self.assertEqual(self._salaries()["M1"]["site"], "Site Mer")
        self.assertEqual(len(stockage.salaries("site mer")), 1)
        self.assertEqual(len(stockage.salaries("cuisine")), 1)

    def test_effectifs_par_etablissement(self):
        self._sync(FauxSilae(_deux(), etabs=(("Cuisine", "1"), ("Plage", "2"), ("Vide", "3"))))
        lignes, sans = stockage.effectifs()
        self.assertEqual({l["nom_interne"]: l["effectif"] for l in lignes},
                         {"Cuisine": 1, "Plage": 1, "Vide": 0})
        self.assertEqual(sans, 0)

    def test_le_format_des_requetes(self):
        faux = FauxSilae(_deux())
        self._sync(faux)
        corps = dict(faux.corps)
        self.assertEqual(corps["/v1/InfosSalaries/ListeSalaries"]["listeSalariesOptions"],
                         {"optionActifALaDate": "2026-12-02T00:00:00"})
        self.assertEqual(corps["/v1/SalarieEmplois/ListeSalarieEmplois"]["typeEmplois"], 1)

    def test_une_reponse_mal_formee_ne_vide_rien(self):
        self._sync(FauxSilae(_deux()))
        resume = self._sync(FauxSilae(_deux(), renomme={"listeSalariesInformations": "autre"}))
        self.assertIn("réponse inattendue", resume)
        self.assertIn("autre", resume, "les clés reçues sont dites")
        self.assertEqual(set(self._salaries()), {"M1", "M2"})

    def test_zero_salarie_ne_vide_pas_une_copie(self):
        self._sync(FauxSilae(_deux()))
        resume = self._sync(FauxSilae({}))
        self.assertIn("copie conservée", resume)
        self.assertEqual(set(self._salaries()), {"M1", "M2"})
        self.assertEqual(stockage.dernier_etat()["dernier_ok"], 0)

    def test_zero_salarie_sur_un_dossier_neuf_passe(self):
        self.assertIn("0 salarié", self._sync(FauxSilae({})))
        self.assertEqual(stockage.dernier_etat()["dernier_ok"], 1)


class MaintenanceTest(_Base):

    def test_creneau_de_nuit(self):
        self.assertTrue(api.en_maintenance(datetime(2026, 12, 2, 1, 0)))
        self.assertTrue(api.en_maintenance(datetime(2026, 12, 2, 4, 59)))
        self.assertFalse(api.en_maintenance(datetime(2026, 12, 2, 5, 0)))
        self.assertFalse(api.en_maintenance(datetime(2026, 12, 2, 0, 59)))

    def test_la_tache_planifiee_n_appelle_pas_la_nuit(self):
        with mock.patch.dict(os.environ, ENV), \
                mock.patch.object(api, "en_maintenance", lambda: True), \
                mock.patch.object(synchro, "synchronise", lambda cfg: self.fail("appelé")):
            self.assertIsNone(synchro.synchronise_si_du())


class EssaiTest(_Base):

    def _essai(self, faux, nombre=3):
        lignes = []
        with mock.patch.object(api, "_http", faux), \
                mock.patch.object(api, "en_maintenance", lambda: False):
            n = essai.essai(self.cfg, nombre, JOUR, lignes.append)
        return n, "\n".join(lignes)

    def test_tout_passe_et_rien_n_est_ecrit(self):
        faux = FauxSilae(_deux())
        n, texte = self._essai(faux)
        self.assertEqual(n, 0, texte)
        self.assertIn("2 salarié(s) actif(s)", texte)
        self.assertIn("Martin Léa", texte)
        self.assertIn("tout passe", texte)
        self.assertNotIn(NIR, texte)
        self.assertNotIn("TresSecret", texte)
        self.assertFalse(os.path.exists(stockage.chemin()), "l'essai n'ouvre pas la base")

    def test_l_echantillon_limite_les_appels(self):
        faux = FauxSilae(_deux())
        self._essai(faux, nombre=1)
        fiches = [c for c, _ in faux.appels if c.endswith("LectureInformationsSalarie")]
        self.assertEqual(len(fiches), 1)

    def test_un_champ_absent_est_signale(self):
        salaries = _deux()
        for fiche, emplois in salaries.values():
            del fiche["telPortable"]
        n, texte = self._essai(FauxSilae(salaries))
        self.assertEqual(n, 2)
        self.assertIn("champ(s) absent(s) de la réponse : telPortable", texte)

    def test_etablissement_inconnu_signale(self):
        n, texte = self._essai(FauxSilae(_deux(), etabs=(("Cuisine", "1"),)))
        self.assertEqual(n, 1)
        self.assertIn("« Plage » absent", texte)

    def test_authentification_refusee_avec_conseil(self):
        def faux(methode, url, corps, entetes):
            return 400, json.dumps({"error": "invalid_client", "error_description":
                                    "AADB2C90018: The client id 'x' is not registered"}).encode()
        n, texte = self._essai(faux)
        self.assertEqual(n, 1)
        self.assertIn("SILAE_CLIENT_ID inconnu", texte)

    def test_la_commande_sans_configuration(self):
        with mock.patch.dict(os.environ, {k: "" for k in ENV}), mock.patch("sys.stdout"):
            self.assertEqual(main(["essai"]), 1)


class EmploiTest(unittest.TestCase):

    def test_l_emploi_en_cours_et_non_le_premier(self):
        emplois = [_emploi("Ancien", "2020-01-01T00:00:00", "2023-12-31T00:00:00"),
                   _emploi("Actuel", "2024-01-01T00:00:00"),
                   _emploi("Archive", "2025-01-01T00:00:00", archive=True)]
        self.assertEqual(api.emploi_en_cours(emplois, JOUR)["nomInterneEtablissement"],
                         "Actuel")

    def test_sans_emploi_courant_le_plus_recent(self):
        emplois = [_emploi("A", "2020-01-01T00:00:00", "2021-01-01T00:00:00"),
                   _emploi("B", "2022-01-01T00:00:00", "2023-01-01T00:00:00")]
        self.assertEqual(api.emploi_en_cours(emplois, JOUR)["nomInterneEtablissement"], "B")
        self.assertIsNone(api.emploi_en_cours([], JOUR))


class RythmeTest(_Base):

    def test_une_fois_par_jour_plus_tot_apres_un_echec(self):
        appels = []

        def du(quand=None):
            with mock.patch.dict(os.environ, ENV), \
                    mock.patch.object(api, "en_maintenance", lambda: False), \
                    mock.patch.object(synchro, "synchronise", lambda cfg: appels.append(1)):
                synchro.synchronise_si_du(quand)
            return len(appels)

        self.assertEqual(du(), 1, "jamais tenté : on lance")
        self._sync(FauxSilae(_deux()))
        plus_tard = datetime.utcnow() + timedelta(hours=2)
        self.assertEqual(du(plus_tard), 1, "réussi il y a 2 h : on attend")
        self.assertEqual(du(plus_tard + timedelta(hours=23)), 2, "un jour après : on relance")
        self._sync(FauxSilae({}, pannes={"/v1/InfosSalaries/ListeSalaries"}))
        self.assertEqual(du(plus_tard), 3, "échoué il y a 2 h : on retente")


class ExportTest(_Base):

    def test_pas_de_formule_dans_le_classeur(self):
        salaries = _deux()
        salaries["M1"][1][0]["intituleEmploi"] = '=HYPERLINK("http://x")'
        self._sync(FauxSilae(salaries))
        from openpyxl import load_workbook
        ws = load_workbook(BytesIO(export.classeur(stockage.salaries()))).active
        cellules = [c for row in ws.iter_rows() for c in row]
        self.assertTrue(any(c.value == '=HYPERLINK("http://x")' for c in cellules))
        self.assertFalse([c for c in cellules if c.data_type == "f"])

    def test_la_commande_export(self):
        self._sync(FauxSilae(_deux()))
        fichier = os.path.join(self.dossier, "e.xlsx")
        with mock.patch("sys.stdout"):
            self.assertEqual(main(["export", fichier, "Plage"]), 0)
        from openpyxl import load_workbook
        ws = load_workbook(fichier).active
        self.assertEqual(ws.max_row, 2)
        self.assertEqual(ws.cell(2, 2).value, "Durand")


if __name__ == "__main__":
    unittest.main()
