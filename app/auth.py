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
PORTÉE = "api_offresdemploiv2"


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
    def obtenir_jeton(self) -> str:
        """Retourne un jeton valide, en le renouvelant si nécessaire (auto)."""
        with self._verrou:
            if self._jeton and time.time() < self._expiration - 60:
                return self._jeton
            # Tentative 1 : refresh_token si disponible ; sinon client_credentials.
            if self._jeton_refresh and self._rafraichir():
                return self._jeton
            return self._obtenir_nouveau_jeton()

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

    def _obtenir_nouveau_jeton(self) -> str:
        jeton = self._poster(
            {
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "scope": PORTÉE,
            }
        )
        self._enregistrer(jeton)
        return self._jeton

    def _rafraichir(self) -> bool:
        try:
            jeton = self._poster(
                {
                    "grant_type": "refresh_token",
                    "client_id": self._client_id,
                    "refresh_token": self._jeton_refresh,
                }
            )
        except ErreurAuthentification:
            return False  # on retombera sur client_credentials
        self._enregistrer(jeton)
        return True

    def _enregistrer(self, jeton: dict) -> None:
        self._jeton = jeton["access_token"]
        self._jeton_refresh = jeton.get("refresh_token")
        self._expiration = time.time() + float(jeton.get("expires_in", 840))