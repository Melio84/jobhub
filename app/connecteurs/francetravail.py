# -*- coding: utf-8 -*-
"""
JobHub — Connecteur France Travail (API Offres d'emploi v2)
===========================================================

Récupère les offres via l'API officielle :
  GET https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search

Stratégie de recherche (logique OU sur les mots-clés postes) :
  - une recherche par mot-clé avec filtre géolocalisation (commune INSEE +
    distance) -> offres dans le rayon paramétrable ;
  - si le télétravail est activé, une recherche supplémentaire par mot-clé
    sans filtre géographique, puis on ne garde que les offres mentionnant
    explicitement le télétravail / la visio.

Respect des limites de l'API :
  - pagination bornée à 150 offres par recherche (règle API : 0-149) ;
  - délai entre les appels ;
  - 401 -> le jeton est invalidé et la requête rejouée UNE fois ;
  - 403/429 -> ErreurQuota avec message clair pour le dashboard.
"""

import time

import requests

from ..auth import ErreurAuthentification
from ..filtres import (
    analyser_salaire,
    categoriser_salaire,
    detecter_teletravail,
    distance_haversine,
)

URL_RECHERCHE = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"

# Mots-clés de recherche texte additionnels (visio) — optionnels.


class ErreurAPI(Exception):
    """Erreur réseau / API avec message destiné à l'utilisateur du dashboard."""


def _en_tete(jetons) -> dict:
    return {"Authorization": f"Bearer {jetons.obtenir_jeton()}"}


def _rechercher(params: dict, jetons) -> list:
    """Une requête de recherche avec gestion 401 (renouvellement auto du jeton)."""
    for tentative in range(2):
        try:
            reponse = requests.get(URL_RECHERCHE, params=params, headers=_en_tete(jetons), timeout=30)
        except requests.RequestException as erreur:
            raise ErreurAPI(f"API France Travail injoignable : {erreur}")
        if reponse.status_code == 401 and tentative == 0:
            jetons.invalider()  # jeton expiré : régénéré automatiquement, on réessaie
            continue
        if reponse.status_code in (403, 429):
            raise ErreurAPI(
                "Quota API France Travail atteint ou accès refusé (HTTP "
                f"{reponse.status_code}). La prochaine synchronisation réessaiera."
            )
        if reponse.status_code != 200:
            raise ErreurAPI(f"API France Travail : erreur HTTP {reponse.status_code} — {reponse.text[:200]}")
        return reponse.json().get("resultats", [])
    return []


def _normaliser(brut: dict, config: dict) -> dict:
    """Convertit une offre brute de l'API au format normalisé de JobHub."""
    centre = config["centre"]
    lieu = brut.get("lieuTravail") or {}
    entreprise = brut.get("entreprise") or {}

    latitude = lieu.get("latitude", lieu.get("lat"))
    longitude = lieu.get("longitude", lieu.get("lng"))
    try:
        latitude = float(latitude) if latitude is not None else None
        longitude = float(longitude) if longitude is not None else None
    except (TypeError, ValueError):
        latitude = longitude = None

    # Temps de travail (clé variable selon versions de l'API).
    temps = (
        (brut.get("tempsPlein") or brut.get("tempsTravail") or brut.get("tempsDeTravail") or {})
    )
    if isinstance(temps, dict):
        temps_travail = temps.get("libelle") or ""
    else:
        temps_travail = str(temps or "")

    # Contact éventuel (téléphone / email fournis par l'annonce).
    contact = brut.get("contact") or {}
    if isinstance(contact, dict):
        contact = ", ".join(str(v) for v in contact.values() if v)

    identifiant = str(brut.get("id") or "").strip()
    analyse = analyser_salaire(brut.get("salaire"))
    return {
        "id": identifiant,
        "source": "France Travail",
        "titre": brut.get("intitule") or "",
        "description": brut.get("description") or "",
        "entreprise": entreprise.get("nom") or entreprise.get("libelle") or "",
        "ville": lieu.get("libelle") or lieu.get("commune") or "",
        "code_postal": lieu.get("codePostal") or "",
        "latitude": latitude,
        "longitude": longitude,
        "date_creation": brut.get("dateCreation") or brut.get("dateActualisation") or "",
        "salaire_libelle": analyse["libelle"],
        "salaire_affiche": 1 if analyse["affiche"] else 0,
        "salaire_min_an": analyse["min_an"],
        "type_contrat": brut.get("typeContratLibelle") or brut.get("typeContrat") or "",
        "temps_travail": temps_travail,
        "contact": contact,
        "url": f"https://candidat.francetravail.fr/offres/recherche/detail/{identifiant}",
        "teletravail": 1 if detecter_teletravail(brut.get("intitule"), brut.get("description")) else 0,
    }


def fetch_offres(config: dict, jetons) -> list:
    """Fonction normalisée du connecteur : retourne la liste des offres trouvées."""
    mots_cles = [m for m in config.get("mots_cles", []) if str(m).strip()]
    if not mots_cles:
        return []

    centre = config["centre"]
    rayon = int(centre.get("rayon_km") or 20)
    commune = centre.get("commune")  # code INSEE (84072 = Mazan)
    max_resultats = int(config.get("synchronisation", {}).get("max_resultats", 150))
    delai = float(config.get("synchronisation", {}).get("delai_entre_appels_secondes", 0.4))
    seuils = config.get("salaire", {})

    vus = set()
    offres = []

    def ajouter(bruts: list):
        for brut in bruts:
            offre = _normaliser(brut, config)
            if not offre["id"] or offre["id"] in vus:
                continue
            vus.add(offre["id"])
            # Catégorie salaire selon les seuils courants (config modifiable à chaud).
            offre["categorie"] = categoriser_salaire(
                analyser_salaire({"libelle": offre["salaire_libelle"],
                                  "valeur": brut.get("salaire", {}).get("valeur")
                                  if isinstance(brut.get("salaire"), dict) else None,
                                  "periode": brut.get("salaire", {}).get("periode")
                                  if isinstance(brut.get("salaire"), dict) else None}),
                float(seuils.get("min_mensuel_brut", 3000)),
                float(seuils.get("min_annuel_brut", 36000)),
            )
            offres.append(offre)

    for mot_cle in mots_cles:
        # --- 1) recherche géolocalisée autour du centre (Mazan par défaut) ---
        params = {
            "motsCles": mot_cle,
            "commune": commune,
            "distance": rayon,
            "range": f"0-{min(max_resultats, 150) - 1}",
        }
        ajouter(_rechercher(params, jetons))
        time.sleep(delai)

        # --- 2) recherche nationale si le télétravail est activé ---
        if config.get("teletravail"):
            params_sans_geo = {
                "motsCles": mot_cle,
                "range": f"0-{min(max_resultats, 150) - 1}",
            }
            nouvelles = _rechercher(params_sans_geo, jetons)
            # On ne conserve que celles qui mentionnent réellement le télétravail.
            ajouter([b for b in nouvelles
                     if detecter_teletravail(b.get("intitule"), b.get("description"))
                     and str(b.get("id")) not in vus])
            time.sleep(delai)

    return offres