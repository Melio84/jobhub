# -*- coding: utf-8 -*-
"""
JobHub — Connecteur « Démonstration »
=====================================

S'active automatiquement quand aucun identifiant France Travail n'est
configuré (client_id / client_secret vides dans .env ou config.json).

Il génère des offres FICTIVES mais réalistes autour de Mazan, dans le même
format normalisé que l'API officielle, afin que tout le tableau de bord
(filtres, salaires, suivi, notifications) soit testable immédiatement.

Dès que de vrais identifiants sont renseignés, JobHub bascule tout seul
sur le connecteur France Travail — rien d'autre à changer.
"""

import hashlib
import random
from datetime import datetime, timedelta, timezone

from ..filtres import analyser_salaire, categoriser_salaire, detecter_teletravail

# Villes autour de Mazan (84) avec leurs coordonnées approximatives.
VILLES = [
    ("Mazan", "84380", 44.0575, 5.1289),
    ("Carpentras", "84200", 44.0556, 5.0472),
    ("Apt", "84400", 43.8775, 5.3936),
    ("Cavaillon", "84300", 43.8364, 5.0392),
    ("Pertuis", "84120", 43.6867, 5.5019),
    ("Avignon", "84000", 43.9493, 4.8055),
    ("Beaumont-de-Pertuis", "84120", 43.8139, 5.2919),
]

# Modèles d'annonces par mot-clé : (entreprise, ville, salaire, teletravail)
# salaire = None -> pas de salaire affiché (« À vérifier »).
_MODELES = {
    "Directeur": [
        ("Société Ventoux Négoces", "Carpentras", "42 K à 48 K € /an", False),
        ("Groupe Solaris Sud", "Avignon", None, False),
        ("Alpes Services & Co", "Mazan", "3 200 € brut/mois", False),
        ("NordSud Conseil", None, "40 K € /an", True),
    ],
    "Gérant": [
        ("Supermarché Du Ventoux", "Mazan", None, False),
        ("Boulangerie Artisanale Pernelle", "Cavaillon", "2 400 € brut/mois", False),
        ("Enseigne Top Affaire", "Pertuis", "38 K € /an", False),
    ],
    "Président": [
        ("Fondation Terre de Provence", "Apt", None, False),
        ("Holding Mistral Partners", None, "55 K à 65 K € /an", True),
    ],
    "Auditeur": [
        ("Cabinet Verneuil & Associés", "Avignon", "36 K à 42 K € /an", False),
        ("AuditPro Méditerranée", "Carpentras", None, False),
        ("FinCom Contrôles", None, "37 K € /an", True),
    ],
    "Intégrateur": [
        ("IA Solutions Provence", None, "45 K à 52 K € /an", True),
        ("TechVision Sud", "Carpentras", None, False),
        ("DataFlow France", "Avignon", "4 000 € brut/mois", False),
    ],
}

_DESCRIPTIONS = [
    "Vous rejoignez une équipe dynamique et prenez en charge le pilotage "
    "opérationnel d'un périmètre à forts enjeux : management, organisation, "
    "relation partenaires et suivi des indicateurs de performance.",
    "Sous l'autorité de la direction, vous garantissez la bonne exécution des "
    "processus, l'animation commerciale et le développement du portefeuille. "
    "Formation initiale assurée, évolution rapide envisagée.",
    "Vos missions : définition de la stratégie, coordination des équipes, "
    "suivi budgétaire et reporting. Environnement convivial et outils modernes. "
    "Poste à pourvoir rapidement.",
    "Nous recherchons un profil expérimenté, autonome et force de proposition, "
    "sens du service client et de la qualité de service. Rendez-vous "
    "hebdomadaires de pilotage, objectifs fixés en collaboration.",
]


def _id_demo(mot_cle: str, indice: int) -> str:
    """Identifiant stable (l'offre ne sera jamais dupliquée entre deux syncs)."""
    empreinte = hashlib.md5(f"demo-{mot_cle}-{indice}".encode()).hexdigest()[:7].upper()
    return f"DEMO-{empreinte}"


def fetch_offres(config: dict, jetons=None) -> list:
    """Fonction normalisée du connecteur : mêmes clés que la table `offres`."""
    centre = config["centre"]
    maintenant = datetime.now(timezone.utc)
    rng = random.Random(42)  # graine fixe : jeu d'offres stable et reproductible
    offres = []

    for mot_cle in config.get("mots_cles", []):
        mot_cle = str(mot_cle).strip()
        if not mot_cle:
            continue
        for indice, (entreprise, ville, salaire, telework) in enumerate(_MODELES.get(mot_cle, [])):
            if ville:
                nom, cp, lat, lon = next(v for v in VILLES if v[0] == ville)
            elif telework:
                # Offre en télétravail : lieu national fictif, hors rayon.
                nom, cp, lat, lon = "Télétravail (France)", "84000", 46.6033, 1.8883
            else:
                nom, cp, lat, lon = rng.choice(VILLES)

            # Dates réparties sur les 10 derniers jours, dont des « très récentes ».
            delai = rng.choice([0.3, 1, 4, 12, 30, 70, 120, 200])
            date_creation = (maintenant - timedelta(hours=delai)).isoformat(timespec="seconds")

            description = rng.choice(_DESCRIPTIONS)
            titre = f"{mot_cle} {'H/F' if indice % 2 == 0 else '(f/h)'} — {entreprise}"
            if telework:
                titre += " (télétravail complet possible)"
                description += " Poste en télétravail complet, visioconférences hebdomadaires."

            # Analyse salaire -> catégorie, exactement comme en mode réel.
            analyse = analyser_salaire({"libelle": salaire} if salaire else None)
            seuils = config.get("salaire", {})
            categorie = categoriser_salaire(
                analyse,
                float(seuils.get("min_mensuel_brut", 3000)),
                float(seuils.get("min_annuel_brut", 36000)),
            )

            offres.append({
                "id": _id_demo(mot_cle, indice),
                "source": "France Travail (démo)",
                "titre": titre,
                "description": description + " [Offre de démonstration — configurez vos "
                                             "identifiants France Travail dans .env pour des offres réelles.]",
                "entreprise": entreprise,
                "ville": nom,
                "code_postal": cp,
                "latitude": lat,
                "longitude": lon,
                "date_creation": date_creation,
                "salaire_libelle": salaire or "",
                "salaire_affiche": 1 if salaire else 0,
                "salaire_min_an": analyse["min_an"],
                "type_contrat": rng.choice(["CDI", "CDI", "CDD", "Temps plein CDI"]),
                "temps_travail": rng.choice(["Temps plein", "Temps plein", "35 h/semaine"]),
                "contact": "",
                "url": f"https://candidat.francetravail.fr/offres/recherche/detail/{_id_demo(mot_cle, indice)}",
                "teletravail": 1 if detecter_teletravail(titre, description) else 0,
                "categorie": categorie,
            })

    return offres