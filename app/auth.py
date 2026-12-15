# -*- coding: utf-8 -*-
"""
JobHub — Gestion automatique du token OAuth2 France Travail
===========================================================

Le cycle de vie du jeton est géré SOUMIS automatiquement :
  - première obtention via le flux « client_credentials » ;
  - le jeton France Travail dure peu (environ 15 minutes) et fournit un
    « refresh_token » : on le renouvelle avant expiration (marge de 60 s) ;
  - si le refresh échoue, on retombe sur un client_credentials complet ;
  - en cas de 401 de l'API, le jeton est invalidé et regénéré.

L'utilisateur n'a JAMAIS à intervenir : il fournit client_id/client_secret
une fois (fichier .env ou config.json), le reste est automatique.
"""

import threading
import time

import requests

# Point d'authentification officiel du « realm partenaire » France Travail.
URL_JETON = "https://entreprise.francetravail.fr/connexion/oauth2/access_token?realm=%2Fpartenaire"
# Les DEUX scopes sont obligatoires (realm partenaire) : « api_offresdemploiv2 »
# seul est refusé par le serveur d'authentification France Travail.
PORTÉE = "api_offresdemploiv2 o2dsoffre"


class ErreurAuthentification(Exception):
    """Erreur identifiants/abonnement API (message destiné à l'utilisateur)."""


class GestionnaireJetons:
    def __init__(self, client_id: str, client_secret: str):
        self._client_id = client_id
        self._client_secret = client_secret
        self._jeton = None            # jeton d'accès en cours
        self._jeton_refresh = None    # jeton de renouvellement fourni par l'API
        self._expiration = 0.0        # horodatage epoch d'expiration du jeton
        self._verrou = threading.Lock()

    # ------------------------------------------------------------------ public
    def est_pour(self, client_id: str, client_secret: str) -> bool:
        """Vrai si ce gestionnaire a été construit avec ces identifiants.

        Évite aux appelants d'accéder aux attributs privés _client_id/_client_secret.
        """
        return self._client_id == client_id and self._client_secret == client_secret

    def obtenir_jeton(self) -> str:
        """Retourne un jeton valide, en le renouvelant si nécessaire (auto).

        Le verrou ne protège QUE l'état local : les appels réseau ont lieu
        HORS verrou, afin qu'`invalider()` depuis un autre thread ne bloque
        jamais pendant plusieurs dizaines de secondes.
        """
        with self._verrou:
            if self._jeton and time.time() < self._expiration - 60:
                return self._jeton
            jeton_refresh = self._jeton_refresh

        # Tentative 1 : refresh_token si disponible ; sinon client_credentials complet.
        jeton = None
        if jeton_refresh:
            try:
                jeton = self._poster({
                    "grant_type": "refresh_token",
                    "client_id": self._client_id,
                    "refresh_token": jeton_refresh,
                })
            except ErreurAuthentification:
                jeton = None  # on retombera sur client_credentials
        if jeton is None:
            jeton = self._poster({
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "scope": PORTÉE,
            })

        with self._verrou:
            self._enregistrer(jeton)
            return self._jeton

    def invalider(self) -> None:
        """À appeler après un 401 : force la regénération du jeton."""
        with self._verrou:
            self._jeton = None
            self._jeton_refresh = None
            self._expiration = 0.0

    # --------------------------------------------------------------- interne
    def _poster(self, donnees: dict) -> dict:
        try:
            reponse = requests.post(
                URL_JETON,
                data=donnees,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=30,
            )
        except requests.RequestException as erreur:
            raise ErreurAuthentification(f"Serveur d'authentification injoignable : {erreur}")
        if reponse.status_code != 200:
            detail = ""
            try:
                detail = reponse.json().get("error_description") or reponse.json().get("error", "")
            except ValueError:
                detail = reponse.text[:200]
            raise ErreurAuthentification(
                f"Authentification refusée (HTTP {reponse.status_code}) : {detail}. "
                "Vérifiez FT_CLIENT_ID / FT_CLIENT_SECRET dans .env et que votre "
                "abonnement « API Offres d'emploi » est actif (voir le guide)."
            )
        return reponse.json()

    def _enregistrer(self, jeton: dict) -> None:
        """Mémorise un jeton reçu (verrou DÉJÀ détenu par l'appelant).

        Une réponse HTTP 200 sans « access_token » (changement de format de
        l'API) lève une ErreurAuthentification explicite plutôt qu'un KeyError nu.
        """
        if not isinstance(jeton, dict) or not jeton.get("access_token"):
            raise ErreurAuthentification(
                "Réponse d'authentification France Travail invalide : "
                "champ « access_token » manquant."
            )
        try:
            expires_in = float(jeton.get("expires_in", 840))
        except (TypeError, ValueError):
            expires_in = 840.0
        self._jeton = jeton["access_token"]
        self._jeton_refresh = jeton.get("refresh_token")
        self._expiration = time.time() + expires_in