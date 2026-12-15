# -*- coding: utf-8 -*-
"""
JobHub — Tests automatisés (unittest, bibliothèque standard uniquement)
========================================================================

Aucune dépendance externe : `python -m unittest discover -s tests -v`
depuis la racine du projet suffit.

Couverture :
  - analyse et catégorisation des salaires (formats français, k, périodes) ;
  - mots-clés postes (féminins, pluriels, accents, limites de mots) ;
  - détection télétravail (pas de faux positifs « vision », « division ») ;
  - distance haversine et normalisation de texte ;
  - fusion de configuration ;
  - base de données : déduplication, préservation du suivi, robustesse ;
  - injection de formules CSV, rayon invalide, badge « nouvelle » ;
  - moteur de filtrage (exclusions, statuts, catégories, rayon) ;
  - connecteur de démonstration (normalisation, identifiants uniques).
"""

import sys
import tempfile
import unittest
from pathlib import Path

# Rend le paquet `app` importable quand on lance depuis la racine.
RACINE = Path(__file__).resolve().parent.parent
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))

from app import config as module_config
from app.connecteurs import demo
from app.db import BaseDeDonnees, instant_iso
from app.filtres import (
    analyser_salaire,
    categoriser_salaire,
    correspond_aux_postes,
    detecter_teletravail,
    distance_haversine,
    filtrer_offres,
    normaliser_texte,
)
from app.main import _est_nouvelle, _rayon_depuis_config, _securiser_cellule_csv

CENTRE_TEST = {"latitude": 0.0, "longitude": 0.0}
SEUIL_MOIS = 3000.0
SEUIL_AN = 36000.0


def _offre(**surcharge):
    """Offre synthétique valide pour les tests de filtrage."""
    base = {
        "id": "OFFRE-1",
        "source": "Test",
        "titre": "Directeur commercial",
        "description": "Poste à pourvoir.",
        "entreprise": "Acme",
        "ville": "Ville test",
        "code_postal": "00000",
        "latitude": 0.0,
        "longitude": 0.0,
        "date_creation": "2026-12-01T10:00:00+01:00",
        "salaire_libelle": "42 K à 48 K € /an",
        "salaire_affiche": 1,
        "salaire_min_an": 42000,
        "type_contrat": "CDI",
        "temps_travail": "Temps plein",
        "contact": "",
        "url": "https://candidat.francetravail.fr/offres/recherche/detail/OFFRE-1",
        "categorie": "ok",
        "teletravail": 0,
        "statut": "Nouvelle",
        "notes": "",
        "premier_vue": "2026-12-01T10:00:00+01:00",
        "derniere_vue": "2026-12-01T10:00:00+01:00",
    }
    base.update(surcharge)
    return base


# ------------------------------------------------------------------ salaires
class TestAnalyseSalaire(unittest.TestCase):
    def test_annuel_en_k(self):
        a = analyser_salaire({"libelle": "42 K à 48 K € /an"})
        self.assertTrue(a["affiche"])
        self.assertEqual(a["min_an"], 42000)
        self.assertEqual(a["max_an"], 48000)

    def test_mensuel_separateur_espace(self):
        a = analyser_salaire({"libelle": "3 200 € brut/mois"})
        self.assertEqual(a["min_an"], 38400)  # 3200 * 12

    def test_horaire_virgule(self):
        a = analyser_salaire({"libelle": "15,5 €/h"})
        self.assertEqual(a["min_an"], int(15.5 * 1820))

    def test_journalier(self):
        a = analyser_salaire({"libelle": "200 € / jour"})
        self.assertEqual(a["min_an"], 52000)  # 200 * 260

    def test_separateur_milliers_point(self):
        a = analyser_salaire({"libelle": "2.500 € / mois"})
        self.assertEqual(a["min_an"], 30000)  # 2500 * 12, pas 2.5

    def test_valeur_numerique_periode_mois(self):
        a = analyser_salaire({"libelle": "3 000 €", "valeur": 3000, "periode": "M"})
        self.assertEqual(a["min_an"], 36000)

    def test_valeur_k_devine_depuis_libelle(self):
        a = analyser_salaire({"libelle": "2,5 k € /mois", "valeur": 2.5, "periode": "U"})
        self.assertEqual(a["min_an"], 2500 * 12)

    def test_aucun_salaire(self):
        a = analyser_salaire(None)
        self.assertFalse(a["affiche"])
        self.assertIsNone(a["min_an"])

    def test_libelle_non_chiffre(self):
        a = analyser_salaire({"libelle": "Selon profil"})
        self.assertTrue(a["affiche"])       # un salaire EST affiché…
        self.assertIsNone(a["min_an"])      # …mais illisible

    def test_periode_inconnue_non_convertie(self):
        a = analyser_salaire({"libelle": "42"})
        self.assertIsNone(a["min_an"])  # mieux vaut « à vérifier » qu'une erreur


class TestCategoriserSalaire(unittest.TestCase):
    def test_non_affiche_a_verifier(self):
        a = analyser_salaire(None)
        self.assertEqual(categoriser_salaire(a, SEUIL_MOIS, SEUIL_AN), "a_verifier")

    def test_illisible_a_verifier(self):
        a = analyser_salaire({"libelle": "Selon profil"})
        self.assertEqual(categoriser_salaire(a, SEUIL_MOIS, SEUIL_AN), "a_verifier")

    def test_conforme_ok(self):
        a = analyser_salaire({"libelle": "42 K à 48 K € /an"})
        self.assertEqual(categoriser_salaire(a, SEUIL_MOIS, SEUIL_AN), "ok")

    def test_nettement_en_deous_des_seuils_exclu(self):
        a = analyser_salaire({"libelle": "24 K € /an"})
        self.assertEqual(categoriser_salaire(a, SEUIL_MOIS, SEUIL_AN), "exclu")

    def test_mensuel_en_deous_des_seuils_exclu(self):
        a = analyser_salaire({"libelle": "2 400 € brut/mois"})  # 28 800/an
        self.assertEqual(categoriser_salaire(a, SEUIL_MOIS, SEUIL_AN), "exclu")

    def test_borne_haute_conforme_ok(self):
        # « 30 K à 36 K €/an » : la borne haute atteint le seuil annuel.
        a = analyser_salaire({"libelle": "30 K à 36 K € /an"})
        self.assertEqual(categoriser_salaire(a, SEUIL_MOIS, SEUIL_AN), "ok")


# ------------------------------------------------- mots-clés et télétravail
class TestMotsCles(unittest.TestCase):
    def test_feminin(self):
        self.assertTrue(correspond_aux_postes({"titre": "Directrice adjointe"}, ["Directeur"]))

    def test_pluriel(self):
        self.assertTrue(correspond_aux_postes({"titre": "Gérants de surface"}, ["Gérant"]))

    def test_accents_nez(self):
        # « intégratrice » (sans accent) doit matcher « Intégrateur ».
        self.assertTrue(correspond_aux_postes({"titre": "Intégratrice web"}, ["Intégrateur"]))
        self.assertTrue(correspond_aux_postes({"titre": "integratrice"}, ["Intégrateur"]))

    def test_limite_de_mots(self):
        # Un mot-clé court ne doit pas matcher à l'intérieur d'un autre mot.
        self.assertFalse(correspond_aux_postes({"titre": "Mia Lagrange"}, ["IA"]))
        self.assertFalse(correspond_aux_postes({"titre": "Initialisation"}, ["IA"]))

    def test_dans_la_description(self):
        self.assertTrue(correspond_aux_postes(
            {"titre": "Poste", "description": "Vous serez Directeur régional."}, ["Directeur"]))

    def test_aucun_mot_cle(self):
        self.assertFalse(correspond_aux_postes({"titre": "Directeur"}, []))


class TestTeletravail(unittest.TestCase):
    def test_mot_explicite(self):
        self.assertTrue(detecter_teletravail("Poste en télétravail 2j/semaine"))

    def test_sans_accents(self):
        self.assertTrue(detecter_teletravail("Travail a domicile possible"))

    def test_visio_ok(self):
        self.assertTrue(detecter_teletravail("Entretiens en visioconférence"))

    def test_pas_de_faux_positifs(self):
        self.assertFalse(detecter_teletravail("Magasin de télévisions"))
        self.assertFalse(detecter_teletravail("Division commerciale"))
        self.assertFalse(detecter_teletravail("Bonne vision de la mission"))


# ------------------------------------------------------ géo et utilitaires
class TestGeographie(unittest.TestCase):
    def test_distance_connue(self):
        # Ville test -> Ville test : ~7-8 km à vol d'oiseau.
        d = distance_haversine(0.0, 0.0, 0.0, 0.07)
        self.assertIsNotNone(d)
        self.assertTrue(5 < d < 10, f"distance inattendue : {d}")

    def test_distance_nulle(self):
        self.assertEqual(distance_haversine(0.0, 0.0, 0.0, 0.0), 0)

    def test_coordonnees_manquantes(self):
        self.assertIsNone(distance_haversine(0.0, 0.0, None, None))


class TestNormalisation(unittest.TestCase):
    def test_accents_et_casse(self):
        self.assertEqual(normaliser_texte("Élève ÀGG"), "eleve agg")

    def test_vide_et_none(self):
        self.assertEqual(normaliser_texte(""), "")
        self.assertEqual(normaliser_texte(None), "")


class TestConfig(unittest.TestCase):
    def test_fusion_imbriquee(self):
        base = {"centre": {"latitude": 0.0, "longitude": 1.0}, "teletravail": True}
        fusion = module_config.fusionner(base, {"centre": {"longitude": 0.0}, "x": 1})
        self.assertEqual(fusion["centre"], {"latitude": 0.0, "longitude": 0.0})
        self.assertTrue(fusion["teletravail"])
        # La base n'est jamais mutée.
        self.assertEqual(base["centre"]["longitude"], 1.0)


# ------------------------------------------------------------- base SQLite
class TestBaseDeDonnees(unittest.TestCase):
    def setUp(self):
        self.repertoire = tempfile.TemporaryDirectory()
        chemin = Path(self.repertoire.name) / "test.db"
        self.bd = BaseDeDonnees(chemin)

    def tearDown(self):
        # Fermer la connexion SQLite avant de supprimer le fichier : sous
        # Windows, un fichier ouvert ne peut pas être supprimé.
        self.bd._connexion.close()
        self.repertoire.cleanup()

    def test_deduplication_par_id(self):
        self.assertTrue(self.bd.enregistrer_offre(_offre()))
        self.assertFalse(self.bd.enregistrer_offre(_offre()))  # même id
        self.assertEqual(self.bd.compter_offres(), 1)

    def test_suivi_preserve_a_la_resync(self):
        self.bd.enregistrer_offre(_offre())
        self.bd.maj_suivi("OFFRE-1", statut="Postulée", notes="Relance OK")
        self.bd.enregistrer_offre(_offre(titre="Titre actualisé"))
        offre = self.bd.obtenir_offre("OFFRE-1")
        self.assertEqual(offre["statut"], "Postulée")
        self.assertEqual(offre["notes"], "Relance OK")
        self.assertEqual(offre["titre"], "Titre actualisé")  # le reste est rafraîchi

    def test_maj_suivi_id_inconnu(self):
        self.assertFalse(self.bd.maj_suivi("INCONNU", statut="Postulée"))

    def test_compter_par_statut_robuste(self):
        compte = self.bd.compter_par_statut()
        for statut in ("Nouvelle", "Sauvegardée", "Postulée", "Entretien", "Refusée"):
            self.assertIn(statut, compte)
        # Un statut inconnu (édition manuelle) ne doit pas faire planter.
        with self.bd._verrou:
            self.bd._connexion.execute(
                "INSERT INTO offres (id, source, statut) VALUES ('X', 'T', 'Inconnu')"
            )
        self.assertNotIn("Inconnu", self.bd.compter_par_statut())

    def test_consultation_et_nouveautes(self):
        self.bd.enregistrer_offre(_offre())
        self.assertEqual(self.bd.offres_nouvelles_depuis(""), 1)
        instant = self.bd.marquer_consultation()
        self.assertEqual(self.bd.offres_nouvelles_depuis(instant), 0)


# ------------------------------------------- sécurité API et utilitaires
class TestSecuriteEtRobustesse(unittest.TestCase):
    def test_injection_formules_csv(self):
        self.assertEqual(_securiser_cellule_csv("=1+1"), "'=1+1")
        self.assertEqual(_securiser_cellule_csv("@cmd|' /C calc'!A0"), "'@cmd|' /C calc'!A0")
        self.assertEqual(_securiser_cellule_csv(None), "")
        self.assertEqual(_securiser_cellule_csv("texte normal"), "texte normal")

    def test_rayon_invalide_tombe_sur_defaut(self):
        self.assertEqual(_rayon_depuis_config({}), 20.0)
        self.assertEqual(_rayon_depuis_config({"centre": {"rayon_km": None}}), 20.0)
        self.assertEqual(_rayon_depuis_config({"centre": {"rayon_km": "abc"}}), 20.0)
        self.assertEqual(_rayon_depuis_config({"centre": {"rayon_km": 0}}), 20.0)
        self.assertEqual(_rayon_depuis_config({"centre": {"rayon_km": 30}}), 30.0)

    def test_est_nouvelle(self):
        self.assertFalse(_est_nouvelle(None, "", None))
        self.assertTrue(_est_nouvelle("2026-12-10T12:00:00+01:00",
                                      "2026-12-01T12:00:00+01:00", None))
        self.assertFalse(_est_nouvelle("2026-11-01T12:00:00+01:00",
                                       "2026-12-01T12:00:00+01:00", None))
        # Instants parsés : décalages UTC différents comparés correctement.
        consultation = instant_iso("2026-12-05T12:00:00+01:00")
        self.assertTrue(_est_nouvelle("2026-12-10T12:00:00+02:00",
                                      "2026-12-05T12:00:00+01:00", consultation))
        self.assertFalse(_est_nouvelle("2026-12-01T12:00:00+01:00",
                                       "2026-12-05T12:00:00+01:00", consultation))


# ---------------------------------------------------------------- filtrage
class TestFiltrage(unittest.TestCase):
    CRITERES_BASE = {
        "mots_cles": ["Directeur"], "q": "", "rayon_km": 20.0,
        "teletravail": True, "categorie": None, "statut": None,
        "masquer_refusees": False,
    }

    def _filtrer(self, offres, **surcharge):
        criteres = dict(self.CRITERES_BASE, **surcharge)
        return filtrer_offres(offres, criteres, CENTRE_TEST)

    def test_exclu_de_salaire_jamais_affiche(self):
        offres = [_offre(id="A", categorie="exclu"), _offre(id="B", categorie="ok")]
        ids = [o["id"] for o in self._filtrer(offres)]
        self.assertEqual(ids, ["B"])

    def test_filtre_statut(self):
        offres = [_offre(id="A"), _offre(id="B", statut="Postulée")]
        ids = [o["id"] for o in self._filtrer(offres, statut="Postulée")]
        self.assertEqual(ids, ["B"])

    def test_masquer_refusees(self):
        offres = [_offre(id="A"), _offre(id="B", statut="Refusée")]
        ids = [o["id"] for o in self._filtrer(offres, masquer_refusees=True)]
        self.assertEqual(ids, ["A"])

    def test_filtre_categorie(self):
        offres = [_offre(id="A", categorie="ok"),
                  _offre(id="B", categorie="a_verifier", salaire_affiche=0,
                         salaire_libelle="")]
        ids = [o["id"] for o in self._filtrer(offres, categorie="a_verifier")]
        self.assertEqual(ids, ["B"])

    def test_hors_rayon_exclu_sans_teletravail(self):
        loin = _offre(id="LOIN", latitude=43.0, longitude=4.0)  # ~120 km
        offres = [_offre(id="PROCHE"), loin]
        ids = [o["id"] for o in self._filtrer(offres, teletravail=False)]
        self.assertEqual(ids, ["PROCHE"])

    def test_teletravail_accepte_meme_hors_rayon(self):
        loin = _offre(id="LOIN", latitude=43.0, longitude=4.0, teletravail=1)
        ids = [o["id"] for o in self._filtrer([loin], teletravail=True)]
        self.assertEqual(ids, ["LOIN"])

    def test_mots_cles_logique_ou(self):
        offres = [_offre(id="A", titre="Directrice"), _offre(id="B", titre="Président")]
        ids = [o["id"] for o in self._filtrer(offres, mots_cles=["Directeur", "Président"])]
        self.assertEqual(ids, ["A", "B"])

    def test_recherche_libre(self):
        offres = [_offre(id="A", entreprise="Ventoux"), _offre(id="B", entreprise="Solaris")]
        ids = [o["id"] for o in self._filtrer(offres, q="ventoux")]
        self.assertEqual(ids, ["A"])

    def test_tri_plus_recent_dabord(self):
        anciennes = _offre(id="ANCIENNE", date_creation="2026-01-01T08:00:00+01:00")
        recentes = _offre(id="RECENTE", date_creation="2026-12-01T08:00:00+01:00")
        resultat = self._filtrer([anciennes, recentes])
        self.assertEqual([o["id"] for o in resultat], ["RECENTE", "ANCIENNE"])


# ------------------------------------------------------- connecteur démo
class TestConnecteurDemo(unittest.TestCase):
    def test_offres_normalisees_et_uniques(self):
        config = module_config.fusionner(
            module_config.CONFIG_DEFAUT, {"mots_cles": list(module_config.CONFIG_DEFAUT["mots_cles"])}
        )
        offres = demo.fetch_offres(config)
        self.assertTrue(offres)
        ids = [o["id"] for o in offres]
        self.assertEqual(len(ids), len(set(ids)), "identifiants dupliqués")
        for offre in offres:
            self.assertIn(offre["categorie"], ("ok", "a_verifier", "exclu"))
            self.assertTrue(offre["id"])
            self.assertTrue(offre["titre"])

    def test_offres_demo_geolocalisees_dans_le_rayon_par_defaut(self):
        config = module_config.fusionner(
            module_config.CONFIG_DEFAUT, {"mots_cles": list(module_config.CONFIG_DEFAUT["mots_cles"])}
        )
        centre = config["centre"]
        offres = demo.fetch_offres(config)
        distances = [
            distance_haversine(
                centre["latitude"], centre["longitude"], offre["latitude"], offre["longitude"]
            )
            for offre in offres
            if offre["latitude"] is not None and offre["longitude"] is not None
        ]
        self.assertTrue(distances)
        self.assertTrue(all(distance <= centre["rayon_km"] for distance in distances))

    def test_sans_mot_cle_aucune_offre(self):
        config = module_config.fusionner(
            module_config.CONFIG_DEFAUT, {"mots_cles": []}
        )
        self.assertEqual(demo.fetch_offres(config), [])


if __name__ == "__main__":
    unittest.main()