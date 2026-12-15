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

# Expressions non ambiguës détectant le télétravail (simple sous-chaîne).
MOTS_TELETRAVAIL = [
    "télétravail", "teletravail", "full remote", "remote", "home office",
    "home-office", "télétravailler", "travail à domicile",
]

# Mot ambigu exigeant une limite de mots : « visio » matche « visio », « visioconférence »
# mais JAMAIS « vision », « division », « télévisions ».
_MOTIF_VISIO = re.compile(r"\bvisio(?!n)", re.UNICODE)

# Facteurs de conversion vers un revenu BRUT ANNUEL selon la période.
_FACTEUR_ANNUEL = {"M": 12, "H": 1820.0, "J": 260.0, "S": 52.0}

# Montant écrit dans un libellé : chiffres avec séparateurs français (espace
# normale, espace insécable fine, point, virgule) et multiplicateur « k »
# optionnel. Exemples : « 42 000 », « 2.500 », « 15,5 », « 36K », « 2,5k ».
_REGEX_MONTANT = re.compile(r"(\d+(?:[.,\s\u202f\u00a0]\d+)*)\s*([kK])?", re.UNICODE)

# « an »/« ans »/« annuel » en mot ENTIER : évite les faux positifs comme
# « chantier », « standard », « instance » qui contiennent « an ».
_MOTIF_AN = re.compile(r"\b(?:an[s]?|annuel(?:le)?s?)\b", re.UNICODE)

# Heure abrégée après un montant : « 15 €/h », « 15,5 € /h », « 20h ». Ne matche
# pas « H/F » (pas de chiffre avant) ni « heure »/« horaire » (déjà gérés).
_MOTIF_H = re.compile(r"\d\s*(?:€\s*)?/?\s*h\b", re.UNICODE)


def _convertir_montant(brut: str):
    """Convertit un montant écrit en float ; None si illisible.

    Séparateurs français :
      - espaces (normale, insécable fine, insécable) : toujours des
        séparateurs de milliers (« 42 000 » -> 42000) ;
      - point ou virgule : décIMAL si suivi d'exactement 1 à 2 chiffres
        (« 15,5 » -> 15.5, « 15.5 » -> 15.5), séparateur de milliers
        sinon (« 2.500 » -> 2500, « 2,500 » -> 2500).
    """
    texte = re.sub(r"[\s\u202f\u00a0]", "", str(brut))
    # Le motif CONSOMME le séparateur et les chiffres qui suivent (groupe 1) :
    # la remplacement doit donc les réinjecter après le point décimal.
    texte = re.sub(
        r"[.,](\d*)",
        lambda m: ("." if len(m.group(1)) <= 2 else "") + m.group(1),
        texte,
    )
    try:
        return float(texte)
    except ValueError:
        return None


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
    if any(mot in combine for mot in _MOTS_TELETRAVAIL_NORMALISES):
        return True
    return bool(_MOTIF_VISIO.search(combine))


# Les entrées de MOTS_TELETRAVAIL sont comparées à un texte SANS accents :
# on les normalise une fois pour toutes (« travail à domicile » matcherait
# sinon jamais « travail a domicile » dans le texte normalisé).
_MOTS_TELETRAVAIL_NORMALISES = [normaliser_texte(m) for m in MOTS_TELETRAVAIL]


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
                # Multiplicateur « k » présent dans le libellé mais absent de la
                # valeur : « 2,5 » + « 2,5 k € /mois » -> 2500 (et « 42 » +
                # « 42 K à 48 K € /an » -> 42000).
                if numeric < 1000 and re.search(r"\d\s*k\b", texte):
                    numeric *= 1000
                if "/an" in texte or _MOTIF_AN.search(texte):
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
    montants = []
    for brut, kilo in _REGEX_MONTANT.findall(texte):
        nombre = _convertir_montant(brut)
        if nombre is None:
            continue
        if kilo:
            nombre *= 1000
        if 5 <= nombre <= 200000:  # couvre 15,5 €/h comme 150 K €/an
            montants.append(nombre)
    if not montants:
        return resultat

    # Détection de la période depuis le libellé (« /an », « annuel », « /mois », « mensuel »...).
    if "heure" in texte or "horaire" in texte or _MOTIF_H.search(texte):
        facteur = _FACTEUR_ANNUEL["H"]
    elif "jour" in texte or "journalier" in texte:
        facteur = _FACTEUR_ANNUEL["J"]
    elif "mois" in texte or "mensuel" in texte:
        facteur = 12.0
    elif _MOTIF_AN.search(texte) or "/an" in texte:  # "/an", "par an", "annuel"...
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


# Règles de féminisation des intitulés de postes français :
# suffixe masculin -> formes féminines générées. Un mot-clé peut matcher
# plusieurs règles ; les suffixes les plus longs sont testés en premier.
_REGLES_FEMININES = [
    ("ateur", ("atrice",)),      # intégrateur -> intégratrice, formateur -> formatrice
    ("teur", ("trice",)),        # auditeur -> auditrice, facteur -> factrice
    ("seur", ("seuse",)),        # chercheur -> chercheuse
    ("leur", ("leuse",)),        # contrôleur -> contrôleuse
    ("eur", ("rice", "euse")),   # directeur -> directrice, chômeur -> chômeuse
]

# Cache des expressions régulières compilées par mot-clé (la config change rarement).
_MOTIFS_MOTS_CLES: dict = {}


def _motif_mot_cle(mot_cle: str) -> "re.Pattern":
    """Compile le motif d'un mot-clé : base + féminins + suffixes féminin/pluriel.

    « Directeur » matche alors aussi « Directrice », « Directeurs », « Directrice », etc.
    Les accents sont déjà neutralisés par normaliser_texte (« Gérant » matche « gerante »).
    """
    normalise = normaliser_texte(mot_cle).strip()
    existant = _MOTIFS_MOTS_CLES.get(normalise)
    if existant is not None:
        return existant

    variantes = {normalise}
    for suffixe, feminins in _REGLES_FEMININES:
        if normalise.endswith(suffixe) and len(normalise) > len(suffixe):
            racine = normalise[: -len(suffixe)]
            variantes.update(racine + forme for forme in feminins)

    # Suffixes optionnels : « e » (féminin : gérant->gérante, assistant->assistante,
    # infirmier->infirmière…) et « s »/« es » (pluriel).
    # Tri par longueur décroissante : les variantes les plus longues gagnent.
    alternance = "|".join(
        re.escape(variante) + r"(?:e|es|s)?"
        for variante in sorted(variantes, key=len, reverse=True)
    )
    # Limites de mots OBLIGATOIRES : sans elles, un mot-clé court comme « IA »
    # matcherait à l'intérieur de mots plus longs (« Mia », « Initialisation »…).
    motif = re.compile(rf"\b(?:{alternance})\b", re.UNICODE)
    _MOTIFS_MOTS_CLES[normalise] = motif
    return motif


def correspond_aux_postes(offre: dict, mots_cles: list) -> bool:
    """Logique OU : l'offre doit contenir AU MOINS UN mot-clé (toutes variantes :
    féminin, pluriel, accent) dans titre/description."""
    combine = normaliser_texte(
        f"{offre.get('titre', '')} {offre.get('description', '')}"
    )
    return any(
        _motif_mot_cle(mot_cle).search(combine)
        for mot_cle in mots_cles if str(mot_cle).strip()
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
        # (Choix volontaire : une offre SANS coordonnées est conservée même si
        # elle pourrait être hors rayon — la distance est inconnue, mieux vaut
        # l'afficher « distance n/d » que la masquer silencieusement.)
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