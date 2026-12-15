/* ============================================================
   JobHub — logique du tableau de bord (vanilla JS, sans build)
   ------------------------------------------------------------
   - Rafraîchissement automatique (polling discret toutes les 15 s
     pour l'état, rechargement des offres à chaque synchro serveur)
   - Filtres à chaud (mots-clés, rayon, télétravail, catégorie,
     recherche libre) persistés dans config.json via PUT /api/config
   - Panneau latéral : fiche complète + suivi de candidature
   - Notifications navigateur + son à l'arrivée de nouvelles offres
   ============================================================ */

"use strict";

/* ------------------------------ état global ------------------------------ */
const etatApp = {
  config: null,
  etat: null,
  offres: [],            // offres de la vue « Offres »
  offresSuivi: [],       // offres de la vue « Suivi »
  vueActive: "offres",
  idsNotifies: new Set(), // ids déjà notifiés (pas de notification en double)
  minuterieCompte: null,
  minuterieSondage: null,
  derniereSynchroVue: "",
  offreOuverte: null,
};

/* ------------------------------ utilitaires ------------------------------ */
const $ = (selecteur) => document.querySelector(selecteur);

async function api(chemin, options = {}) {
  const reponse = await fetch(chemin, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!reponse.ok) {
    const corps = await reponse.json().catch(() => ({}));
    throw new Error(corps.detail || `Erreur HTTP ${reponse.status}`);
  }
  return reponse.json();
}

function echapperHtml(texte) {
  const div = document.createElement("div");
  div.textContent = texte == null ? "" : String(texte);
  return div.innerHTML;
}

/**
 * N'accepte que les URL http(s) absolues. Les données viennent de l'API
 * France Travail : une valeur corrompue ou malveillante (« javascript:… »)
 * ne doit jamais devenir un lien cliquable (sécurité côté client).
 */
function urlSur(url) {
  try {
    const u = new URL(String(url || ""), window.location.origin);
    return (u.protocol === "https:" || u.protocol === "http:") ? u.href : "";
  } catch {
    return "";
  }
}

function formaterDateHeure(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (isNaN(date)) return iso;
  return date.toLocaleString("fr-FR", {
    day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit",
  });
}

/* Statuts connus : liste de confiance utilisée pour filtrer toute valeur
   provenant du serveur avant de l'utiliser en classe CSS (défense en
   profondeur : une donnée corrompue ne peut pas injecter de classe arbitraire). */
const STATUTS_CONnus = ["Nouvelle", "Sauvegardée", "Postulée", "Entretien", "Refusée"];

/**
 * Traduit une erreur technique en message compréhensible pour un humain.
 * Les erreurs brutes (« Failed to fetch », « HTTP 500 ») ne veulent rien dire
 * pour l'utilisateur : on propose plutôt la cause probable et l'action à faire.
 */
function messageErreurLisible(erreur) {
  const brut = String((erreur && erreur.message) || "");
  if (/failed to fetch|networkerror|load failed|err_connection/i.test(brut)) {
    return "Serveur JobHub injoignable. Vérifiez qu'il est démarré (double-clic sur DEMARRER.bat), puis réessayez.";
  }
  if (/HTTP 5\d\d/.test(brut)) {
    return "Le serveur local a rencontré une erreur interne. Réessayez dans un instant ; si le problème persiste, consultez serveur.log.";
  }
  if (/HTTP 4\d\d/.test(brut)) {
    return `Requête refusée par le serveur (${brut}). Vérifiez les critères choisis, puis réessayez.`;
  }
  return brut || "Erreur inconnue.";
}

/**
 * Affiche un bloc d'erreur avec une action « Réessayer » (rôle alert pour les
 * lecteurs d'écran). Remplace le simple texte « Erreur de chargement : … ».
 */
function afficherErreurListe(conteneur, erreur, reessayer) {
  conteneur.setAttribute("aria-busy", "false");
  conteneur.innerHTML = "";
  const bloc = document.createElement("div");
  bloc.className = "etat-erreur";
  bloc.setAttribute("role", "alert");
  const paragraphe = document.createElement("p");
  paragraphe.textContent = `⚠ ${messageErreurLisible(erreur)}`;
  const bouton = document.createElement("button");
  bouton.type = "button";
  bouton.className = "bouton";
  bouton.textContent = "⟳ Réessayer";
  bouton.addEventListener("click", () => { reessayer().catch(() => { /* erreur déjà affichée */ }); });
  bloc.append(paragraphe, bouton);
  conteneur.appendChild(bloc);
}

/** Met à jour l'intitulé de la bascule de notifications (texte + icône). */
function majLibelleNotifications(actif) {
  $("#libelle-notifications").textContent = actif ? "Notifications ON" : "Notifications OFF";
  const icone = $("#icone-notifications");
  if (icone) icone.textContent = actif ? "🔔" : "🔕";
}

function afficherToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.remove("cache");
  clearTimeout(toast._minuterie);
  toast._minuterie = setTimeout(() => toast.classList.add("cache"), 2200);
}

async function copier(texte, message) {
  try {
    await navigator.clipboard.writeText(texte);
  } catch {
    // Solution de repli si le presse-papiers est refusé (contexte non sécurisé)
    const zone = document.createElement("textarea");
    zone.value = texte;
    document.body.appendChild(zone);
    zone.select();
    document.execCommand("copy");
    zone.remove();
  }
  afficherToast(message || "Copié !");
}

/* ------------------------------ notifications ------------------------------ */
function notificationsActives() {
  return Boolean(state_interface_notifications());
}
function state_interface_notifications() {
  return etatApp.config && etatApp.config.interface && etatApp.config.interface.notifications;
}

async function demanderPermissionNotification() {
  if (!("Notification" in window)) return;
  if (Notification.permission === "default" && notificationsActives()) {
    await Notification.requestPermission();
  }
}

// Petit bip généré avec WebAudio (aucun fichier son nécessaire).
function jouerSon() {
  if (!etatApp.config || !etatApp.config.interface || !etatApp.config.interface.son) return;
  try {
    const contexte = new (window.AudioContext || window.webkitAudioContext)();
    const maintenant = contexte.currentTime;
    [880, 1320].forEach((frequence, index) => {
      const oscillateur = contexte.createOscillator();
      const gain = contexte.createGain();
      oscillateur.frequency.value = frequence;
      oscillateur.type = "sine";
      gain.gain.setValueAtTime(0.0001, maintenant + index * 0.18);
      gain.gain.exponentialRampToValueAtTime(0.12, maintenant + index * 0.18 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, maintenant + index * 0.18 + 0.16);
      oscillateur.connect(gain).connect(contexte.destination);
      oscillateur.start(maintenant + index * 0.18);
      oscillateur.stop(maintenant + index * 0.18 + 0.2);
    });
  } catch { /* son non disponible : silencieux */ }
}

function notifierNouvellesOffres(nouvelles) {
  if (!notificationsActives()) return;
  jouerSon();
  if ("Notification" in window && Notification.permission === "granted") {
    const titre = nouvelles.length === 1
      ? "JobHub : 1 nouvelle offre !"
      : `JobHub : ${nouvelles.length} nouvelles offres !`;
    const notification = new Notification(titre, {
      body: nouvelles.map((o) => o.titre).slice(0, 3).join("\n"),
      tag: "jobhub-nouvelles",
    });
    notification.onclick = () => { window.focus(); notification.close(); };
  }
}

/* ------------------------------ paramètres d'URL ------------------------------ */
function parametresFiltresOffres() {
  const params = new URLSearchParams();
  const cases = document.querySelectorAll("#cases-mots-cles input:checked");
  const mots = Array.from(cases).map((c) => c.value);
  if (mots.length) params.set("mots", mots.join(","));
  const rayon = $("#filtre-rayon").value;
  if (rayon) params.set("rayon", rayon);
  params.set("teletravail", $("#filtre-teletravail").checked);
  const categorie = $("#filtre-categorie").value;
  if (categorie && categorie !== "toutes") params.set("categorie", categorie);
  const recherche = $("#filtre-recherche").value.trim();
  if (recherche) params.set("q", recherche);
  return params;
}

function parametresFiltresSuivi() {
  const params = new URLSearchParams();
  const cases = document.querySelectorAll("#cases-mots-cles input:checked");
  const mots = Array.from(cases).map((c) => c.value);
  if (mots.length) params.set("mots", mots.join(","));
  params.set("teletravail", $("#filtre-teletravail").checked);
  if ($("#filtre-masquer-refusees").checked) params.set("masquer_refusees", "true");
  const statutActif = document.querySelector(".pastille-statut.active");
  if (statutActif && statutActif.dataset.statut !== "tous") params.set("statut", statutActif.dataset.statut);
  return params;
}

/* ------------------------------ rendu : filtres ------------------------------ */
function rendreCasesMotsCles(config) {
  const conteneur = $("#cases-mots-cles");
  conteneur.innerHTML = "";
  (config.mots_cles || []).forEach((mot) => {
    const label = document.createElement("label");
    label.className = "case";
    const entree = document.createElement("input");
    entree.type = "checkbox";
    entree.value = mot;
    entree.checked = true;
    label.appendChild(entree);
    label.appendChild(document.createTextNode(mot));
    entree.addEventListener("change", async () => {
      // Garde-fou : au moins un mot-clé doit rester actif (sinon la config
      // garderait tous les mots-clés alors que l'UI montrerait tout décoché).
      const restants = document.querySelectorAll("#cases-mots-cles input:checked");
      if (!entree.checked && restants.length === 0) {
        entree.checked = true;
        afficherToast("Au moins un mot-clé doit rester actif");
        return;
      }
      label.classList.toggle("active", entree.checked);
      await persisterEtRecharger();
    });
    if (entree.checked) label.classList.add("active");
    conteneur.appendChild(label);
  });
}

function rendrePastillesStatuts(compte) {
  const conteneur = $("#filtres-statuts");
  const statuts = ["Nouvelle", "Sauvegardée", "Postulée", "Entretien", "Refusée"];
  conteneur.innerHTML = "";
  const creer = (libelle, valeur, actif) => {
    const bouton = document.createElement("button");
    bouton.type = "button";
    bouton.className = "pastille-statut" + (actif ? " active" : "");
    bouton.setAttribute("aria-pressed", actif ? "true" : "false");
    bouton.dataset.statut = valeur;
    bouton.textContent = `${libelle} (${compte ? compte[valeur] || 0 : 0})`;
    bouton.addEventListener("click", async () => {
      conteneur.querySelectorAll(".pastille-statut").forEach((p) => {
        p.classList.remove("active");
        p.setAttribute("aria-pressed", "false");
      });
      bouton.classList.add("active");
      bouton.setAttribute("aria-pressed", "true");
      // Le filtre par statut ne concerne que la vue « Suivi ».
      try {
        await chargerSuivi();
      } catch (erreur) {
        afficherToast(`Erreur : ${erreur.message}`);
      }
    });
    conteneur.appendChild(bouton);
  };
  const actif = document.querySelector(".pastille-statut.active");
  const valeurActive = actif ? actif.dataset.statut : "tous";
  creer("Toutes", "tous", valeurActive === "tous");
  statuts.forEach((s) => creer(s, s, valeurActive === s));
}

/* ------------------------------ rendu : offres ------------------------------ */
function carteOffre(offre, avecStatut) {
  const carte = document.createElement("article");
  carte.className = "carte" + (offre.nouvelle ? " nouvelle" : "");
  const distance = offre.distance_km != null ? `~${offre.distance_km} km` : "distance n/d";
  const salaire = offre.salaire_libelle
    ? echapperHtml(offre.salaire_libelle)
    : '<span class="badge badge-verifier">salaire à vérifier</span>';
  // Le statut n'est utilisé que s'il appartient à la liste connue (valeur
  // injectée dans une classe CSS : jamais de donnée libre ici).
  const statutConnu = STATUTS_CONnus.includes(offre.statut) ? offre.statut : "";
  const badges = [
    offre.nouvelle ? '<span class="badge badge-nouveau">NOUVEAU</span>' : "",
    offre.categorie === "a_verifier" ? '<span class="badge badge-verifier">À vérifier</span>' : "",
    offre.categorie === "ok" ? '<span class="badge badge-ok">Salaire OK</span>' : "",
    offre.teletravail ? '<span class="badge badge-teletravail">Télétravail</span>' : "",
    avecStatut && statutConnu ? `<span class="statut statut-${statutConnu}">${echapperHtml(statutConnu)}</span>` : "",
  ].join(" ");

  // Accessibilité clavier : la carte (div non nativement activable) devient
  // focusable et s'ouvre avec Entrée / Espace, comme un bouton.
  carte.tabIndex = 0;
  carte.setAttribute("role", "button");
  carte.setAttribute("aria-label", `Ouvrir la fiche : ${offre.titre || "offre"}`);
  carte.addEventListener("keydown", (evenement) => {
    if (evenement.key === "Enter" || evenement.key === " ") {
      evenement.preventDefault();
      ouvrirPanneau(offre.id);
    }
  });

  carte.innerHTML = `
    <div>
      <div class="carte-titre">${echapperHtml(offre.titre)} ${badges}</div>
      <div class="carte-meta">
        <span>🏢 ${echapperHtml(offre.entreprise || "Entreprise non précisée")}</span>
        <span>📍 ${echapperHtml([offre.ville, offre.code_postal].filter(Boolean).join(" "))} (${distance})</span>
        <span>📅 ${formaterDateHeure(offre.date_creation)}</span>
        <span>💶 ${salaire}</span>
      </div>
      <div class="carte-meta">
        <span>📄 ${echapperHtml(offre.type_contrat || "contrat n/d")}</span>
        <span>⏱ ${echapperHtml(offre.temps_travail || "temps n/d")}</span>
        <span class="badge badge-source">${echapperHtml(offre.source)}</span>
      </div>
    </div>
    <div class="carte-colonne-droite">
      <span class="texte-doux">ID : ${echapperHtml(offre.id)}</span>
    </div>`;
  carte.addEventListener("click", () => ouvrirPanneau(offre.id));
  return carte;
}

function rendreListe(conteneur, offres, avecStatut, messageVide) {
  conteneur.innerHTML = "";
  if (!offres.length) {
    conteneur.innerHTML = `<div class="vide">${messageVide}</div>`;
    return;
  }
  offres.forEach((offre) => conteneur.appendChild(carteOffre(offre, avecStatut)));
}

/* ------------------------------ panneau latéral ------------------------------ */
async function ouvrirPanneau(id) {
  const offre = await api(`/api/offres/${encodeURIComponent(id)}`);
  etatApp.offreOuverte = offre;
  const panneau = $("#panneau-lateral");
  const contenu = $("#panneau-contenu");
  const statuts = ["Nouvelle", "Sauvegardée", "Postulée", "Entretien", "Refusée"];
  // Mémorise l'élément focusé pour pouvoir y revenir à la fermeture.
  if (panneau.classList.contains("cache")) {
    etatApp.focusAvantPanneau = document.activeElement;
  }

  contenu.innerHTML = `
    <h2>${echapperHtml(offre.titre)}</h2>
    <div>
      ${offre.nouvelle ? "" : ""}
      ${offre.categorie === "a_verifier" ? '<span class="badge badge-verifier">Salaire à vérifier</span>' : '<span class="badge badge-ok">Salaire OK</span>'}
      ${offre.teletravail ? ' <span class="badge badge-teletravail">Télétravail</span>' : ""}
    </div>
    <div class="panneau-section">
      <div class="ligne-meta">🏢 <b>Entreprise :</b> ${echapperHtml(offre.entreprise || "—")}</div>
      <div class="ligne-meta">📍 <b>Lieu :</b> ${echapperHtml([offre.ville, offre.code_postal].filter(Boolean).join(" ") || "—")}${offre.distance_km != null ? ` (~${offre.distance_km} km)` : ""}</div>
      <div class="ligne-meta">📅 <b>Publiée le :</b> ${formaterDateHeure(offre.date_creation)}</div>
      <div class="ligne-meta">💶 <b>Salaire :</b> ${offre.salaire_libelle ? echapperHtml(offre.salaire_libelle) : "non affiché — à vérifier"}</div>
      <div class="ligne-meta">📄 <b>Contrat :</b> ${echapperHtml(offre.type_contrat || "—")}</div>
      <div class="ligne-meta">⏱ <b>Temps de travail :</b> ${echapperHtml(offre.temps_travail || "—")}</div>
      <div class="ligne-meta">🔢 <b>ID offre :</b> ${echapperHtml(offre.id)}</div>
      <div class="ligne-meta">📡 <b>Source :</b> ${echapperHtml(offre.source)}</div>
      ${offre.contact ? `<div class="ligne-meta">📞 <b>Contact :</b> ${echapperHtml(offre.contact)}</div>` : ""}
    </div>
    <div class="panneau-section">
      <div class="titre-section">Description intégrale</div>
      <div class="description-offre">${echapperHtml(offre.description || "Aucune description fournie.")}</div>
    </div>
    <div class="panneau-section">
      <div class="titre-section">Actions</div>
      <div class="actions">
        <a class="bouton principal" id="lien-annonce" href="${echapperHtml(urlSur(offre.url) || "#")}" target="_blank" rel="noopener noreferrer">🔗 Ouvrir l'annonce</a>
        <button class="bouton" id="copier-lien">Copier le lien</button>
        <button class="bouton" id="copier-id">Copier l'ID</button>
      </div>
    </div>
    <div class="panneau-section">
      <div class="titre-section">Suivi de candidature</div>
      <div class="boutons-statut">
        ${statuts.map((s) => `<button class="bouton-statut ${offre.statut === s ? "choisi" : ""} statut-texte-${echapperHtml(s)}" data-statut="${s}">${s}</button>`).join("")}
      </div>
      <label class="titre-section titre-section-espace" for="zone-notes">Notes (contact, relance…)</label>
      <textarea class="zone-notes" id="zone-notes" placeholder="Ex. : contact Jean Dupont 06 …, relance prévue le …">${echapperHtml(offre.notes)}</textarea>
      <div class="actions">
        <button class="bouton principal" id="enregistrer-notes">💾 Enregistrer les notes</button>
      </div>
    </div>`;

  panneau.classList.remove("cache");
  // Le lien externe n'est proposé que si l'URL est http(s) valide.
  const lienAnnonce = contenu.querySelector("a#lien-annonce");
  if (lienAnnonce && !urlSur(lienAnnonce.href)) lienAnnonce.remove();
  // Focus dans le panneau (dialogue) + piège de tabulation léger.
  $("#fermer-panneau").focus();

  const boutonsStatut = Array.from(contenu.querySelectorAll(".bouton-statut"));
  boutonsStatut.forEach((bouton) => {
    bouton.setAttribute("aria-pressed", bouton.classList.contains("choisi") ? "true" : "false");
    bouton.addEventListener("click", async () => {
      // Désactive tous les boutons de statut pendant la requête : pas de
      // double-clic ni de statut incohérent si la requête est lente.
      boutonsStatut.forEach((b) => { b.disabled = true; });
      try {
        await api(`/api/offres/${encodeURIComponent(offre.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ statut: bouton.dataset.statut }),
        });
        afficherToast(`Statut : ${bouton.dataset.statut}`);
        await rafraichirTout();
        ouvrirPanneau(offre.id); // réaffiche le panneau à jour
      } catch (erreur) {
        afficherToast(`Erreur : ${messageErreurLisible(erreur)}`);
        boutonsStatut.forEach((b) => { b.disabled = false; });
      }
    });
  });

  $("#copier-lien").addEventListener("click", () => copier(urlSur(offre.url), "Lien copié !"));
  $("#copier-id").addEventListener("click", () => copier(offre.id, "ID copié !"));
  const boutonNotes = $("#enregistrer-notes");
  boutonNotes.addEventListener("click", async () => {
    // État de chargement visible + anti double-enregistrement.
    boutonNotes.disabled = true;
    boutonNotes.setAttribute("aria-busy", "true");
    const libelleInitial = boutonNotes.textContent;
    boutonNotes.textContent = "Enregistrement…";
    try {
      await api(`/api/offres/${encodeURIComponent(offre.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ notes: $("#zone-notes").value }),
      });
      afficherToast("Notes enregistrées ✔");
    } catch (erreur) {
      afficherToast(`Erreur : ${messageErreurLisible(erreur)}`);
    } finally {
      boutonNotes.disabled = false;
      boutonNotes.removeAttribute("aria-busy");
      boutonNotes.textContent = libelleInitial;
    }
  });
}

function fermerPanneau() {
  $("#panneau-lateral").classList.add("cache");
  etatApp.offreOuverte = null;
  // Rend le focus à l'élément d'origine (carte de liste…) : la navigation
  // clavier ne « retombe » pas en haut de page après fermeture.
  const precedent = etatApp.focusAvantPanneau;
  etatApp.focusAvantPanneau = null;
  if (precedent && document.contains(precedent)) precedent.focus();
}

/**
 * Piege de tabulation dans le panneau ouvert (rôle dialog) : Tab / Maj+Tab
 * bouclent à l'intérieur plutôt que derrière le panneau.
 */
document.addEventListener("keydown", (evenement) => {
  const panneau = $("#panneau-lateral");
  if (evenement.key !== "Tab" || panneau.classList.contains("cache")) return;
  const ciblables = panneau.querySelectorAll(
    'a[href], button:not(:disabled), textarea, select, input, [tabindex]:not([tabindex="-1"])'
  );
  if (!ciblables.length) return;
  const premier = ciblables[0];
  const dernier = ciblables[ciblables.length - 1];
  if (evenement.shiftKey && document.activeElement === premier) {
    evenement.preventDefault();
    dernier.focus();
  } else if (!evenement.shiftKey && document.activeElement === dernier) {
    evenement.preventDefault();
    premier.focus();
  }
});

/* ------------------------------ chargement des données ------------------------------ */
async function persisterEtRecharger() {
  // Persiste les critères à chaud dans config.json, puis recharge les listes.
  const mots = Array.from(document.querySelectorAll("#cases-mots-cles input:checked")).map((c) => c.value);
  const corps = {
    mots_cles: mots.length ? mots : (etatApp.config.mots_cles || []),
    teletravail: $("#filtre-teletravail").checked,
    interface: { notifications: $("#interrupteur-notifications").checked },
  };
  // Garde NaN : un rayon illisible ne doit JAMAIS être persisté (null en JSON
  // corromprait la config ; le backend le rejetterait avec un 400).
  const brutRayon = parseFloat($("#filtre-rayon").value);
  if (Number.isFinite(brutRayon)) corps.centre = { rayon_km: brutRayon };
  try {
    await api("/api/config", {
      method: "PUT",
      body: JSON.stringify(corps),
    });
  } catch (erreur) {
    afficherToast("Erreur d'enregistrement des filtres");
  }
  await chargerOffres();
}

async function chargerEtat(force = false) {
  // Pauses de sondage : inutile de interroger le serveur quand l'onglet
  // est en arrière-plan (économie CPU/réseau, batterie sur portable).
  if (!force && document.hidden) return;
  try {
    etatApp.etat = await api("/api/etat");
  } catch {
    // Serveur injoignable : on prévient visuellement (les sondages reprendront
    // automatiquement ; la bannière disparaîtra dès que le serveur répond).
    const b = $("#banniere-erreur");
    b.textContent = "⚠ Serveur JobHub injoignable — les données affichées peuvent être obsolètes. Nouvelle tentative automatique en cours…";
    b.classList.remove("cache");
    return;
  }
  const etat = etatApp.etat;

  // Bannière mode démo + erreur éventuelle.
  $("#bandeau-demo").classList.toggle("cache", !etat.mode_demo);
  const banniere = $("#banniere-erreur");
  if (etat.derniere_erreur) {
    banniere.textContent = `⚠ ${etat.derniere_erreur}`;
    banniere.classList.remove("cache");
  } else {
    banniere.classList.add("cache");
  }

  $("#derniere-synchro").textContent = etat.derniere_synchro
    ? formaterDateHeure(etat.derniere_synchro)
    : "jamais";
  $("#compteur-total-suivi").textContent = etat.total_en_base || 0;
  rendrePastillesStatuts(etat.compte_par_statut);

  // Détection de nouvelles offres après une synchro -> notification.
  // Basée sur l'indicateur serveur « nouvelle » (premier_vue > dernière
  // consultation), calculé SANS dépendre des filtres du dashboard : pas de
  // faux positifs quand on modifie les mots-clés, et `idsNotifies` évite
  // de re-notifier les mêmes offres à chaque synchro suivante.
  if (etat.derniere_synchro && etat.derniere_synchro !== etatApp.derniereSynchroVue) {
    const premierChargement = etatApp.derniereSynchroVue === "";
    etatApp.derniereSynchroVue = etat.derniere_synchro;
    if (!premierChargement) {
      try {
        const { offres } = await api("/api/offres"); // sans filtre : toutes les offres
        const arrivees = offres.filter(
          (offre) => offre.nouvelle && !etatApp.idsNotifies.has(offre.id)
        );
        arrivees.forEach((offre) => etatApp.idsNotifies.add(offre.id));
        if (arrivees.length) notifierNouvellesOffres(arrivees);
      } catch { /* synchro illisible : le prochain sondage réessaiera */ }
      await chargerOffres();
    }
  }

  // Compte à rebours jusqu'à la prochaine synchro.
  const intervalleMs = (etat.intervalle_minutes || 15) * 60 * 1000;
  const base = etat.derniere_synchro ? new Date(etat.derniere_synchro).getTime() : Date.now();
  const restant = Math.max(0, base + intervalleMs - Date.now());
  const minutes = String(Math.floor(restant / 60000)).padStart(2, "0");
  const secondes = String(Math.floor((restant % 60000) / 1000)).padStart(2, "0");
  $("#compte-a-rebours").textContent = etat.synchro_en_cours ? "synchro…" : `${minutes}:${secondes}`;
  $("#bouton-sync").disabled = Boolean(etat.synchro_en_cours);
}

async function chargerOffres() {
  const conteneur = $("#liste-offres");
  conteneur.setAttribute("aria-busy", "true");
  try {
    const { offres } = await api(`/api/offres?${parametresFiltresOffres()}`);
    etatApp.offres = offres;
    $("#resume-offres").textContent =
      `${offres.length} offre(s) affichée(s) — triées de la plus récente à la plus ancienne.`;
    conteneur.setAttribute("aria-busy", "false");
    rendreListe(conteneur, offres, false,
      "Aucune offre ne correspond aux critères. Ajustez les filtres ou attendez la prochaine synchronisation.");
  } catch (erreur) {
    afficherErreurListe(conteneur, erreur, chargerOffres);
  }
}

async function chargerSuivi() {
  const conteneur = $("#liste-suivi");
  conteneur.setAttribute("aria-busy", "true");
  try {
    const { offres } = await api(`/api/offres?${parametresFiltresSuivi()}`);
    etatApp.offresSuivi = offres;
    conteneur.setAttribute("aria-busy", "false");
    rendreListe(conteneur, offres, true,
      "Aucune offre avec ce statut.");
  } catch (erreur) {
    afficherErreurListe(conteneur, erreur, chargerSuivi);
    throw erreur; // pour que l'appelant (pastille de statut) puisse notifier
  }
}

async function rafraichirTout() {
  // allSettled : chaque chargeur gère déjà ses erreurs visuellement ;
  // une erreur sur une liste ne doit pas empêcher les autres de se rafraîchir
  // ni produire une rejeture non gérée (appels par setInterval).
  await Promise.allSettled([chargerOffres(), chargerSuivi(), chargerEtat()]);
}

/* ------------------------------ initialisation ------------------------------ */
async function initialiser() {
  etatApp.config = await api("/api/config");

  // Restaure les filtres à chaud depuis la config.
  rendreCasesMotsCles(etatApp.config);
  // Si le rayon enregistré n'existe pas dans la liste des options, on l'ajoute
  // dynamiquement (sinon le <select> affiche «"" » et un NaN serait persisté).
  const selectRayon = $("#filtre-rayon");
  const rayonEnregistre = String(etatApp.config.centre?.rayon_km ?? 20);
  if (!Array.from(selectRayon.options).some((option) => option.value === rayonEnregistre)) {
    const option = document.createElement("option");
    option.value = rayonEnregistre;
    option.textContent = `${rayonEnregistre} km`;
    selectRayon.appendChild(option);
  }
  selectRayon.value = rayonEnregistre;
  $("#filtre-teletravail").checked = Boolean(etatApp.config.teletravail);
  $("#interrupteur-notifications").checked = Boolean(etatApp.config.interface?.notifications);
  majLibelleNotifications($("#interrupteur-notifications").checked);

  await demanderPermissionNotification();
  await chargerOffres();
  // Marque la consultation : les offres affichées viennent d'être gardées « NOUVEAU » ;
  // au prochain rechargement de page, seules les offres postérieures seront de nouveau badgeées.
  fetch("/api/consultation", { method: "POST" }).catch(() => {});
  await chargerSuivi().catch(() => { /* erreur déjà affichée dans la liste */ });
  await chargerEtat();

  /* --- Évènements d'interface --- */
  $("#filtre-rayon").addEventListener("change", persisterEtRecharger);
  $("#filtre-teletravail").addEventListener("change", persisterEtRecharger);
  $("#filtre-categorie").addEventListener("change", chargerOffres);
  $("#filtre-recherche").addEventListener("input", debounce(chargerOffres, 350));
  // chargerSuivi re-propage l'erreur : sans catch, ce serait une rejeture
  // de promesse non gérée (l'erreur est déjà affichée dans la liste).
  $("#filtre-masquer-refusees").addEventListener("change", () => {
    chargerSuivi().catch(() => { /* erreur déjà affichée dans la liste */ });
  });

  $("#interrupteur-notifications").addEventListener("change", async (evenement) => {
    const actif = evenement.target.checked;
    majLibelleNotifications(actif);
    if (actif) await demanderPermissionNotification();
    try {
      await api("/api/config", {
        method: "PUT",
        body: JSON.stringify({ interface: { notifications: actif } }),
      });
    } catch {
      afficherToast("Réglage des notifications non enregistré");
    }
  });

  $("#bouton-sync").addEventListener("click", async () => {
    const bouton = $("#bouton-sync");
    // Retour immédiat : le bouton se désactive dès le clic (avant même que le
    // serveur réponde), pour éviter les double-lancements.
    bouton.disabled = true;
    bouton.setAttribute("aria-busy", "true");
    try {
      const { demarree, message } = await api("/api/sync", { method: "POST" });
      afficherToast(demarree ? "Synchronisation lancée…" : (message || "Synchro déjà en cours"));
      chargerEtat(); // resynchronise l'état (compte à rebours, bouton) sans attendre le sondage
    } catch (erreur) {
      afficherToast(`Synchronisation impossible : ${messageErreurLisible(erreur)}`);
      bouton.disabled = false; // échec : on rend la main (le sondage la reprendra sinon)
    } finally {
      bouton.removeAttribute("aria-busy");
    }
  });

  $("#bouton-export").addEventListener("click", () => {
    // Export CSV de la sélection courante de l'onglet Suivi.
    window.location.href = `/api/export.csv?${parametresFiltresSuivi()}`;
  });

  $("#fermer-panneau").addEventListener("click", fermerPanneau);
  // Échap ne ferme le panneau que s'il est ouvert (sinon la frappe dans un
  // champ, par ex. vider la recherche, pourrait voler le focus).
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#panneau-lateral").classList.contains("cache")) fermerPanneau();
  });

  // Bascule d'onglets (rôles ARIA tabs + navigation flèches du clavier).
  const onglets = Array.from(document.querySelectorAll(".onglet"));
  const activerOnglet = (onglet) => {
    onglets.forEach((o) => {
      const actif = o === onglet;
      o.classList.toggle("actif", actif);
      o.setAttribute("aria-selected", actif ? "true" : "false");
      o.tabIndex = actif ? 0 : -1; // tabindex circulaire (motif ARIA « tabs »)
    });
    etatApp.vueActive = onglet.dataset.vue;
    $("#vue-offres").classList.toggle("cache", etatApp.vueActive !== "offres");
    $("#vue-suivi").classList.toggle("cache", etatApp.vueActive !== "suivi");
    if (etatApp.vueActive === "suivi") chargerSuivi().catch(() => { /* déjà affiché */ });
  };
  onglets.forEach((onglet, index) => {
    onglet.addEventListener("click", () => activerOnglet(onglet));
    onglet.addEventListener("keydown", (evenement) => {
      let cible = null;
      if (evenement.key === "ArrowRight") cible = onglets[(index + 1) % onglets.length];
      if (evenement.key === "ArrowLeft") cible = onglets[(index - 1 + onglets.length) % onglets.length];
      if (cible) {
        evenement.preventDefault();
        cible.focus();
        activerOnglet(cible);
      }
    });
  });

  /* --- Sondage discret : état toutes les 15 s (compte à rebours + synchros) --- */
  etatApp.minuterieSondage = setInterval(chargerEtat, 15000);
  // Rafraîchissement complet automatique toutes les minutes (filet de sécurité).
  setInterval(() => { if (!document.hidden) rafraichirTout(); }, 60000);
  // Au retour sur l'onglet : rafraîchissement immédiat (les sondages étaient en pause).
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) rafraichirTout();
  });
}

function debounce(fonction, attenteMs) {
  let minuterie;
  return (...args) => {
    clearTimeout(minuterie);
    minuterie = setTimeout(() => fonction(...args), attenteMs);
  };
}

document.addEventListener("DOMContentLoaded", initialiser);