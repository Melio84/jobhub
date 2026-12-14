# -*- coding: utf-8 -*-
"""
JobHub — Connecteurs de sources d'offres
========================================

Chaque source est un module indépendant exposant :

    fetch_offres(config, jetons=None) -> list[dict]

retournant des offres déjà NORMALISÉES (mêmes clés que la table `offres`).
Pour ajouter APEC ou une autre source plus tard : créer un module dans ce
dossier avec la même fonction, puis l'enregistrer dans `CHOIX_CONNECTEURS`.
Le reste de l'application (base, filtres, API, dashboard) n'a pas à bouger.
"""

from . import demo, francetravail  # noqa: F401


def choisir_connecteur(config: dict):
    """Retourne (nom, module_connecteur) selon la configuration courante.

    Sans identifiants France Travail, JobHub bascule automatiquement en
    MODE DÉMONSTRATION (données d'exemple) pour que le dashboard reste utilisable.
    """
    if config["api"].get("client_id") and config["api"].get("client_secret"):
        return "France Travail", francetravail
    return "Démonstration", demo