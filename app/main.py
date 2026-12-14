# -*- coding: utf-8 -*-
"""
JobHub — Serveur web local (FastAPI)
====================================

Point d'entrée :
    python -m app.main        (ou simplement DEMARRER.bat)

Sert :
  - le dashboard (fichiers statiques/ : HTML/CSS/JS vanilla) ;
  - l'API JSON locale utilisée par le dashboard.

Sécurité : le serveur n'écoute QUE sur 127.0.0.1 (machine locale), et les
identifiants France Travail ne sont jamais exposés par l'API (masqués).
"""

import csv
import io
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config as module_config
from .db import STATUTS, BaseDeDonnees
from .filtres import filtrer_offres
from .synchroniseur import Synchroniseur

RACINE = Path(__file__).resolve().parent.parent
DOSSIER_STATIQUE = RACINE / "static"

base_donnees = BaseDeDonnees()
synchroniseur = Synchroniseur(base_donnees, module_config.charger_config)


@asynccontextmanager
async def cycle_de_vie(app: FastAPI):
    """Au démarrage : lance la synchro périodique. À l'arrêt : nettoyage."""
    synchroniseur.demarrer()
    yield
    synchroniseur.arreter()


app = FastAPI(title="JobHub", lifespan=cycle_de_vie)
app.mount("/statique", StaticFiles(directory=str(DOSSIER_STATIQUE)), name="statique")


# --------------------------------------------------------------------- pages
@app.get("/")
def page_principale():
    return FileResponse(DOSSIER_STATIQUE / "index.html")


# ------------------------------------------------------------------ config
@app.get("/api/config")
def lire_config():
    """Retourne la configuration SANS les secrets (jamais exposés au navigateur)."""
    config = module_config.charger_config()
    publique = {
        k: v for k, v in config.items() if k != "api"
    }
    publique["api"] = {
        "configures": module_config.identifiants_configures(config),
    }
    return publique


@app.put("/api/config")
def maj_config(modifications: dict):
    """Modification à chaud des critères depuis le dashboard.

    Seules les sections connues sont acceptées ; fusion récursive dans
    config.json (les identifiants ne sont jamais touchés ici).
    """
    config = module_config.charger_config()
    sections_autorisees = ("centre", "salaire", "synchronisation", "interface")
    for cle, valeur in (modifications or {}).items():
        if cle == "mots_cles" and isinstance(valeur, list):
            config["mots_cles"] = [str(m).strip() for m in valeur if str(m).strip()]
        elif cle == "teletravail":
            config["teletravail"] = bool(valeur)
        elif cle in sections_autorisees and isinstance(valeur, dict):
            config[cle] = module_config._fusionner(config[cle], valeur)
    module_config.ecrire_config(config)
    return {"ok": True}


# ------------------------------------------------------------------- offres
def _construire_criteres(
    mots: str | None, q: str | None, rayon: float | None, teletravail: bool | None,
    categorie: str | None, statut: str | None, masquer_refusees: bool | None,
    config: dict,
) -> dict:
    """Construit le dictionnaire de critères pour filtres.filtrer_offres.

    Les valeurs envoyées par le dashboard priment sur config.json ; sinon
    on utilise les critères enregistrés.
    """
    return {
        "mots_cles": [m for m in mots.split(",") if m.strip()] if mots is not None
        else config.get("mots_cles", []),
        "q": q or "",
        "rayon_km": float(rayon) if rayon is not None else float(config["centre"].get("rayon_km", 20)),
        "teletravail": bool(teletravail) if teletravail is not None else bool(config.get("teletravail", True)),
        "categorie": categorie,
        "statut": statut,
        "masquer_refusees": bool(masquer_refusees),
    }


@app.get("/api/offres")
def liste_offres(
    mots: str | None = None,
    q: str | None = None,
    rayon: float | None = None,
    teletravail: bool | None = None,
    categorie: str | None = None,
    statut: str | None = None,
    masquer_refusees: bool = False,
):
    """Liste filtrée des offres (plus récentes d'abord), prête pour le dashboard."""
    config = module_config.charger_config()
    criteres = _construire_criteres(
        mots, q, rayon, teletravail, categorie, statut, masquer_refusees, config
    )
    lignes = filtrer_offres(base_donnees.lister_offres(), criteres, config["centre"])
    derniere_consultation = base_donnees.get_etat("derniere_consultation") or ""
    for offre in lignes:
        offre["nouvelle"] = bool(offre.get("premier_vue") and offre["premier_vue"] > derniere_consultation)
    return {"offres": lignes, "total": len(lignes)}


@app.get("/api/offres/{offre_id}")
def detalle_offre(offre_id: str):
    offre = base_donnees.obtenir_offre(offre_id)
    if not offre:
        raise HTTPException(status_code=404, detail="Offre introuvable")
    return offre


@app.patch("/api/offres/{offre_id}")
def maj_offre(offre_id: str, corps: dict):
    """Met à jour le suivi : statut (clic) et/ou notes (texte libre)."""
    statut = corps.get("statut")
    if statut is not None and statut not in STATUTS:
        raise HTTPException(status_code=400, detail=f"Statut invalide : {statut}")
    notes = corps.get("notes")
    if notes is not None:
        notes = str(notes)[:5000]
    if not base_donnees.maj_suivi(offre_id, statut=statut, notes=notes):
        raise HTTPException(status_code=404, detail="Offre introuvable")
    return {"ok": True}


# --------------------------------------------------------------------- état
@app.get("/api/etat")
def etat_serveur():
    """Synchro en cours, dernière synchro, erreurs, compteurs de statuts."""
    return synchroniseur.etat()


@app.post("/api/sync")
def declencher_synchro():
    """Synchronisation manuelle (bouton du dashboard). Une seule à la fois."""
    if synchroniseur.en_cours:
        return {"demarree": False, "message": "Une synchronisation est déjà en cours."}
    threading.Thread(target=synchroniseur.synchroniser_maintenant, daemon=True).start()
    return {"demarree": True}


@app.post("/api/consultation")
def marquer_consultation():
    """Le frontend appelle cette route au chargement de la page :
    les offres vues depuis sont alors « consultées » (plus de badge NOUVEAU)."""
    return {"derniere_consultation": base_donnees.marquer_consultation()}


# ------------------------------------------------------------------- export
@app.get("/api/export.csv")
def export_csv(
    mots: str | None = None,
    q: str | None = None,
    rayon: float | None = None,
    teletravail: bool | None = None,
    categorie: str | None = None,
    statut: str | None = None,
    masquer_refusees: bool = False,
):
    """Export CSV de la sélection courante (séparateur « ; » + BOM : Excel FR OK)."""
    config = module_config.charger_config()
    criteres = _construire_criteres(
        mots, q, rayon, teletravail, categorie, statut, masquer_refusees, config
    )
    lignes = filtrer_offres(base_donnees.lister_offres(), criteres, config["centre"])
    colonnes = ["id", "titre", "entreprise", "ville", "code_postal", "distance_km",
                "date_creation", "salaire_libelle", "categorie", "type_contrat",
                "temps_travail", "teletravail", "statut", "notes", "url", "source"]
    entetes = ["ID", "Titre", "Entreprise", "Ville", "Code postal", "Distance (km)",
               "Date publication", "Salaire", "Catégorie", "Contrat", "Temps de travail",
               "Télétravail", "Statut", "Notes", "Lien", "Source"]

    def generateur():
        tampon = io.StringIO()
        # BOM UTF-8 : Excel ouvre le fichier sans problème d'accents.
        tampon.write("\ufeff")
        exporteur = csv.writer(tampon, delimiter=";", quoting=csv.QUOTE_ALL)
        exporteur.writerow(entetes)
        for offre in lignes:
            exporteur.writerow([offre.get(c, "") for c in colonnes])
            yield tampon.getvalue()
            tampon.seek(0)
            tampon.truncate(0)

    nom = "jobhub_export.csv"
    return StreamingResponse(
        generateur(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nom}"'},
    )


# ------------------------------------------------------------------ lancement
def _port() -> int:
    try:
        return int(os.environ.get("JOBHUB_PORT", "8000"))
    except ValueError:
        return 8000


if __name__ == "__main__":
    # Fichier PID utilisé par ARRETER.bat pour stopper proprement le serveur.
    (RACINE / "jobhub.pid").write_text(str(os.getpid()), encoding="utf-8")
    try:
        uvicorn.run(app, host="127.0.0.1", port=_port(), log_level="warning")
    finally:
        (RACINE / "jobhub.pid").unlink(missing_ok=True)