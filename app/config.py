# -*- coding: utf-8 -*-
"""
JobHub — Gestion de la configuration
=====================================

Ordre de priorité pour les identifiants (le premier renseigné gagne) :
  1. Variables d'environnement  (FT_CLIENT_ID / FT_CLIENT_SECRET)
  2. Fichier .env               (même contenu que ci-dessus, ignoré par git)
  3. config.json                (section "api", ignoré par git lui aussi)

Les critères de recherche (mots-clés, rayon, télétravail, salaires) sont
lus depuis config.json. Le dashboard peut les modifier à chaud : ils sont
réécrits dans config.json, donc persistants et éditables à la main aussi.

Aucune donnée sensible n'est jamais écrite dans les journaux ni renvoyée
telle quelle par l'API : le frontend ne reçoit que « identifiants configurés : oui/non ».
"""

import json
import os
import threading
from pathlib import Path

RACINE_PROJET = Path(__file__).resolve().parent.parent
CHEMIN_CONFIG = RACINE_PROJET / "config.json"
CHEMIN_EXEMPLE = RACINE_PROJET / "config.example.json"
CHEMIN_ENV = RACINE_PROJET / ".env"

# Configuration par défaut si config.json est absent ou incomplet.
CONFIG_DEFAUT = {
    "api": {"client_id": "", "client_secret": ""},
    "centre": {
        "latitude": 44.0575,
        "longitude": 5.1289,
        "commune": "84072",
        "commune_nom": "Mazan",
        "code_postal": "84380",
        "rayon_km": 20,
    },
    "mots_cles": ["Directeur", "Gérant", "Président", "Auditeur", "Intégrateur"],
    "teletravail": True,
    "salaire": {"min_mensuel_brut": 3000, "min_annuel_brut": 36000},
    "synchronisation": {
        "intervalle_minutes": 15,
        "max_resultats": 150,
        "delai_entre_appels_secondes": 0.4,
    },
    "interface": {"notifications": True, "son": True},
}

_verrou = threading.Lock()


def _lire_env_fichier() -> dict:
    """Lit le fichier .env (format simple CLE=VALEUR) sans dépendance externe."""
    valeurs = {}
    if not CHEMIN_ENV.exists():
        return valeurs
    for ligne in CHEMIN_ENV.read_text(encoding="utf-8").splitlines():
        ligne = ligne.strip()
        if not ligne or ligne.startswith("#") or "=" not in ligne:
            continue
        cle, _, valeur = ligne.partition("=")
        valeurs[cle.strip()] = valeur.strip().strip('"').strip("'")
    return valeurs


def _fusionner(base: dict, surcharge: dict) -> dict:
    """Fusion récursive de dictionnaires (surcharge écrase base)."""
    resultat = dict(base)
    for cle, valeur in surcharge.items():
        if isinstance(valeur, dict) and isinstance(resultat.get(cle), dict):
            resultat[cle] = _fusionner(resultat[cle], valeur)
        else:
            resultat[cle] = valeur
    return resultat


def charger_config() -> dict:
    """Charge config.json (créé depuis l'exemple s'il manque) + fusionne le .env."""
    with _verrou:
        if not CHEMIN_CONFIG.exists():
            if CHEMIN_EXEMPLE.exists():
                CHEMIN_CONFIG.write_text(
                    CHEMIN_EXEMPLE.read_text(encoding="utf-8"), encoding="utf-8"
                )
            else:
                ecrire_config(CONFIG_DEFAUT)

        try:
            config_fichier = json.loads(CHEMIN_CONFIG.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            config_fichier = {}

        config = _fusionner(CONFIG_DEFAUT, config_fichier)

        # Les identifiants de l'environnement (.env ou variables système) priment.
        env = _lire_env_fichier()
        client_id = (
            os.environ.get("FT_CLIENT_ID")
            or env.get("FT_CLIENT_ID")
            or config["api"].get("client_id", "")
        )
        client_secret = (
            os.environ.get("FT_CLIENT_SECRET")
            or env.get("FT_CLIENT_SECRET")
            or config["api"].get("client_secret", "")
        )
        config["api"]["client_id"] = (client_id or "").strip()
        config["api"]["client_secret"] = (client_secret or "").strip()
        return config


def ecrire_config(config: dict) -> None:
    """Réécrit config.json de façon atomique (utilisé par le dashboard)."""
    with _verrou:
        temporaire = CHEMIN_CONFIG.with_suffix(".json.tmp")
        temporaire.write_text(
            json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporaire.replace(CHEMIN_CONFIG)


def identifiants_configures(config: dict) -> bool:
    """Vrai si client_id ET client_secret sont renseignés."""
    return bool(config["api"].get("client_id")) and bool(config["api"].get("client_secret"))