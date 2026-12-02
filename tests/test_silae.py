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
            rep = {"salarie": dict(
                {"civilite": 2, "dateNaissance": "1985-05-01T00:00:00",
                 "communeNaissance": "Lyon", "numVoie": "12", "btqc": "B",
                 "nomVoie": "rue des Lilas", "codePostal": "06000", "nomVille": "Nice",
                 "nomPays": "France",
                 "emplois": [dict(e, dateDebutContrat="2023-06-15T00:00:00")
                             for e in self.salaries[req["matricule"]][1]]},
                **self.salaries[req["matricule"]][0],
                numeroSecuriteSociale=NIR, paysNationalite="Pays secret",
                titreSejourNumOrdre="TS-SECRET", personneAContacterUrgenceNom="Urgence")}
        elif chemin.endswith("SalarieSyntheseCarriere"):
            rep = {"syntheseCarriere": [
                {"identifiantEmploi": 1, "dateDebut": "2024-01-01T00:00:00",
                 "typeContrat": "CDI", "salaireDeBase": 98765.43, "salaireDeBaseETP": 98765.43,
                 "tauxHeuresNormales": 54.32, "libelleCoeff1": "Niveau", "coeff1": "III",
                 "libelleCoeff2": "Échelon", "coeff2": "2", "coeff3": "", "coeff4": None}]}
        elif chemin.endswith("LectureAxesAnalytiquesSalaries"):
            rep = {"axesAnalytiqueSalarie": [
                {"matriculeSalarie": m, "affectationAnalytique": [
                    {"titreCategorie": "DIVISION", "libelleSousCategorie": "Sud"},
                    {"titreCategorie": "Service", "sousCategorieParDefaut": "Salle"}]}
                for m in self.salaries]}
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
        for interdit in ("numero", "secu", "nir", "nationalit", "sejour", "salaire",
                         "taux", "urgence"):
            self.assertFalse([c for c in cols if interdit in c.lower()], interdit)
        for secret in (NIR, "Pays secret", "TS-SECRET", "98765", "54.32", "Urgence"):
            self.assertNotIn(secret, texte)
        s = self._salaries()["M1"]
        self.assertEqual((s["nom"], s["prenom"], s["mel_perso"], s["etablissement"]),
                         ("Martin", "Léa", "lea@perso.example", "Cuisine"))
        self.assertEqual(s["date_entree"], "2023-06-15", "début du contrat, pas de l'avenant")
        self.assertEqual(
            {k: s[k] for k in ("civilite", "date_naissance", "ville_naissance", "adresse",
                               "code_postal", "ville", "pays", "type_contrat",
                               "niveau_echelon", "division", "service", "emploi")},
            {"civilite": "Mme", "date_naissance": "1985-05-01", "ville_naissance": "Lyon",
             "adresse": "12 B rue des Lilas", "code_postal": "06000", "ville": "Nice",
             "pays": "France", "type_contrat": "CDI", "niveau_echelon": "Niveau III, Échelon 2",
             "division": "Sud", "service": "Salle", "emploi": "Serveur"})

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
        self.assertEqual(s["etablissement"], "", "l'emploi est dans la fiche illisible")
        self.assertEqual(s["type_contrat"], "CDI")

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

    def test_seules_des_lectures_sont_appelees(self):
        faux = FauxSilae(_deux())
        self._sync(faux)
        self.assertEqual({c for c, _ in faux.appels}, set(api.LECTURES))
        self.assertNotIn("/v1/SalarieEmplois/ListeSalarieEmplois", api.LECTURES,
                         "elle initialise l'identifiant emploi dans Silae : une écriture")

    def test_un_appel_d_ecriture_est_refuse_sans_contacter_silae(self):
        faux = FauxSilae(_deux())
        for chemin in ("/v1/SalarieEmplois/CreationSalarieEmplois",
                       "/v1/SalarieEmplois/ListeSalarieEmplois",
                       "/v1/InfosSalaries/ListeSalaries/../ModificationTeletravailFicheSalarie"):
            with mock.patch.object(api, "_http", faux), \
                    self.assertRaises(api.EcritureInterdite):
                api.appel(self.cfg, chemin, {}, "D1")
        self.assertEqual((faux.appels, faux.jetons), ([], 0), "ni appel ni jeton")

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

    def test_les_noms_d_axes_se_reglent(self):
        self.cfg = api.get_config(dict(ENV, SILAE_AXE_DIVISION="Service",
                                       SILAE_AXE_SERVICE="Inconnu"))
        self._sync(FauxSilae(_deux()))
        s = self._salaries()["M1"]
        self.assertEqual((s["division"], s["service"]), ("Salle", ""))
        self.assertEqual(json.loads(s["axes"]), {"DIVISION": "Sud", "Service": "Salle"})

    def test_sans_axes_ni_carriere_le_salarie_reste(self):
        resume = self._sync(FauxSilae(_deux(), pannes={
            "/v1/AxesAnalytiques/LectureAxesAnalytiquesSalaries",
            "/v1/InfosSalaries/SalarieSyntheseCarriere"}))
        self.assertIn("2 salarié(s)", resume)
        self.assertIn("axes analytiques", resume)
        s = self._salaries()["M1"]
        self.assertEqual((s["division"], s["type_contrat"], s["nom"]), ("", "", "Martin"))

    def test_une_ancienne_base_est_completee(self):
        import sqlite3
        conn = sqlite3.connect(stockage.chemin())
        conn.execute("CREATE TABLE salaries (dossier TEXT NOT NULL, matricule TEXT NOT NULL,"
                     " nom TEXT NOT NULL DEFAULT '', prenom TEXT NOT NULL DEFAULT '',"
                     " mel TEXT NOT NULL DEFAULT '', mel_perso TEXT NOT NULL DEFAULT '',"
                     " telephone TEXT NOT NULL DEFAULT '', emploi TEXT NOT NULL DEFAULT '',"
                     " etablissement TEXT NOT NULL DEFAULT '', date_entree TEXT NOT NULL"
                     " DEFAULT '', vu_le TEXT NOT NULL, PRIMARY KEY (dossier, matricule))")
        conn.commit()
        conn.close()
        self._sync(FauxSilae(_deux()))
        self.assertEqual(self._salaries()["M2"]["ville"], "Nice")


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

    def test_l_essai_montre_axes_et_contrat(self):
        n, texte = self._essai(FauxSilae(_deux()))
        self.assertIn("axes analytiques : DIVISION, Service", texte)
        self.assertIn("CDI — division Sud, service Salle", texte)
        for secret in ("98765", "Pays secret", "TS-SECRET", "1985", "Lilas"):
            self.assertNotIn(secret, texte, "l'essai ne montre pas les valeurs sensibles")

    def test_l_essai_signale_un_axe_introuvable(self):
        self.cfg = api.get_config(dict(ENV, SILAE_AXE_SERVICE="Equipe"))
        n, texte = self._essai(FauxSilae(_deux()))
        self.assertEqual(n, 1)
        self.assertIn("réglez SILAE_AXE_SERVICE", texte)


class ServeurTest(_Base):
    JETON = "j" * 32

    def setUp(self):
        super().setUp()
        self._sync(FauxSilae(_deux()))
        import threading
        from silae import serveur
        self.serveur = serveur.cree({"hote": "127.0.0.1", "port": 0, "jeton": self.JETON})
        self.url = "http://127.0.0.1:%d" % self.serveur.server_address[1]
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()
        self.journal = mock.patch("sys.stderr")
        self.journal.start()

    def tearDown(self):
        self.journal.stop()
        self.serveur.shutdown()
        self.serveur.server_close()
        super().tearDown()

    def _get(self, chemin, jeton=JETON, methode="GET"):
        import urllib.error
        import urllib.request
        req = urllib.request.Request(self.url + chemin, method=methode,
                                     headers={"Authorization": "Bearer " + jeton} if jeton else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as rep:
                return rep.status, json.loads(rep.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def test_jeton_obligatoire(self):
        self.assertEqual(self._get("/salaries", jeton=None)[0], 401)
        self.assertEqual(self._get("/salaries", jeton="faux")[0], 401)
        statut, corps = self._get("/sante", jeton=None)
        self.assertEqual((statut, corps["salaries"], corps["dernier_ok"]), (200, 2, True))
        self.assertNotIn("nom", json.dumps(corps).replace("salaries", ""))

    def test_un_salarie_complet(self):
        statut, s = self._get("/salaries/M1")
        self.assertEqual(statut, 200)
        self.assertEqual(
            {k: s[k] for k in ("matricule", "civilite", "nom", "prenom", "site", "division",
                               "service", "fonction", "type_contrat", "niveau_echelon",
                               "date_entree", "date_naissance", "ville_naissance", "adresse",
                               "code_postal", "ville", "telephone", "mel")},
            {"matricule": "M1", "civilite": "Mme", "nom": "Martin", "prenom": "Léa",
             "site": "Cuisine", "division": "Sud", "service": "Salle", "fonction": "Serveur",
             "type_contrat": "CDI", "niveau_echelon": "Niveau III, Échelon 2",
             "date_entree": "2023-06-15", "date_naissance": "1985-05-01",
             "ville_naissance": "Lyon", "adresse": "12 B rue des Lilas",
             "code_postal": "06000", "ville": "Nice", "telephone": "0600000000",
             "mel": "léa@pro.example"})
        self.assertEqual(s["axes"], {"DIVISION": "Sud", "Service": "Salle"})
        self.assertNotIn(NIR, json.dumps(s))
        self.assertEqual(self._get("/salaries/INCONNU")[0], 404)

    def test_liste_filtres_et_lecture_seule(self):
        self.assertEqual(len(self._get("/salaries")[1]), 2)
        self.assertEqual([s["matricule"] for s in self._get("/salaries?etablissement=plage")[1]],
                         ["M2"])
        self.assertEqual([s["matricule"] for s in self._get("/salaries?q=durand")[1]], ["M2"])
        self.assertEqual(self._get("/etablissements")[1]["etablissements"][0]["effectif"], 1)
        self.assertEqual(self._get("/salaries", methode="DELETE")[0], 405)

    def test_pas_de_demarrage_sans_jeton_sur(self):
        from silae import serveur
        with self.assertRaises(ValueError):
            serveur.cree({"hote": "127.0.0.1", "port": 0, "jeton": "court"})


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
        self.assertEqual(ws.cell(2, 3).value, "Durand")
        self.assertEqual(ws.cell(2, 10).value, "Niveau III, Échelon 2")


if __name__ == "__main__":
    unittest.main()
