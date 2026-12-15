# -*- coding: utf-8 -*-
"""
JobHub — Tests des routes API (sans serveur HTTP, bibliothèque standard)
=========================================================================

Les fonctions de routes sont appelées directement, avec :
  - une base SQLite temporaire (jamais jobhub.db réel) ;
  - des fichiers de configuration temporaires (jamais config.json/.env réel).

Aucune dépendance externe (pas httpx) : `python -m unittest discover -s tests`.
"""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))

from fastapi import HTTPException

import app.main as main
from app import config as module_config
from app.db import BaseDeDonnees


def _config_fichier() -> dict:
    """Copie indépendante de la configuration par défaut."""
    return json.loads(json.dumps(module_config.CONFIG_DEFAUT))


class CasAvecFichiersTemporaires(unittest.TestCase):
    """Isole config.json, .env et les variables FT_* du véritable projet."""

    def setUp(self):
        self.repertoire = tempfile.TemporaryDirectory()
        chemin = Path(self.repertoire.name)
        self.chemin_config = chemin / "config.json"
        self.chemin_env = chemin / ".env"
        self.chemin_config.write_text(
            json.dumps(_config_fichier()), encoding="utf-8"
        )
        # Environnement sans identifiants : déterminisme garanti.
        environnement_propre = {
            cle: valeur for cle, valeur in os.environ.items()
            if not cle.startswith("FT_")
        }
        self.patches = [
            mock.patch.object(module_config, "CHEMIN_CONFIG", self.chemin_config),
            mock.patch.object(module_config, "CHEMIN_ENV", self.chemin_env),
            mock.patch.dict(os.environ, environnement_propre, clear=True),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.repertoire.cleanup()

    def _config_disque(self) -> dict:
        return json.loads(self.chemin_config.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- PUT config
class TestMajConfig(CasAvecFichiersTemporaires):
    def test_rayon_non_numerique_refuse(self):
        with self.assertRaises(HTTPException) as erreur:
            main.maj_config({"centre": {"rayon_km": "abc"}})
        self.assertEqual(erreur.exception.status_code, 400)

    def test_seuils_salaire_non_numeriques_refuses(self):
        # Régression couverte : des seuils texte feraient échouer chaque synchro.
        with self.assertRaises(HTTPException) as erreur:
            main.maj_config({"salaire": {"min_mensuel_brut": "abc"}})
        self.assertEqual(erreur.exception.status_code, 400)
        with self.assertRaises(HTTPException):
            main.maj_config({"salaire": {"min_annuel_brut": None}})

    def test_max_resultats_invalide_refuse(self):
        with self.assertRaises(HTTPException):
            main.maj_config({"synchronisation": {"max_resultats": 0}})
        with self.assertRaises(HTTPException):
            main.maj_config({"synchronisation": {"max_resultats": "beaucoup"}})

    def test_mise_a_jour_valide_persistee(self):
        main.maj_config({
            "mots_cles": ["  Directeur ", "", "Gérant"],
            "teletravail": False,
            "centre": {"rayon_km": 30},
            "salaire": {"min_annuel_brut": 40000},
        })
        config = self._config_disque()
        self.assertEqual(config["mots_cles"], ["Directeur", "Gérant"])  # nettoyés
        self.assertFalse(config["teletravail"])
        self.assertEqual(config["centre"]["rayon_km"], 30.0)
        self.assertEqual(config["salaire"]["min_annuel_brut"], 40000.0)
        # Les autres critères sont conservés (fusion, pas de remplacement total).
        self.assertEqual(config["centre"]["latitude"], 48.8566)

    def test_secrets_disques_jamais_effaces_ni_dupliques(self):
        disque = self._config_disque()
        disque["api"] = {"client_id": "abc", "client_secret": "def"}
        self.chemin_config.write_text(json.dumps(disque), encoding="utf-8")
        main.maj_config({"teletravail": False})
        config = self._config_disque()
        # Les identifiants déjà sur DISQUE sont préservés tels quels.
        self.assertEqual(config["api"], {"client_id": "abc", "client_secret": "def"})

    def test_api_config_publique_masque_les_secrets(self):
        disque = self._config_disque()
        disque["api"] = {"client_id": "abc", "client_secret": "def"}
        self.chemin_config.write_text(json.dumps(disque), encoding="utf-8")
        publique = main.lire_config()
        self.assertEqual(publique["api"], {"configures": True})
        self.assertNotIn("client_secret", json.dumps(publique))
        self.assertNotIn("abc", json.dumps(publique))


# ------------------------------------------------------------------ offres
class TestRoutesOffres(unittest.TestCase):
    def setUp(self):
        self.repertoire = tempfile.TemporaryDirectory()
        self.bd = BaseDeDonnees(Path(self.repertoire.name) / "test.db")
        self.patch_bd = mock.patch.object(main, "base_donnees", self.bd)
        self.patch_bd.start()
        self._config_patch = mock.patch.object(
            module_config, "CHEMIN_CONFIG",
            Path(self.repertoire.name) / "config.json",
        )
        self._config_patch.start()
        (Path(self.repertoire.name) / "config.json").write_text(
            json.dumps(_config_fichier()), encoding="utf-8"
        )
        self._env_patch = mock.patch.object(module_config, "CHEMIN_ENV",
                                            Path(self.repertoire.name) / "absent.env")
        self._env_patch.start()

    def tearDown(self):
        self.patch_bd.stop()
        self._config_patch.stop()
        self._env_patch.stop()
        self.bd._connexion.close()
        self.repertoire.cleanup()

    def _offre(self, **surcharge):
        base = {
            "id": "OFFRE-1", "source": "Test", "titre": "Directrice commercial",
            "description": "", "entreprise": "Acme", "ville": "Ville test",
            "code_postal": "75001", "latitude": 48.8566, "longitude": 2.3522,
            "date_creation": "2026-12-01T10:00:00+01:00",
            "salaire_libelle": "42 K € /an", "salaire_affiche": 1,
            "salaire_min_an": 42000, "type_contrat": "CDI", "temps_travail": "",
            "contact": "", "url": "https://x.fr/1", "categorie": "ok",
            "teletravail": 0,
        }
        base.update(surcharge)
        return base

    def test_liste_et_badge_nouveau(self):
        self.bd.enregistrer_offre(self._offre())
        # Aucune consultation : l'offre est « nouvelle ».
        resultat = main.liste_offres(mots="Directeur")
        self.assertEqual(resultat["total"], 1)
        self.assertTrue(resultat["offres"][0]["nouvelle"])
        # Après consultation, plus aucune nouvelle offre.
        main.marquer_consultation()
        resultat = main.liste_offres(mots="Directeur")
        self.assertFalse(resultat["offres"][0]["nouvelle"])

    def test_liste_filtre_categorie_et_rayon(self):
        self.bd.enregistrer_offre(self._offre(id="A", categorie="ok"))
        self.bd.enregistrer_offre(self._offre(
            id="B", categorie="a_verifier", salaire_affiche=0, salaire_libelle=""))
        resultat = main.liste_offres(mots="Directeur", categorie="a_verifier")
        self.assertEqual([o["id"] for o in resultat["offres"]], ["B"])
        # Hors rayon (~120 km) : exclue (pas de télétravail).
        self.bd.enregistrer_offre(self._offre(id="C", latitude=43.0, longitude=4.0))
        resultat = main.liste_offres(mots="Directeur", rayon=1)
        self.assertNotIn("C", [o["id"] for o in resultat["offres"]])

    def test_detail_introuvable_404(self):
        with self.assertRaises(HTTPException) as erreur:
            main.detalle_offre("INCONNU")
        self.assertEqual(erreur.exception.status_code, 404)

    def test_maj_statut_invalide_400(self):
        self.bd.enregistrer_offre(self._offre())
        with self.assertRaises(HTTPException) as erreur:
            main.maj_offre("OFFRE-1", {"statut": "Inventé"})
        self.assertEqual(erreur.exception.status_code, 400)

    def test_maj_statut_et_notes_valides(self):
        self.bd.enregistrer_offre(self._offre())
        self.assertTrue(main.maj_offre("OFFRE-1", {"statut": "Postulée"})["ok"])
        # Notes très longues : tronquées à 5000 caractères, jamais refusées.
        self.assertTrue(main.maj_offre("OFFRE-1", {"notes": "x" * 6000})["ok"])
        self.assertEqual(len(self.bd.obtenir_offre("OFFRE-1")["notes"]), 5000)
        self.assertEqual(self.bd.obtenir_offre("OFFRE-1")["statut"], "Postulée")

    def test_maj_offre_introuvable_404(self):
        with self.assertRaises(HTTPException) as erreur:
            main.maj_offre("INCONNU", {"statut": "Postulée"})
        self.assertEqual(erreur.exception.status_code, 404)

    def test_export_csv_bom_en_tetes_et_injection_neutralisee(self):
        self.bd.enregistrer_offre(self._offre())
        self.bd.maj_suivi("OFFRE-1", notes="=cmd|' /C calc'!A0")
        reponse = main.export_csv(mots="Directeur")
        contenu = "".join(asyncio.run(_lire(reponse)))
        self.assertTrue(contenu.startswith("\ufeff"))            # BOM Excel FR
        self.assertIn('"ID";"Titre"', contenu)                   # en-têtes
        self.assertIn("'=cmd|' /C calc'!A0", contenu)            # injection neutre
        self.assertIn("OFFRE-1", contenu)

    def test_export_csv_vide_a_quoi_en_tetes(self):
        reponse = main.export_csv(mots="MotQuiNeMatchePersonne")
        contenu = "".join(asyncio.run(_lire(reponse)))
        self.assertIn('"ID";"Titre"', contenu)  # en-tête même sans résultat

    def test_etat_serveur_structure(self):
        stub = mock.Mock()
        stub.etat.return_value = {"synchro_en_cours": False}
        with mock.patch.object(main, "synchroniseur", stub):
            self.assertEqual(main.etat_serveur(), {"synchro_en_cours": False})

    def test_sync_deja_en_cours(self):
        stub = mock.Mock()
        stub.lancer_arriere_plan.return_value = False
        with mock.patch.object(main, "synchroniseur", stub):
            resultat = main.declencher_synchro()
        self.assertFalse(resultat["demarree"])
        self.assertIn("déjà", resultat["message"])


async def _lire(reponse):
    """Collecte les blocs d'un StreamingResponse (itérateur asynchrone)."""
    blocs = []
    async for bloc in reponse.body_iterator:
        blocs.append(bloc)
    return blocs


if __name__ == "__main__":
    unittest.main()