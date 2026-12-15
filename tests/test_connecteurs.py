# -*- coding: utf-8 -*-
"""
JobHub — Tests connecteurs, OAuth et synchroniseur (requêtes HTTP simulées)
============================================================================

Aucun appel réseau réel : `requests` est simulé avec unittest.mock.
Couvre :
  - le connecteur France Travail : retry sur 401, quota 429/403, erreurs HTTP,
    panne réseau, normalisation d'offre, déduplication, config invalide tolérée ;
  - le gestionnaire de jetons OAuth : client_credentials, cache, refresh_token,
    réponse invalide, 401, panne réseau ;
  - le synchroniseur : succès en mode démo, erreur capturée sans planter,
    réservation atomique d'une synchro manuelle à la fois.
"""

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))

import requests

from app import auth as module_auth
from app.auth import ErreurAuthentification, GestionnaireJetons
from app.connecteurs import francetravail
from app.connecteurs.francetravail import ErreurAPI, _normaliser, _rechercher, fetch_offres
from app.config import CONFIG_DEFAUT
from app.db import BaseDeDonnees
from app.synchroniseur import Synchroniseur


def _config(**surcharge):
    config = json.loads(json.dumps(CONFIG_DEFAUT))
    for cle, valeur in surcharge.items():
        config[cle] = valeur
    return config


class FausseReponse:
    """Réponse HTTP simulée (status_code, json(), text)."""

    def __init__(self, status_code=200, json_data=None, text=""):
        self.status_code = status_code
        self._json = json_data if json_data is not None else {}
        self.text = text

    def json(self):
        return self._json


class FauxJetons:
    """Gestionnaire de jetons factice pour tester le connecteur."""

    def __init__(self):
        self.invalide = 0

    def obtenir_jeton(self):
        return "JETON-TEST"

    def invalider(self):
        self.invalide += 1


# ------------------------------------------------- connecteur France Travail
class TestRechercher(unittest.TestCase):
    def test_401_puis_succes_une_seule_rejeu(self):
        jetons = FauxJetons()
        reponses = [
            FausseReponse(401),
            FausseReponse(200, {"resultats": [{"id": "1", "intitule": "Directeur"}]}),
        ]
        with mock.patch.object(requests, "get", side_effect=reponses) as mock_get:
            resultat = _rechercher({"motsCles": "Directeur"}, jetons)
        self.assertEqual(len(resultat), 1)
        self.assertEqual(mock_get.call_count, 2)     # une seule nouvelle tentative
        self.assertEqual(jetons.invalide, 1)         # jeton invalidé avant le rejeu

    def test_401_deux_fois_erreur_explicite(self):
        jetons = FauxJetons()
        with mock.patch.object(requests, "get", return_value=FausseReponse(401)):
            with self.assertRaises(ErreurAuthentification):
                _rechercher({"motsCles": "Directeur"}, jetons)

    def test_quota_429(self):
        with mock.patch.object(requests, "get", return_value=FausseReponse(429)):
            with self.assertRaises(ErreurAPI) as erreur:
                _rechercher({}, FauxJetons())
        self.assertIn("Quota", str(erreur.exception))

    def test_erreur_http_500(self):
        with mock.patch.object(requests, "get",
                               return_value=FausseReponse(500, text="panne")):
            with self.assertRaises(ErreurAPI) as erreur:
                _rechercher({}, FauxJetons())
        self.assertIn("500", str(erreur.exception))

    def test_panne_reseau(self):
        with mock.patch.object(requests, "get",
                               side_effect=requests.RequestException("coupure")):
            with self.assertRaises(ErreurAPI) as erreur:
                _rechercher({}, FauxJetons())
        self.assertIn("injoignable", str(erreur.exception))


class TestNormalisation(unittest.TestCase):
    def test_champs_mappees(self):
        brut = {
            "id": "12345",
            "intitule": "Directeur adjoint",
            "description": "Poste en télétravail 2 jours/semaine.",
            "entreprise": {"nom": "Acme"},
            "lieuTravail": {"libelle": "Ville test", "codePostal": "00000",
                            "latitude": "10.0", "longitude": "20.0"},
            "dateCreation": "2026-12-01",
            "salaire": {"libelle": "42 K à 48 K € /an"},
            "typeContratLibelle": "CDI",
        }
        offre = _normaliser(brut, _config())
        self.assertEqual(offre["id"], "12345")
        self.assertEqual(offre["titre"], "Directeur adjoint")
        self.assertEqual(offre["entreprise"], "Acme")
        self.assertAlmostEqual(offre["latitude"], 10.0)
        self.assertEqual(offre["teletravail"], 1)
        self.assertEqual(offre["salaire_min_an"], 42000)
        self.assertIn("12345", offre["url"])

    def test_coordonnees_corrompues(self):
        brut = {"id": "1", "lieuTravail": {"latitude": "n/a", "longitude": None}}
        offre = _normaliser(brut, _config())
        self.assertIsNone(offre["latitude"])
        self.assertIsNone(offre["longitude"])


class TestFetchOffres(unittest.TestCase):
    def test_deduplication_entre_recherches(self):
        offre_a = {"id": "A", "intitule": "Directeur", "salaire": {"libelle": "42 K € /an"}}
        # B mentionne le télétravail (sinon la recherche nationale le filtrerait).
        offre_b = {"id": "B", "intitule": "Directeur — télétravail possible",
                   "salaire": {"libelle": ""}}
        config = _config(mots_cles=["Directeur"], teletravail=True)
        config["synchronisation"]["delai_entre_appels_secondes"] = 0  # test rapide
        with mock.patch.object(francetravail, "_rechercher",
                               side_effect=[[offre_a], [offre_b, offre_a]]):
            offres = fetch_offres(config, FauxJetons())
        ids = [o["id"] for o in offres]
        self.assertEqual(ids, ["A", "B"])  # A vu deux fois -> une seule entrée

    def test_config_seuils_invalides_toleree(self):
        # Régression : des seuils saisis à la main (« abc ») ne doivent pas
        # faire échouer la synchronisation.
        config = _config(mots_cles=["Directeur"], teletravail=False)
        config["salaire"] = {"min_mensuel_brut": "abc", "min_annuel_brut": None}
        config["synchronisation"]["delai_entre_appels_secondes"] = "rapide"  # invalide
        offre = {"id": "A", "intitule": "Directeur",
                 "salaire": {"libelle": "42 K € /an"}}
        with mock.patch.object(francetravail, "_rechercher", return_value=[offre]):
            offres = fetch_offres(config, FauxJetons())
        self.assertEqual(len(offres), 1)
        self.assertIn(offres[0]["categorie"], ("ok", "a_verifier", "exclu"))

    def test_sans_mot_cle_pas_d_appel(self):
        with mock.patch.object(francetravail, "_rechercher") as simulateur:
            self.assertEqual(fetch_offres(_config(mots_cles=[]), FauxJetons()), [])
        simulateur.assert_not_called()


# ------------------------------------------------------- jetons OAuth2
class TestGestionnaireJetons(unittest.TestCase):
    def test_client_credentials_puis_cache(self):
        reponse = FausseReponse(200, {"access_token": "T", "expires_in": 840,
                                      "refresh_token": "R"})
        with mock.patch.object(module_auth.requests, "post",
                               return_value=reponse) as post:
            jetons = GestionnaireJetons("id", "secret")
            self.assertEqual(jetons.obtenir_jeton(), "T")
            self.assertEqual(jetons.obtenir_jeton(), "T")   # mis en cache
        self.assertEqual(post.call_count, 1)
        # Premier appel : grant_type client_credentials.
        donnees = post.call_args.kwargs["data"]
        self.assertEqual(donnees["grant_type"], "client_credentials")

    def test_refresh_token_utilise_apres_expiration(self):
        reponses = [
            FausseReponse(200, {"access_token": "T1", "expires_in": 840,
                                "refresh_token": "R1"}),
            FausseReponse(200, {"access_token": "T2", "expires_in": 840}),
        ]
        with mock.patch.object(module_auth.requests, "post",
                               side_effect=reponses) as post:
            jetons = GestionnaireJetons("id", "secret")
            jetons.obtenir_jeton()
            jetons._expiration = 0.0  # force l'expiration (attribut privé : test)
            self.assertEqual(jetons.obtenir_jeton(), "T2")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args.kwargs["data"]["grant_type"], "refresh_token")

    def test_reponse_200_sans_access_token(self):
        with mock.patch.object(module_auth.requests, "post",
                               return_value=FausseReponse(200, {"error": "x"})):
            jetons = GestionnaireJetons("id", "secret")
            with self.assertRaises(ErreurAuthentification):
                jetons.obtenir_jeton()

    def test_http_400_message_explicite(self):
        reponse = FausseReponse(400, {"error_description": "identifiants invalides"})
        with mock.patch.object(module_auth.requests, "post", return_value=reponse):
            jetons = GestionnaireJetons("id", "secret")
            with self.assertRaises(ErreurAuthentification) as erreur:
                jetons.obtenir_jeton()
        self.assertIn("identifiants invalides", str(erreur.exception))
        self.assertIn("400", str(erreur.exception))

    def test_invalider_force_un_nouvel_appel(self):
        reponse = FausseReponse(200, {"access_token": "T", "expires_in": 840})
        with mock.patch.object(module_auth.requests, "post",
                               return_value=reponse) as post:
            jetons = GestionnaireJetons("id", "secret")
            jetons.obtenir_jeton()
            jetons.invalider()
            jetons.obtenir_jeton()
        self.assertEqual(post.call_count, 2)

    def test_est_pour(self):
        jetons = GestionnaireJetons("id", "secret")
        self.assertTrue(jetons.est_pour("id", "secret"))
        self.assertFalse(jetons.est_pour("id", "autre"))


# ------------------------------------------------------------ synchroniseur
class TestSynchroniseur(unittest.TestCase):
    def setUp(self):
        self.repertoire = tempfile.TemporaryDirectory()
        self.bd = BaseDeDonnees(Path(self.repertoire.name) / "test.db")

    def tearDown(self):
        self.bd._connexion.close()
        self.repertoire.cleanup()

    def test_synchro_demo_succes(self):
        sync = Synchroniseur(self.bd, lambda: _config())
        resume = sync.synchroniser_maintenant()
        self.assertTrue(resume["succes"])
        self.assertTrue(resume["mode_demo"])
        self.assertGreater(resume["offres_recues"], 0)
        self.assertGreater(self.bd.compter_offres(), 0)
        self.assertTrue(self.bd.get_etat("derniere_synchro"))
        # État lisible par le dashboard, sans erreur.
        etat = sync.etat()
        self.assertEqual(etat["derniere_erreur"], "")
        self.assertIn("compte_par_statut", etat)

    def test_erreur_capturee_sans_tuer_le_synchroniseur(self):
        def config_cassee():
            raise RuntimeError("config illisible à dessein")

        sync = Synchroniseur(self.bd, config_cassee)
        resume = sync.synchroniser_maintenant()
        self.assertFalse(resume["succes"])
        self.assertIn("config illisible", resume["erreur"])
        self.assertIn("config illisible", self.bd.get_etat("derniere_erreur"))
        self.assertTrue(self.bd.get_etat("derniere_synchro_echouee"))
        # Le synchroniseur survit : il peut réessayer ensuite.
        self.assertFalse(sync.en_cours)

    def test_reservation_atomique_une_synchro_a_la_fois(self):
        sync = Synchroniseur(self.bd, lambda: _config())
        relacher = threading.Event()
        sync.synchroniser_maintenant = lambda: relacher.wait(5)
        try:
            self.assertTrue(sync.lancer_arriere_plan())   # première réservée
            time.sleep(0.2)
            self.assertFalse(sync.lancer_arriere_plan())  # double-clic refusé
            relacher.set()
            time.sleep(0.3)
            self.assertTrue(sync.lancer_arriere_plan())   # relancement possible
            relacher.set()
            time.sleep(0.2)
        finally:
            relacher.set()


if __name__ == "__main__":
    unittest.main()