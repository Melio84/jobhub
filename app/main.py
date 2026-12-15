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
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config as module_config
from .db import STATUTS, BaseDeDonnees, instant_iso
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

# --------------------------------------------------------------------- sécurité
# En-têtes de sécurité appliqués à toutes les réponses (pages et API).
# Le CSP interdit scripts/styles/frames externes : la seule origine autorisée
# est le serveur local ; l'icône SVG encodée en data: reste permise (img-src).
EN_TETES_SECURITE = {
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=(), payment=()",
}


@app.middleware("http")
async def ajouter_en_tetes_securite(request, call_next):
    reponse = await call_next(request)
    for cle, valeur in EN_TETES_SECURITE.items():
        reponse.headers.setdefault(cle, valeur)
    return reponse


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
        elif cle == "centre" and isinstance(valeur, dict):
            # Validation explicite : un rayon non numérique (null, texte, NaN)
            # corromprait toute la suite (float(None) -> 500 sur /api/offres).
            if "rayon_km" in valeur:
                try:
                    valeur = dict(valeur, rayon_km=float(valeur["rayon_km"]))
                except (TypeError, ValueError):
                    raise HTTPException(
                        status_code=400, detail="rayon_km doit être un nombre"
                    )
            config["centre"] = module_config.fusionner(config["centre"], valeur)
        elif cle == "synchronisation" and isinstance(valeur, dict):
            if "max_resultats" in valeur:
                try:
                    valeur = dict(valeur, max_resultats=int(valeur["max_resultats"]))
                except (TypeError, ValueError):
                    raise HTTPException(
                        status_code=400, detail="max_resultats doit être un entier"
                    )
                if valeur["max_resultats"] < 1:
                    raise HTTPException(
                        status_code=400, detail="max_resultats doit être au moins 1"
                    )
            config["synchronisation"] = module_config.fusionner(config["synchronisation"], valeur)
        elif cle == "salaire" and isinstance(valeur, dict):
            # Validation : des seuils non numériques (texte, null) feraient
            # planter le catégoriage salaire pendant la synchronisation
            # (float(None)/float("abc") -> ValueError à chaque synchro).
            for champ in ("min_mensuel_brut", "min_annuel_brut"):
                if champ in valeur:
                    try:
                        valeur = dict(valeur)
                        valeur[champ] = float(valeur[champ])
                    except (TypeError, ValueError):
                        raise HTTPException(
                            status_code=400, detail=f"{champ} doit être un nombre"
                        )
            config["salaire"] = module_config.fusionner(config.get("salaire", {}), valeur)
        elif cle in sections_autorisees and isinstance(valeur, dict):
            config[cle] = module_config.fusionner(config[cle], valeur)
    # La section « api » n'est JAMAIS réécrite depuis les valeurs résolues
    # (.env / variables d'environnement) : on relit ce qui figure sur disque,
    # pour qu'une sauvegarde du dashboard ne copie pas des secrets hors du .env.
    config["api"] = module_config.section_api_disque()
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
        "rayon_km": float(rayon) if rayon is not None else _rayon_depuis_config(config),
        "teletravail": bool(teletravail) if teletravail is not None else bool(config.get("teletravail", True)),
        "categorie": categorie,
        "statut": statut,
        "masquer_refusees": bool(masquer_refusees),
    }


def _rayon_depuis_config(config: dict) -> float:
    """Lit centre.rayon_km en tolérant une valeur absente, nulle ou invalide.

    `dict.get("rayon_km", 20)` ne renvoie le défaut que si la clé est ABSENTE :
    un `rayon_km: null` en config ferait planter `float(None)` (HTTP 500).
    """
    try:
        valeur = float(config.get("centre", {}).get("rayon_km"))
    except (TypeError, ValueError):
        return 20.0
    return valeur if valeur > 0 else 20.0


def _est_nouvelle(premier_vue, derniere_consultation: str, instant_consultation) -> bool:
    """True si l'offre a été détectée après la dernière consultation du tableau de bord.

    Comparaison d'instants parsés (robuste au passage heure d'été/hiver, où la
    comparaison lexicographique de chaînes ISO échoue) ; repli sur la comparaison
    de chaînes si un horodatage est illisible.
    """
    if not premier_vue:
        return False
    if instant_consultation is not None:
        instant_vue = instant_iso(premier_vue)
        if instant_vue is not None:
            return instant_vue > instant_consultation
    return premier_vue > derniere_consultation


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
    instant_consultation = instant_iso(derniere_consultation)
    for offre in lignes:
        offre["nouvelle"] = _est_nouvelle(
            offre.get("premier_vue"), derniere_consultation, instant_consultation
        )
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
    """Synchronisation manuelle (bouton du dashboard). Une seule à la fois :
    la réservation est atomique, un double-clic ne met pas une seconde synchro
    en file d'attente (chaque synchro complète consomme le quota API)."""
    if synchroniseur.lancer_arriere_plan():
        return {"demarree": True}
    return {"demarree": False, "message": "Une synchronisation est déjà en cours."}


@app.post("/api/consultation")
def marquer_consultation():
    """Le frontend appelle cette route au chargement de la page :
    les offres vues depuis sont alors « consultées » (plus de badge NOUVEAU)."""
    return {"derniere_consultation": base_donnees.marquer_consultation()}


# ------------------------------------------------------------------- export
def _securiser_cellule_csv(valeur) -> str:
    """Neutralise une cellule commençant par =, +, - ou @ (injection de formules Excel).

    Les champs texte libre (notes) sont le risque : « =1+1 » ou « =cmd|... »
    seraient exécutés par Excel à l'ouverture de l'export. Le préfixe « ' »
    force Excel à traiter la cellule comme du texte.
    """
    texte = "" if valeur is None else str(valeur)
    if texte[:1] in ("=", "+", "-", "@"):
        return "'" + texte
    return texte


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
        # L'en-tête est émis MÊME si la sélection ne donne aucun résultat
        # (sinon le fichier téléchargé est totalement vide).
        yield tampon.getvalue()
        tampon.seek(0)
        tampon.truncate(0)
        for offre in lignes:
            exporteur.writerow([_securiser_cellule_csv(offre.get(c)) for c in colonnes])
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