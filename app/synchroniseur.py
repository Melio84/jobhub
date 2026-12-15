# -*- coding: utf-8 -*-
"""
JobHub — Synchroniseur périodique
=================================

Thread d'arrière-plan qui appelle le connecteur actif (France Travail ou
démonstration) à intervalle régulier (15 min par défaut) et enregistre les
offres en base.

Garanties :
  - UNE seule synchronisation à la fois (verrou) — respect des quotas API ;
  - une erreur réseau/quota ne tue pas le serveur : elle est mémorisée dans
    l'état et affichée dans le dashboard ;
  - déduplication absolue : la clé primaire est l'ID France Travail.
"""

import threading

from .auth import ErreurAuthentification, GestionnaireJetons
from .connecteurs import choisir_connecteur
from .db import maintenant_iso


class Synchroniseur:
    def __init__(self, base, obtenir_config):
        self._base = base
        self._obtenir_config = obtenir_config
        self._verrou_sync = threading.Lock()   # garantit une seule sync à la fois
        self._reservation = threading.Lock()   # rejette les lancements manuels en double
        self._jetons = None                    # gestionnaire de jetons France Travail
        self._thread = None
        self._arret = threading.Event()
        self.en_cours = False

    # ------------------------------------------------------------------ cycle de vie
    def demarrer(self) -> None:
        """Lance la boucle périodique en arrière-plan."""
        self._thread = threading.Thread(target=self._boucle, daemon=True, name="jobhub-sync")
        self._thread.start()

    def arreter(self) -> None:
        self._arret.set()

    def _boucle(self) -> None:
        # Première synchro immédiate au démarrage, puis toutes les `intervalle_minutes`.
        self.synchroniser_maintenant()
        while not self._arret.is_set():
            try:
                config = self._obtenir_config()
                try:
                    minutes = float(config.get("synchronisation", {}).get("intervalle_minutes", 15))
                except (TypeError, ValueError):
                    minutes = 15.0
            except Exception as erreur:
                # Une config illisible ne doit JAMAIS tuer le thread de synchro :
                # on le journalise et on réessaie bientôt.
                self._journaliser_erreur(erreur)
                self._attendre(60)
                continue
            # Garde-fou : jamais moins d'une synchronisation par minute,
            # même si la config à chaud est invalide (0, négatif, texte…).
            intervalle = max(60.0, minutes * 60)
            self._attendre(intervalle)

    def _attendre(self, secondes: float) -> None:
        """Attend par pas de 5 s pour réagir vite à l'arrêt."""
        for _ in range(max(1, int(secondes // 5))):
            if self._arret.wait(5):
                return

    def _journaliser_erreur(self, erreur) -> None:
        """Mémorise une erreur dans l'état (affichée par le dashboard), sans planter."""
        try:
            self._base.set_etat("derniere_erreur", f"Configuration illisible : {erreur}")
        except Exception:
            pass  # même la base est injoignable : silence plutôt que mort du thread

    # ------------------------------------------------------------------ lancement manuel
    def lancer_arriere_plan(self) -> bool:
        """Lance une synchro en arrière-plan ; False si une autre est déjà réservée.

        Contrairement à un simple test de `en_cours` (posé APRÈS acquisition du
        verrou), la réservation est atomique : deux clics rapides sur « Synchroniser »
        ne peuvent pas mettre deux synchros complètes en file d'attente (chaune
        consomme le quota API).
        """
        if not self._reservation.acquire(blocking=False):
            return False

        def _tour():
            try:
                self.synchroniser_maintenant()
            finally:
                self._reservation.release()

        threading.Thread(target=_tour, daemon=True, name="jobhub-sync-manuelle").start()
        return True

    # ------------------------------------------------------------------- synchro
    def synchroniser_maintenant(self) -> dict:
        """Exécute une synchronisation complète. Retourne un résumé JSON-able."""
        with self._verrou_sync:  # si une synchro tourne déjà, on attend (une seule à la fois)
            self.en_cours = True
            try:
                config = self._obtenir_config()
                nom_connecteur, connecteur = choisir_connecteur(config)

                # (Ré)instancie le gestionnaire de jetons si besoin (identifiants changes).
                if nom_connecteur == "France Travail":
                    if self._jetons is None or not self._jetons.est_pour(
                        config["api"].get("client_id", ""),
                        config["api"].get("client_secret", ""),
                    ):
                        self._jetons = GestionnaireJetons(
                            config["api"].get("client_id", ""),
                            config["api"].get("client_secret", ""),
                        )

                offres = connecteur.fetch_offres(config, self._jetons)
                nouvelles = 0
                for offre in offres:
                    if self._base.enregistrer_offre(offre):
                        nouvelles += 1

                resume = {
                    "succes": True,
                    "connecteur": nom_connecteur,
                    "mode_demo": nom_connecteur == "Démonstration",
                    "heure": maintenant_iso(),
                    "offres_recues": len(offres),
                    "nouvelles": nouvelles,
                    "total_en_base": self._base.compter_offres(),
                }
                self._base.set_etat("derniere_synchro", resume["heure"])
                self._base.set_etat("derniere_erreur", "")
                return resume
            except Exception as erreur:
                message = str(erreur)
                self._base.set_etat("derniere_erreur", message)
                self._base.set_etat("derniere_synchro_echouee", maintenant_iso())
                return {"succes": False, "erreur": message, "heure": maintenant_iso()}
            finally:
                self.en_cours = False

    def etat(self) -> dict:
        """État technique affiché par le dashboard (synchro, erreurs, compteurs)."""
        config = self._obtenir_config()
        nom_connecteur, _ = choisir_connecteur(config)
        derniere_consultation = self._base.get_etat("derniere_consultation") or ""
        return {
            "connecteur": nom_connecteur,
            "mode_demo": nom_connecteur == "Démonstration",
            "synchro_en_cours": self.en_cours,
            "derniere_synchro": self._base.get_etat("derniere_synchro") or "",
            "derniere_erreur": self._base.get_etat("derniere_erreur") or "",
            "derniere_consultation": derniere_consultation,
            "nouvelles_non_consultees": self._base.offres_nouvelles_depuis(derniere_consultation),
            "total_en_base": self._base.compter_offres(),
            "compte_par_statut": self._base.compter_par_statut(),
            "intervalle_minutes": config.get("synchronisation", {}).get("intervalle_minutes", 15),
        }