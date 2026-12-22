/* =====================================================================
   CatalogAI – code JavaScript commun à toutes les pages
   - construit la barre latérale (menu + utilisateur connecté)
   - appelle l'API (et renvoie vers la connexion si la session a expiré)
   - petites fonctions utiles : badges, dates, protection du texte
   ===================================================================== */

/* Icônes (dessins SVG simples, sans bibliothèque externe) */
const ICONES = {
  logo: '<path d="M12 2.5 20.5 7.25v9.5L12 21.5 3.5 16.75v-9.5z"/><path d="M8.5 12.5 11 15l4.5-5"/>',
  accueil: '<path d="M3 11 12 4l9 7"/><path d="M5 10v10h14V10"/>',
  catalogue: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  recherche: '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',
  validation: '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="m8 12 3 3 5-6"/>',
  edition: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m13.5 6.5 4 4"/>',
  horloge: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  rapport: '<path d="M4 20V10"/><path d="M10 20V4"/><path d="M16 20v-7"/><path d="M22 20H2"/>',
  utilisateurs: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.8-3.5 3.4-5.5 6.5-5.5s5.7 2 6.5 5.5"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7"/><path d="M18 14.7c1.9.7 3.1 2.6 3.5 5.3"/>',
  parametres: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>',
  oeil: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  ok: '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  attente: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  alerte: '<path d="M12 3 2 20h20z"/><path d="M12 10v4"/><path d="M12 17h.01"/>',
  refus: '<circle cx="12" cy="12" r="9"/><path d="m9 9 6 6M15 9l-6 6"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6"/><path d="M12 7.5h.01"/>',
  image: '<rect x="3" y="6" width="18" height="14" rx="2"/><circle cx="12" cy="13" r="3.5"/><path d="M8 6l1.5-2h5L16 6"/>',
  robot: '<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 4v4"/><circle cx="9" cy="14" r="1.2"/><circle cx="15" cy="14" r="1.2"/>',
  liste: '<path d="M9 6h12M9 12h12M9 18h12"/><path d="M4 6h.01M4 12h.01M4 18h.01"/>',
  telecharger: '<path d="M12 4v11"/><path d="m7 10 5 5 5-5"/><path d="M4 20h16"/>',
  retour: '<path d="M19 12H5"/><path d="m11 6-6 6 6 6"/>',
  sortie: '<path d="M15 4h4v16h-4"/><path d="M10 8l-4 4 4 4"/><path d="M6 12h11"/>',
};

function icone(nom) {
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
         'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
         (ICONES[nom] || '') + '</svg>';
}

/* Menu de la barre latérale.
   lien = null  → page pas encore réalisée (affichée grisée).
   Quand une page est terminée, il suffit de remplir son lien ici. */
const MENU = [
  { id: 'tableau-de-bord',   texte: 'Tableau de bord',   icone: 'accueil',      lien: null },
  { id: 'catalogue',         texte: 'Catalogue',         icone: 'catalogue',    lien: null },
  { id: 'recherche',         texte: 'Recherche avancée', icone: 'recherche',    lien: '/recherche' },
  { id: 'validation-ia',     texte: 'Validation IA',     icone: 'validation',   lien: '/validation' },
  { id: 'validation-metier', texte: 'Validation métier', icone: 'edition',      lien: '/validation?vue=metier' },
  { id: 'historique',        texte: 'Historique',        icone: 'horloge',      lien: '/historique' },
  { id: 'rapports',          texte: 'Rapports',          icone: 'rapport',      lien: null },
  { id: 'utilisateurs',      texte: 'Utilisateurs',      icone: 'utilisateurs', lien: null },
  { id: 'parametres',        texte: 'Paramètres',        icone: 'parametres',   lien: null },
];

/* Protège un texte avant de l'insérer dans la page
   (évite qu'un nom de produit contenant du HTML casse l'affichage). */
function esc(texte) {
  return String(texte ?? '')
    .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;').replaceAll("'", '&#39;');
}

/* Appelle l'API et renvoie la réponse JSON.
   Si la session a expiré (401), on renvoie vers la page de connexion. */
async function api(url, options = {}) {
  const reponse = await fetch(url, { credentials: 'same-origin', ...options });
  if (reponse.status === 401) {
    window.location.href = '/connexion';
    throw new Error('Connexion requise');
  }
  if (!reponse.ok) {
    let detail = reponse.statusText;
    try { detail = (await reponse.json()).detail || detail; } catch (e) { /* pas de JSON */ }
    throw new Error(detail);
  }
  return reponse.json();
}

/* Badge coloré selon le statut d'une fiche ou d'une action */
const STATUTS = {
  valide:     { classe: 'badge-valide',   icone: 'ok',      texte: 'Validé' },
  en_attente: { classe: 'badge-attente',  icone: 'attente', texte: 'En attente' },
  anomalie:   { classe: 'badge-anomalie', icone: 'alerte',  texte: 'Anomalie' },
  incomplet:       { classe: 'badge-incomplet', icone: 'alerte',  texte: 'Incomplet' },
  jamais_controle: { classe: 'badge-jamais',    icone: 'attente', texte: 'Jamais contrôlé' },
  refuse:     { classe: 'badge-refuse',   icone: 'refus',   texte: 'Refusé' },
  ia:         { classe: 'badge-ia',       icone: 'robot',   texte: 'IA' },
};

function badge(statut, texte) {
  const s = STATUTS[statut] || STATUTS.en_attente;
  return '<span class="badge ' + s.classe + '">' + icone(s.icone) + esc(texte || s.texte) + '</span>';
}

/* Dates au format français */
function dateFr(iso) {
  if (!iso) return '—';
  return new Date(iso).toLocaleDateString('fr-FR', { day: '2-digit', month: 'short', year: 'numeric' });
}
function heureFr(iso) {
  if (!iso) return '';
  return new Date(iso).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
}

/* Cadre « Image à venir » (en attendant les photos produits) */
function imageVide(taille) {
  return '<div class="image-vide ' + (taille || 'grande') + '">' + icone('image') +
         '<span>Image à venir</span></div>';
}

/* Initiales pour l'avatar (« Nadia Prince » → « NP ») */
function initiales(nom) {
  return String(nom || '?').split(/\s+/).filter(Boolean).slice(0, 2)
    .map(mot => mot[0].toUpperCase()).join('');
}

/* Construit la barre latérale dans <aside id="menu"></aside>.
   actif = id de la page courante (voir la liste MENU). */
async function initPage(actif) {
  const aside = document.getElementById('menu');
  if (!aside) return;

  const liens = MENU.map(item => {
    if (!item.lien) {
      return '<span class="menu-lien desactive" title="Bientôt disponible">' +
             icone(item.icone) + esc(item.texte) + '</span>';
    }
    const classe = item.id === actif ? 'menu-lien actif' : 'menu-lien';
    return '<a class="' + classe + '" href="' + item.lien + '">' + icone(item.icone) + esc(item.texte) + '</a>';
  }).join('');

  aside.className = 'menu';
  aside.innerHTML =
    '<a class="logo" href="/validation">' + icone('logo') + 'CatalogAI</a>' +
    '<nav>' + liens + '</nav>' +
    '<div class="utilisateur" id="utilisateur"></div>';

  try {
    const reponse = await api('/moi');
    const u = reponse.utilisateur || reponse;
    const nom = u.nom_affiche || u.nom || u.identifiant || 'Utilisateur';
    document.getElementById('utilisateur').innerHTML =
      '<div class="avatar">' + esc(initiales(nom)) + '</div>' +
      '<div><div class="nom">' + esc(nom) + '</div>' +
      '<div class="role">Équipe catalogue</div>' +
      '<a href="/deconnexion">Se déconnecter</a></div>';
  } catch (e) {
    /* api() a déjà renvoyé vers /connexion si besoin */
  }
}

/* ---------------- Journal : textes lisibles (fiche produit, historique) ---------------- */
/* Qui a agi : « equipe:nadia » → « Équipe : nadia », agents IA → nom clair */
function libelleActeur(acteur) {
  const a = String(acteur || '');
  if (a.startsWith('equipe:')) return 'Équipe : ' + a.slice(7);
  if (a.startsWith('reprise')) return 'Reprise Akeneo';
  if (/1|controle/i.test(a)) return 'IA 1 (contrôleur)';
  if (/2|redac/i.test(a)) return 'IA 2 (rédacteur)';
  return a || 'Système';
}

/* Quelle action : texte + statut du badge */
function libelleAction(action) {
  const a = String(action || '');
  if (a.includes('reprise')) return { texte: 'Reprise depuis Akeneo', statut: 'valide' };
  if (a.includes('anomalie')) return { texte: 'Anomalie détectée', statut: 'anomalie' };
  if (a.includes('controle')) return { texte: 'Contrôle effectué', statut: 'ia' };
  if (a.includes('accept') || a.includes('valid')) return { texte: 'Validé', statut: 'valide' };
  if (a.includes('refus')) return { texte: 'Refusé', statut: 'refuse' };
  if (a.includes('proposition')) return { texte: 'Proposition créée', statut: 'en_attente' };
  if (a.includes('saisi')) return { texte: 'Saisie équipe', statut: 'valide' };
  return { texte: a.replaceAll('_', ' ') || 'Action', statut: 'ia' };
}

/* Détail d'une ligne du journal, en une phrase courte */
function detailJournal(ligne, sansChamp) {
  const d = ligne.details || {};
  const texte = d.probleme || d.message || d.raison || d.description || d.anomalie ||
                (Array.isArray(d.problemes) && d.problemes.join(', ')) || '';
  const champ = (!sansChamp && ligne.attribut) ? ligne.attribut.replaceAll('_', ' ') : '';
  if (texte) return (champ ? champ + ' : ' : '') + texte;
  if (ligne.valeur_apres) return (champ ? champ + ' : ' : '') + String(ligne.valeur_apres).slice(0, 120);
  return champ;
}
