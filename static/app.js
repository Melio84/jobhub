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
  idsConnus: null,       // ids vus au premier chargement (détection de nouveauté)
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

function formaterDateHeure(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (isNaN(date)) return iso;
  return date.toLocaleString("fr-FR", {
    day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit",
  });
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
    bouton.className = "pastille-statut" + (actif ? " active" : "");
    bouton.dataset.statut = valeur;
    bouton.textContent = `${libelle} (${compte ? compte[valeur] || 0 : 0})`;
    bouton.addEventListener("click", () => {
      conteneur.querySelectorAll(".pastille-statut").forEach((p) => p.classList.remove("active"));
      bouton.classList.add("active");
      chargerOffres();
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
  const badges = [
    offre.nouvelle ? '<span class="badge badge-nouveau">NOUVEAU</span>' : "",
    offre.categorie === "a_verifier" ? '<span class="badge badge-verifier">À vérifier</span>' : "",
    offre.categorie === "ok" ? '<span class="badge badge-ok">Salaire OK</span>' : "",
    offre.teletravail ? '<span class="badge badge-teletravail">Télétravail</span>' : "",
    avecStatut && offre.statut ? `<span class="statut statut-${echapperHtml(offre.statut)}">${echapperHtml(offre.statut)}</span>` : "",
  ].join(" ");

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
      <span style="color:var(--texte-doux)">ID : ${echapperHtml(offre.id)}</span>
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
        <a class="bouton principal" href="${echapperHtml(offre.url)}" target="_blank" rel="noopener">🔗 Ouvrir l'annonce</a>
        <button class="bouton" id="copier-lien">Copier le lien</button>
        <button class="bouton" id="copier-id">Copier l'ID</button>
      </div>
    </div>
    <div class="panneau-section">
      <div class="titre-section">Suivi de candidature</div>
      <div class="boutons-statut">
        ${statuts.map((s) => `<button class="bouton-statut ${offre.statut === s ? "choisi" : ""} statut-texte-${echapperHtml(s)}" data-statut="${s}">${s}</button>`).join("")}
      </div>
      <div class="titre-section" style="margin-top:12px">Notes (contact, relance…)</div>
      <textarea class="zone-notes" id="zone-notes" placeholder="Ex. : contact Jean Dupont 06 …, relance prévue le …">${echapperHtml(offre.notes)}</textarea>
      <div class="actions">
        <button class="bouton principal" id="enregistrer-notes">💾 Enregistrer les notes</button>
      </div>
    </div>`;

  panneau.classList.remove("cache");

  // Coloration des boutons de statut.
  const couleurs = {
    "Nouvelle": "var(--bleu)", "Sauvegardée": "var(--violet)",
    "Postulée": "var(--vert-neon)", "Entretien": "#39d0c8", "Refusée": "var(--rouge)",
  };
  contenu.querySelectorAll(".bouton-statut").forEach((bouton) => {
    bouton.style.color = couleurs[bouton.dataset.statut] || "";
    bouton.addEventListener("click", async () => {
      await api(`/api/offres/${encodeURIComponent(offre.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ statut: bouton.dataset.statut }),
      });
      afficherToast(`Statut : ${bouton.dataset.statut}`);
      await rafraichirTout();
      ouvrirPanneau(offre.id); // réaffiche le panneau à jour
    });
  });

  $("#copier-lien").addEventListener("click", () => copier(offre.url, "Lien copié !"));
  $("#copier-id").addEventListener("click", () => copier(offre.id, "ID copié !"));
  $("#enregistrer-notes").addEventListener("click", async () => {
    await api(`/api/offres/${encodeURIComponent(offre.id)}`, {
      method: "PATCH",
      body: JSON.stringify({ notes: $("#zone-notes").value }),
    });
    afficherToast("Notes enregistrées ✔");
  });
}

function fermerPanneau() {
  $("#panneau-lateral").classList.add("cache");
  etatApp.offreOuverte = null;
}

/* ------------------------------ chargement des données ------------------------------ */
async function persisterEtRecharger() {
  // Persiste les critères à chaud dans config.json, puis recharge les listes.
  const mots = Array.from(document.querySelectorAll("#cases-mots-cles input:checked")).map((c) => c.value);
  try {
    await api("/api/config", {
      method: "PUT",
      body: JSON.stringify({
        mots_cles: mots.length ? mots : (etatApp.config.mots_cles || []),
        teletravail: $("#filtre-teletravail").checked,
        centre: { rayon_km: parseFloat($("#filtre-rayon").value) },
        interface: { notifications: $("#interrupteur-notifications").checked },
      }),
    });
  } catch (erreur) {
    afficherToast("Erreur d'enregistrement des filtres");
  }
  await chargerOffres();
}

async function chargerEtat() {
  try {
    etatApp.etat = await api("/api/etat");
  } catch { return; }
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
  if (etat.derniere_synchro && etat.derniere_synchro !== etatApp.derniereSynchroVue) {
    const premierChargement = etatApp.derniereSynchroVue === "";
    etatApp.derniereSynchroVue = etat.derniere_synchro;
    if (!premierChargement) {
      const { offres } = await api(`/api/offres?${parametresFiltresOffres()}`);
      const idsActuels = new Set(offres.map((o) => o.id));
      const arrivees = etatApp.idsConnus
        ? offres.filter((o) => !etatApp.idsConnus.has(o.id))
        : [];
      etatApp.idsConnus = idsActuels;
      if (arrivees.length) notifierNouvellesOffres(arrivees);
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
  try {
    const { offres } = await api(`/api/offres?${parametresFiltresOffres()}`);
    etatApp.offres = offres;
    if (etatApp.idsConnus === null) {
      // Premier chargement de la session : mémorise les ids pour détecter les arrivées.
      etatApp.idsConnus = new Set(offres.map((o) => o.id));
    }
    $("#resume-offres").textContent =
      `${offres.length} offre(s) affichée(s) — triées de la plus récente à la plus ancienne.`;
    rendreListe($("#liste-offres"), offres, false,
      "Aucune offre ne correspond aux critères. Ajustez les filtres ou attendez la prochaine synchronisation.");
  } catch (erreur) {
    $("#liste-offres").innerHTML = `<div class="vide">Erreur de chargement : ${echapperHtml(erreur.message)}</div>`;
  }
}

async function chargerSuivi() {
  const { offres } = await api(`/api/offres?${parametresFiltresSuivi()}`);
  etatApp.offresSuivi = offres;
  rendreListe($("#liste-suivi"), offres, true,
    "Aucune offre avec ce statut.");
}

async function rafraichirTout() {
  await Promise.all([chargerOffres(), chargerSuivi(), chargerEtat()]);
}

/* ------------------------------ initialisation ------------------------------ */
async function initialiser() {
  etatApp.config = await api("/api/config");

  // Restaure les filtres à chaud depuis la config.
  rendreCasesMotsCles(etatApp.config);
  $("#filtre-rayon").value = String(etatApp.config.centre?.rayon_km ?? 20);
  $("#filtre-teletravail").checked = Boolean(etatApp.config.teletravail);
  $("#interrupteur-notifications").checked = Boolean(etatApp.config.interface?.notifications);
  $("#libelle-notifications").textContent =
    $("#interrupteur-notifications").checked ? "🔔 Notifications ON" : "🔕 Notifications OFF";

  await demanderPermissionNotification();
  await chargerOffres();
  // Marque la consultation : les offres affichées viennent d'être gardées « NOUVEAU » ;
  // au prochain rechargement de page, seules les offres postérieures seront de nouveau badgeées.
  fetch("/api/consultation", { method: "POST" }).catch(() => {});
  await chargerSuivi();
  await chargerEtat();

  /* --- Évènements d'interface --- */
  $("#filtre-rayon").addEventListener("change", persisterEtRecharger);
  $("#filtre-teletravail").addEventListener("change", persisterEtRecharger);
  $("#filtre-categorie").addEventListener("change", chargerOffres);
  $("#filtre-recherche").addEventListener("input", debounce(chargerOffres, 350));
  $("#filtre-masquer-refusees").addEventListener("change", chargerSuivi);

  $("#interrupteur-notifications").addEventListener("change", async (evenement) => {
    const actif = evenement.target.checked;
    $("#libelle-notifications").textContent = actif ? "🔔 Notifications ON" : "🔕 Notifications OFF";
    if (actif) await demanderPermissionNotification();
    await api("/api/config", {
      method: "PUT",
      body: JSON.stringify({ interface: { notifications: actif } }),
    });
  });

  $("#bouton-sync").addEventListener("click", async () => {
    const { demarree, message } = await api("/api/sync", { method: "POST" });
    afficherToast(demarree ? "Synchronisation lancée…" : (message || "Synchro déjà en cours"));
  });

  $("#bouton-export").addEventListener("click", () => {
    // Export CSV de la sélection courante de l'onglet Suivi.
    window.location.href = `/api/export.csv?${parametresFiltresSuivi()}`;
  });

  $("#fermer-panneau").addEventListener("click", fermerPanneau);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") fermerPanneau(); });

  // Bascule d'onglets.
  document.querySelectorAll(".onglet").forEach((onglet) => {
    onglet.addEventListener("click", () => {
      document.querySelectorAll(".onglet").forEach((o) => o.classList.remove("actif"));
      onglet.classList.add("actif");
      etatApp.vueActive = onglet.dataset.vue;
      $("#vue-offres").classList.toggle("cache", etatApp.vueActive !== "offres");
      $("#vue-suivi").classList.toggle("cache", etatApp.vueActive !== "suivi");
      if (etatApp.vueActive === "suivi") chargerSuivi();
    });
  });

  /* --- Sondage discret : état toutes les 15 s (compte à rebours + synchros) --- */
  etatApp.minuterieSondage = setInterval(chargerEtat, 15000);
  // Rafraîchissement complet automatique toutes les minutes (filet de sécurité).
  setInterval(rafraichirTout, 60000);
}

function debounce(fonction, attenteMs) {
  let minuterie;
  return (...args) => {
    clearTimeout(minuterie);
    minuterie = setTimeout(() => fonction(...args), attenteMs);
  };
}

document.addEventListener("DOMContentLoaded", initialiser);