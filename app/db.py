# -*- coding: utf-8 -*-
"""
JobHub — Base de données SQLite
===============================

Rôle :
  - Persister les offres récupérées (déduplication STRICTE par ID France Travail :
    la clé primaire est l'identifiant de l'offre, jamais de doublon possible).
  - Conserver le suivi des candidatures (statut + notes) qui survit aux
    synchronisations : une ré-sync ne touche jamais statut/notes/premier_vue.
  - Stocker l'état technique (dernière synchro, erreurs, date de consultation).

Accès thread-sûs (verrou global) car le serveur FastAPI et le thread de
synchronisation partagent la même connexion.
"""

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

RACINE_PROJET = Path(__file__).resolve().parent.parent
CHEMIN_DB = RACINE_PROJET / "jobhub.db"

# Statuts possibles du suivi des candidatures.
STATUTS = ["Nouvelle", "Sauvegardée", "Postulée", "Entretien", "Refusée"]

# Colonnes de la table offres (hors statut/notes/premier_vue gérés à part).
_COLONNES_OFFRE = [
    "id", "source", "titre", "description", "entreprise",
    "ville", "code_postal", "latitude", "longitude",
    "date_creation", "salaire_libelle", "salaire_affiche",
    "salaire_min_an", "type_contrat", "temps_travail", "contact",
    "url", "categorie", "teletravail",
]


def maintenant_iso() -> str:
    """Horodatage local ISO-8601 (secondes) — sert aux comparaisons de dates."""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def instant_iso(texte):
    """Parse un horodatage ISO-8601 en datetime comparable (None si illisible).

    La comparaison de dates passées par `instant_iso` est préférée à la
    comparaison lexicographique de chaînes : deux horodatages portant des
    décalages UTC différents (passage heure d'été/hiver) ne se trient pas
    correctement en comparant leur texte brut.
    """
    if not texte:
        return None
    try:
        return datetime.fromisoformat(str(texte))
    except (TypeError, ValueError):
        return None


class BaseDeDonnees:
    def __init__(self, chemin: Path = CHEMIN_DB):
        self._verrou = threading.RLock()
        self._connexion = sqlite3.connect(str(chemin), check_same_thread=False)
        self._connexion.row_factory = sqlite3.Row
        self._creer_tables()

    # ------------------------------------------------------------------ tables
    def _creer_tables(self) -> None:
        with self._verrou:
            self._connexion.executescript(
                """
                CREATE TABLE IF NOT EXISTS offres (
                    id              TEXT PRIMARY KEY,   -- ID France Travail = déduplication absolue
                    source          TEXT NOT NULL,
                    titre           TEXT,
                    description     TEXT,
                    entreprise      TEXT,
                    ville           TEXT,
                    code_postal     TEXT,
                    latitude        REAL,
                    longitude       REAL,
                    date_creation   TEXT,
                    salaire_libelle TEXT,
                    salaire_affiche INTEGER DEFAULT 0,  -- 1 si l'offre affiche un salaire
                    salaire_min_an  INTEGER,            -- estimation brute annuelle si parsable
                    type_contrat    TEXT,
                    temps_travail   TEXT,
                    contact         TEXT,
                    url             TEXT,
                    categorie       TEXT,               -- 'ok' | 'a_verifier' | 'exclu'
                    teletravail     INTEGER DEFAULT 0,
                    statut          TEXT DEFAULT 'Nouvelle',
                    notes           TEXT DEFAULT '',
                    premier_vue     TEXT,               -- première détection par JobHub
                    derniere_vue    TEXT                 -- dernière synchro l'ayant retrouvée
                );
                CREATE TABLE IF NOT EXISTS etat (
                    cle    TEXT PRIMARY KEY,
                    valeur TEXT
                );
                """
            )
            self._connexion.commit()

    # ------------------------------------------------------------------- offres
    def enregistrer_offre(self, offre: dict) -> bool:
        """Insère ou met à jour une offre normalisée.

        Retourne True si l'offre est NOUVELLE (jamais vue), False sinon.
        Les champs suivi (statut, notes, premier_vue) ne sont JAMAIS écrasés.
        """
        with self._verrou:
            existante = self._connexion.execute(
                "SELECT id FROM offres WHERE id = ?", (offre["id"],)
            ).fetchone()
            valeurs = {colonne: offre.get(colonne) for colonne in _COLONNES_OFFRE}
            if existante:
                assignments = ", ".join(f"{c} = ?" for c in _COLONNES_OFFRE if c != "id")
                self._connexion.execute(
                    f"UPDATE offres SET {assignments}, derniere_vue = ? WHERE id = ?",
                    [valeurs[c] for c in _COLONNES_OFFRE if c != "id"]
                    + [maintenant_iso(), offre["id"]],
                )
                self._connexion.commit()
                return False
            valeurs["premier_vue"] = maintenant_iso()
            valeurs["derniere_vue"] = valeurs["premier_vue"]
            colonnes = _COLONNES_OFFRE + ["premier_vue", "derniere_vue"]
            self._connexion.execute(
                f"INSERT INTO offres ({', '.join(colonnes)}) "
                f"VALUES ({', '.join('?' * len(colonnes))})",
                [valeurs[c] for c in colonnes],
            )
            self._connexion.commit()
            return True

    def compter_offres(self) -> int:
        with self._verrou:
            return self._connexion.execute("SELECT COUNT(*) FROM offres").fetchone()[0]

    def lister_offres(self) -> list:
        """Toutes les offres brutes (le filtrage se fait dans filtres.py)."""
        with self._verrou:
            lignes = self._connexion.execute(
                "SELECT * FROM offres ORDER BY date_creation DESC"
            ).fetchall()
        return [dict(ligne) for ligne in lignes]

    def obtenir_offre(self, offre_id: str):
        with self._verrou:
            ligne = self._connexion.execute(
                "SELECT * FROM offres WHERE id = ?", (offre_id,)
            ).fetchone()
        return dict(ligne) if ligne else None

    def maj_suivi(self, offre_id: str, statut=None, notes=None) -> bool:
        """Met à jour le statut et/ou les notes d'une offre (suivi candidatures)."""
        with self._verrou:
            morceaux, valeurs = [], []
            if statut is not None:
                morceaux.append("statut = ?")
                valeurs.append(statut)
            if notes is not None:
                morceaux.append("notes = ?")
                valeurs.append(notes)
            if not morceaux:
                return False
            valeurs.append(offre_id)
            curseur = self._connexion.execute(
                f"UPDATE offres SET {', '.join(morceaux)} WHERE id = ?", valeurs
            )
            self._connexion.commit()
            return curseur.rowcount > 0

    def compter_par_statut(self) -> dict:
        with self._verrou:
            lignes = self._connexion.execute(
                "SELECT statut, COUNT(*) AS n FROM offres GROUP BY statut"
            ).fetchall()
        compte = {statut: 0 for statut in STATUTS}
        for ligne in lignes:
            # Un statut hors STATUTS (édition manuelle de la base, ancienne
            # version) est ignoré plutôt que de faire planter /api/etat.
            if ligne["statut"] in compte:
                compte[ligne["statut"]] = ligne["n"]
        return compte

    def offres_nouvelles_depuis(self, date_iso: str) -> int:
        """Nombre d'offres détectées après la date de dernière consultation.

        Comparaison d'instants parsés (robuste au changement d'heure d'été/hiver) ;
        repli sur la comparaison de chaînes si la consultation est illisible.
        """
        with self._verrou:
            consultation = instant_iso(date_iso)
            if consultation is None:
                return self._connexion.execute(
                    "SELECT COUNT(*) FROM offres WHERE premier_vue > ?", (date_iso or "",)
                ).fetchone()[0]
            lignes = self._connexion.execute(
                "SELECT premier_vue FROM offres"
            ).fetchall()
        return sum(
            1 for ligne in lignes
            if (instant_vue := instant_iso(ligne["premier_vue"])) is not None
            and instant_vue > consultation
        )

    # --------------------------------------------------------------------- état
    def get_etat(self, cle: str, defaut=None):
        with self._verrou:
            ligne = self._connexion.execute(
                "SELECT valeur FROM etat WHERE cle = ?", (cle,)
            ).fetchone()
        return ligne["valeur"] if ligne else defaut

    def set_etat(self, cle: str, valeur) -> None:
        with self._verrou:
            self._connexion.execute(
                "INSERT INTO etat (cle, valeur) VALUES (?, ?) "
                "ON CONFLICT(cle) DO UPDATE SET valeur = excluded.valeur",
                (cle, str(valeur)),
            )
            self._connexion.commit()

    def marquer_consultation(self) -> str:
        """Enregistre l'instant où l'utilisateur a consulté le tableau de bord."""
        instant = maintenant_iso()
        self.set_etat("derniere_consultation", instant)
        return instant