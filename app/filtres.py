# -*- coding: utf-8 -*-
"""
JobHub — Moteur de filtrage
===========================

Contient TOUTE la logique métier de filtrage, sans toucher aux connecteurs :
  - mots-clés postes (logique OU : au moins un mot-clé présent) ;
  - géolocalisation (distance haversine autour du centre paramétrable) ;
  - télétravail (détection par mots du titre/description) ;
  - salaire : règles strictes
        * salaire affiché et inférieur aux DEUX seuils  -> EXCLU
        * salaire affiché et conforme                    -> catégorie « ok »
        * aucun salaire affiché / non parsable           -> catégorie « a_verifier »

Les seuils et mots-clés viennent de config.json (modifiables à chaud).
"""

import math
import re
import unicodedata

# Mots détectant une offre en télétravail / visio.
MOTS_TELETRAVAIL = [
    "télétravail", "teletravail", "full remote", "remote", "home office",
    "home-office", "télétravailler", "travail à domicile", "visio",
]

# Facteurs de conversion vers un revenu BRUT ANNUEL selon la période.
_FACTEUR_ANNUEL = {"M": 12, "H": 1820.0, "J": 260.0, "S": 52.0}

_REGEX_NOMBRE = re.compile(r"(\d[\d\s\u202f.]*)\s*([kK])?", re.UNICODE)


def normaliser_texte(texte: str) -> str:
    """Minuscules + sans accents, pour des comparaisons robustes."""
    if not texte:
        return ""
    texte = unicodedata.normalize("NFD", str(texte))
    texte = "".join(caractere for caractere in texte if unicodedata.category(caractere)[0] != "M")
    return texte.lower()


def detecter_teletravail(*textes) -> bool:
    """Vrai si l'un des textes mentionne le télétravail / la visio."""
    combine = normaliser_texte(" ".join(str(t) for t in textes if t))
    return any(mot in combine for mot in MOTS_TELETRAVAIL)


def distance_haversine(lat1, lon1, lat2, lon2):
    """Distance en kilomètres entre deux coordonnées GPS (formule haversine)."""
    if None in (lat1, lon1, lat2, lon2):
        return None
    rayon_terre = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = (math.sin(delta_phi / 2) ** 2
         + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2)
    return round(2 * rayon_terre * math.asin(math.sqrt(a)), 1)


def analyser_salaire(salaire) -> dict:
    """Extrait des informations comparables d'un objet salaire France Travail.

    Retourne {affiche, libelle, min_an, max_an} en brut annuel. `min_an`/`max_an`
    valent None quand le revenu ne peut pas être converti en brut annuel exploitable.
    """
    resultat = {"affiche": False, "libelle": "", "min_an": None, "max_an": None}
    if not salaire:
        return resultat

    if isinstance(salaire, str):
        salaire = {"libelle": salaire}
    elif not isinstance(salaire, dict):
        return resultat

    libelle = str(salaire.get("libelle") or salaire.get("commentaire") or "").strip()
    valeur = salaire.get("valeur")
    periode = str(salaire.get("periode") or "").strip().upper()

    texte = normaliser_texte(libelle)
    if libelle or valeur is not None:
        resultat["affiche"] = True
    resultat["libelle"] = libelle

    # Valeur chiffrée directe fournie par l'API.
    if valeur is not None:
        try:
            numeric = float(str(valeur).replace(",", "."))
            facteur = _FACTEUR_ANNUEL.get(periode)
            if periode == "U":  # période inconnue : deviner depuis le libellé
                if "/an" in texte or "an" in texte:
                    facteur = 1.0
                else:
                    facteur = 12.0
            if facteur:
                resultat["min_an"] = resultat["max_an"] = int(round(numeric * facteur))
                return resultat
        except (TypeError, ValueError):
            pass

    # Sinon : analyse du libellé (« 30 K à 36 K € /an », « 2 500 € brut/mois »...).
    if not texte:
        return resultat
    nombres = _REGEX_NOMBRE.findall(texte)
    montants = []
    for brut, kilo in nombres:
        try:
            nombre = float(brut.replace(" ", "").replace("\u202f", "").replace(".", ""))
        except ValueError:
            continue
        if kilo:
            nombre *= 1000
        if 5 <= nombre <= 200000:  # couvre 15 €/h comme 150 K €/an
            montants.append(nombre)
    if not montants:
        return resultat

    # Détection de la période depuis le libellé (« /an », « annuel », « /mois », « mensuel »...).
    if "heure" in texte or "horaire" in texte:
        facteur = _FACTEUR_ANNUEL["H"]
    elif "jour" in texte or "journalier" in texte:
        facteur = _FACTEUR_ANNUEL["J"]
    elif "mois" in texte or "mensuel" in texte:
        facteur = 12.0
    elif "an" in texte or "annuel" in texte:  # "/an", "par an", "annuel"...
        facteur = 1.0
    elif periode in _FACTEUR_ANNUEL:
        facteur = _FACTEUR_ANNUEL[periode]
    else:
        return resultat  # période inconnue -> « à vérifier » plutôt que risquer une erreur

    # On compare la borne HAUTE du domaine : une offre « 30 K à 36 K €/an »
    # peut atteindre le seuil, elle n'est donc pas exclue.
    montant_min = min(montants)
    montant_max = max(montants)
    resultat["min_an"] = int(montant_min * facteur)
    resultat["max_an"] = int(montant_max * facteur)
    return resultat


def categoriser_salaire(analyse: dict, seuil_mois: float, seuil_an: float) -> str:
    """Applique la règle stricte : 'ok', 'a_verifier' ou 'exclu'."""
    if not analyse["affiche"]:
        return "a_verifier"  # aucun salaire affiché -> jamais exclu, mais séparé
    max_an = analyse.get("max_an") or analyse["min_an"]
    if max_an is None:
        return "a_verifier"  # salaire affiché mais illisible -> prudence
    max_mois = max_an / 12.0
    # Exclue uniquement si MÊME la borne haute du salaire affiché est
    # sous les DEUX seuils (ex. « 24 K €/an » ou « 2 400 €/mois »).
    if max_an < seuil_an and max_mois < seuil_mois:
        return "exclu"
    return "ok"


def correspond_aux_postes(offre: dict, mots_cles: list) -> bool:
    """Logique OU : l'offre doit contenir AU MOINS UN mot-clé dans titre/description."""
    combine = normaliser_texte(
        f"{offre.get('titre', '')} {offre.get('description', '')}"
    )
    return any(
        normaliser_texte(mot_cle) in combine for mot_cle in mots_cles if str(mot_cle).strip()
    )


def filtrer_offres(lignes: list, criteres: dict, centre: dict) -> list:
    """Filtre des offres déjà en base selon les critères courants du dashboard.

    `criteres` : mots_cles (liste), q (texte libre), rayon_km, teletravail (bool),
                 categorie ('toutes'|'ok'|'a_verifier'), statut, masquer_refusees.
    `centre`   : section "centre" de config.json (lat, lon pour les distances).
    Retourne la liste triée : plus récentes d'abord.
    """
    mots_cles = [m for m in (criteres.get("mots_cles") or []) if str(m).strip()]
    texte_libre = normaliser_texte(criteres.get("q") or "")
    rayon = criteres.get("rayon_km")
    inclure_teletravail = bool(criteres.get("teletravail", True))
    categorie = criteres.get("categorie") or "toutes"
    statut = criteres.get("statut")
    masquer_refusees = bool(criteres.get("masquer_refusees"))

    resultat = []
    for offre in lignes:
        # Les offres sous les seuils de salaire ne remontent jamais.
        if offre.get("categorie") == "exclu":
            continue
        # Suivi des candidatures : statut et refus.
        if statut and offre.get("statut") != statut:
            continue
        if masquer_refusees and offre.get("statut") == "Refusée":
            continue
        # Catégorie affichée (ok / a_verifier).
        if categorie in ("ok", "a_verifier") and offre.get("categorie") != categorie:
            continue

        # Distance depuis le centre paramétrable (Mazan par défaut).
        distance = distance_haversine(
            centre.get("latitude"), centre.get("longitude"),
            offre.get("latitude"), offre.get("longitude"),
        )
        offre["distance_km"] = distance

        # Télétravail : toujours accepté si l'option est activée, même hors rayon.
        est_teletravail = bool(offre.get("teletravail"))
        if est_teletravail and inclure_teletravail:
            pass  # conservée
        elif rayon is not None and distance is not None and distance > float(rayon):
            continue  # hors rayon et pas de télétravail accepté

        # Mots-clés postes (OU).
        if mots_cles and not correspond_aux_postes(offre, mots_cles):
            continue

        # Recherche libre (titre, entreprise, ville, description).
        if texte_libre:
            combine = normaliser_texte(
                " ".join(str(offre.get(c) or "") for c in
                         ("titre", "entreprise", "ville", "description"))
            )
            if texte_libre not in combine:
                continue

        resultat.append(offre)

    # Tri : plus récentes d'abord (date_creation ISO, sinon premier_vue).
    resultat.sort(key=lambda o: (o.get("date_creation") or o.get("premier_vue") or ""), reverse=True)
    return resultat