"""Routes des pages CatalogAI (maquettes) : pages HTML, style et script communs.

Ce fichier est séparé de main.py pour que le travail sur les maquettes
ne modifie pas les routes existantes (validation, agents, Power BI).
Les pages et leurs données (adresses /api/...) sont ajoutées ici, page par page.
"""
import os
from pathlib import Path

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from psycopg.rows import dict_row

DOSSIER = Path(__file__).parent
router = APIRouter()


def connexion():
    return psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row)


def utilisateur_connecte(request: Request) -> dict:
    """Même règle que main.py : les données ne sont lisibles que par l'équipe connectée."""
    u = request.session.get("utilisateur")
    if not u:
        raise HTTPException(401, "Connexion requise")
    return u


def page_protegee(request: Request, fichier: str):
    """Envoie une page HTML, ou renvoie vers la connexion si personne n'est connecté."""
    if not request.session.get("utilisateur"):
        return RedirectResponse("/connexion")
    return HTMLResponse((DOSSIER / fichier).read_text(encoding="utf-8"))


# ---------------- Fichiers communs (style et script) ----------------
@router.get("/static/catalogai.css", include_in_schema=False)
def style_commun():
    return FileResponse(DOSSIER / "catalogai.css", media_type="text/css")


@router.get("/static/commun.js", include_in_schema=False)
def script_commun():
    return FileResponse(DOSSIER / "commun.js", media_type="application/javascript")


# ---------------- Statut d'une fiche (règle commune à toutes les pages) ----------------
# Conformité = 4 champs clés (description FR, description EN, poids, prix), 25 % chacun.
# Statut : en_attente si une proposition des IA attend une décision,
#          valide si les 4 champs sont remplis, anomalie sinon.
SQL_FICHES = """
    SELECT p.sku, p.nom, p.famille, p.categorie, p.maj_le,
           p.attributs->'ean'->0->>'data' AS ean,
           (CASE WHEN COALESCE(p.description_fr, '') <> '' THEN 25 ELSE 0 END
          + CASE WHEN COALESCE(p.description_en, '') <> '' THEN 25 ELSE 0 END
          + CASE WHEN p.poids_g IS NOT NULL THEN 25 ELSE 0 END
          + CASE WHEN p.prix IS NOT NULL THEN 25 ELSE 0 END) AS conformite,
           EXISTS (SELECT 1 FROM propositions pr
                   WHERE pr.sku = p.sku AND pr.statut = 'en_attente') AS proposition_en_attente,
           EXISTS (SELECT 1 FROM journal_cumulatif j
                   WHERE j.produit_sku = p.sku AND j.action = 'controle_effectue') AS deja_controle,
           EXISTS (SELECT 1 FROM propositions pr2 WHERE pr2.sku = p.sku) AS a_proposition
         , EXISTS (SELECT 1 FROM journal_cumulatif c
                   WHERE c.produit_sku = p.sku AND c.action = 'controle_effectue') AS ia1_passee
         , EXISTS (SELECT 1 FROM journal_cumulatif j
                   WHERE j.produit_sku = p.sku AND j.action = 'anomalie_detectee'
                     AND COALESCE(j.details->>'source', '') <> 'regle'
                     AND j.horodatage > COALESCE(
                         (SELECT c.horodatage FROM journal_cumulatif c
                          WHERE c.produit_sku = p.sku AND c.action = 'controle_effectue'
                          ORDER BY c.horodatage DESC OFFSET 1 LIMIT 1),
                         '-infinity'::timestamptz)) AS anomalie_reelle
    FROM produits p
"""

SQL_STATUT = """
    CASE WHEN proposition_en_attente THEN 'en_attente'
         WHEN anomalie_reelle THEN 'anomalie'
         WHEN conformite = 100 THEN 'valide'
         WHEN NOT ia1_passee THEN 'jamais_controle'
         ELSE 'incomplet' END
"""


# Filtre « Traitement IA » : où en est chaque fiche dans le travail des IA
FILTRES_TRAITEMENT = {
    "jamais_controle": "NOT deja_controle",
    "sans_proposition": "deja_controle AND NOT a_proposition",
    "proposition_en_attente": "proposition_en_attente",
    "complet": "conformite = 100",
}


# ---------------- Page Recherche avancée ----------------
@router.get("/recherche", response_class=HTMLResponse, include_in_schema=False)
def page_recherche(request: Request):
    return page_protegee(request, "recherche.html")


@router.get("/api/filtres")
def filtres(u: dict = Depends(utilisateur_connecte)):
    """Valeurs proposées dans les listes déroulantes (uniquement celles qui existent)."""
    with connexion() as conn:
        categories = conn.execute(
            "SELECT DISTINCT categorie AS v FROM produits "
            "WHERE COALESCE(categorie, '') <> '' ORDER BY 1").fetchall()
        familles = conn.execute(
            "SELECT DISTINCT famille AS v FROM produits "
            "WHERE COALESCE(famille, '') <> '' ORDER BY 1").fetchall()
    return {"categories": [c["v"] for c in categories],
            "familles": [f["v"] for f in familles]}


@router.get("/api/produits")
def rechercher(q: str = "", categorie: str = "", famille: str = "", statut: str = "",
               traitement: str = "",
               limite: int = Query(50, ge=1, le=200), decalage: int = Query(0, ge=0),
               u: dict = Depends(utilisateur_connecte)):
    """Recherche par nom, SKU ou EAN, avec filtres. Renvoie le total et une page de résultats."""
    conditions, valeurs = [], {}
    if q.strip():
        conditions.append("(nom ILIKE %(q)s OR sku ILIKE %(q)s OR COALESCE(ean, '') ILIKE %(q)s)")
        valeurs["q"] = f"%{q.strip()}%"
    if categorie:
        conditions.append("categorie = %(categorie)s")
        valeurs["categorie"] = categorie
    if famille:
        conditions.append("famille = %(famille)s")
        valeurs["famille"] = famille
    if statut:
        conditions.append(f"({SQL_STATUT}) = %(statut)s")
        valeurs["statut"] = statut
    if traitement in FILTRES_TRAITEMENT:
        conditions.append(FILTRES_TRAITEMENT[traitement])
    ou = ("WHERE " + " AND ".join(conditions)) if conditions else ""

    sql = f"""
        WITH fiches AS ({SQL_FICHES})
        SELECT sku, nom, famille, categorie, ean, conformite,
               {SQL_STATUT} AS statut,
               count(*) OVER () AS total
        FROM fiches {ou}
        ORDER BY nom, sku
        LIMIT %(limite)s OFFSET %(decalage)s
    """
    valeurs.update(limite=limite, decalage=decalage)
    with connexion() as conn:
        lignes = conn.execute(sql, valeurs).fetchall()
    total = lignes[0]["total"] if lignes else 0
    for ligne in lignes:
        del ligne["total"]
    return {"total": total, "produits": lignes}


# ---------------- Page Fiche produit ----------------
@router.get("/produit", response_class=HTMLResponse, include_in_schema=False)
def page_produit(request: Request):
    return page_protegee(request, "produit.html")


# Caractéristiques déjà affichées ailleurs sur la fiche (ou purement techniques)
ATTRIBUTS_MASQUES = {"name", "description", "ean", "picture", "image", "erp_name",
                     "variation_name", "price", "weight", "supplier", "release_date"}


def valeur_akeneo(liste):
    """Extrait une valeur lisible du format Akeneo [{"data": ..., "locale": ..., "scope": ...}]."""
    if not isinstance(liste, list) or not liste:
        return None
    prefere = sorted(liste, key=lambda v: {"fr_FR": 0, "en_US": 1, None: 2}.get(v.get("locale"), 3))[0]
    data = prefere.get("data")
    if isinstance(data, bool):
        return "Oui" if data else "Non"
    if isinstance(data, dict) and "amount" in data:
        return f"{data['amount']} {data.get('unit') or data.get('currency') or ''}".strip()
    if isinstance(data, list):
        morceaux = [f"{d.get('amount')} {d.get('currency', '')}".strip() if isinstance(d, dict) else str(d)
                    for d in data]
        return ", ".join(morceaux) or None
    return None if data in (None, "") else str(data)


@router.get("/api/produits/{sku}")
def fiche_produit(sku: str, u: dict = Depends(utilisateur_connecte)):
    """Tout ce qu'affiche la fiche produit, uniquement à partir de données réelles."""
    with connexion() as conn:
        produit = conn.execute(
            f"WITH fiches AS ({SQL_FICHES}) "
            f"SELECT f.*, {SQL_STATUT} AS statut, p.description_fr, p.description_en, "
            "p.poids_g, p.prix, p.attributs FROM fiches f JOIN produits p USING (sku) "
            "WHERE f.sku = %s", (sku,)).fetchone()
        if not produit:
            raise HTTPException(404, "Produit introuvable")

        # Anomalies du dernier contrôle de l'IA 1
        controles = conn.execute(
            "SELECT horodatage FROM journal_cumulatif WHERE produit_sku = %s "
            "AND action = 'controle_effectue' ORDER BY horodatage DESC LIMIT 2", (sku,)).fetchall()
        anomalies = []
        if controles:
            debut = controles[1]["horodatage"] if len(controles) > 1 else None
            anomalies = conn.execute(
                "SELECT horodatage, attribut, valeur_avant, valeur_apres, details "
                "FROM journal_cumulatif WHERE produit_sku = %s AND action = 'anomalie_detectee' "
                "AND horodatage <= %s AND (%s::timestamptz IS NULL OR horodatage > %s) "
                "ORDER BY horodatage", (sku, controles[0]["horodatage"], debut, debut)).fetchall()

        propositions = conn.execute(
            "SELECT id, attribut, valeur_proposee, ia, confiance, statut, cree_le "
            "FROM propositions WHERE sku = %s ORDER BY cree_le DESC LIMIT 10", (sku,)).fetchall()
        historique = conn.execute(
            "SELECT horodatage, acteur, attribut, action, valeur_avant, valeur_apres, details "
            "FROM journal_cumulatif WHERE produit_sku = %s ORDER BY horodatage DESC LIMIT 30",
            (sku,)).fetchall()

    attributs = produit.pop("attributs") or {}
    caracteristiques = []
    for code, liste in sorted(attributs.items()):
        if code in ATTRIBUTS_MASQUES:
            continue
        valeur = valeur_akeneo(liste)
        if valeur is not None:
            caracteristiques.append({"code": code, "valeur": valeur})
    produit["fournisseur"] = valeur_akeneo(attributs.get("supplier"))
    for cle in ("proposition_en_attente", "deja_controle", "a_proposition"):
        del produit[cle]

    return {
        "produit": produit,
        "caracteristiques": caracteristiques[:40],
        "dernier_controle": controles[0]["horodatage"] if controles else None,
        "anomalies": anomalies,
        "propositions": propositions,
        "historique": historique,
    }


# ---------------- Page Historique & traçabilité ----------------
@router.get("/historique", response_class=HTMLResponse, include_in_schema=False)
def page_historique(request: Request):
    return page_protegee(request, "historique.html")


# Filtres « Action » et « Qui » traduits en conditions SQL (valeurs fixes, pas de saisie libre)
FILTRES_ACTION = {
    "anomalie": "j.action ILIKE '%%anomalie%%'",
    "controle": "j.action ILIKE '%%controle%%'",
    "proposition": "j.action = 'proposition_creee'",
    "valide": "(j.action ILIKE '%%accept%%' OR j.action ILIKE '%%valid%%')",
    "refuse": "j.action ILIKE '%%refus%%'",
    "saisie": "j.action ILIKE '%%saisi%%'",
}
FILTRES_ACTEUR = {
    "ia1": "(j.acteur NOT LIKE 'equipe:%%' AND j.acteur ~* '1|controle')",
    "ia2": "(j.acteur NOT LIKE 'equipe:%%' AND j.acteur ~* '2|redac')",
    "equipe": "j.acteur LIKE 'equipe:%%'",
}


@router.get("/api/historique")
def historique(debut: str = "", fin: str = "", produit: str = "", action: str = "", acteur: str = "",
               limite: int = Query(50, ge=1, le=200), decalage: int = Query(0, ge=0),
               u: dict = Depends(utilisateur_connecte)):
    """Journal cumulatif (lecture seule), du plus récent au plus ancien, avec filtres."""
    conditions, valeurs = [], {}
    if debut:
        conditions.append("j.horodatage >= %(debut)s::date")
        valeurs["debut"] = debut
    if fin:
        conditions.append("j.horodatage < %(fin)s::date + 1")
        valeurs["fin"] = fin
    if produit.strip():
        conditions.append("(j.produit_sku ILIKE %(produit)s OR p.nom ILIKE %(produit)s)")
        valeurs["produit"] = f"%{produit.strip()}%"
    if action in FILTRES_ACTION:
        conditions.append(FILTRES_ACTION[action])
    if acteur in FILTRES_ACTEUR:
        conditions.append(FILTRES_ACTEUR[acteur])
    ou = ("WHERE " + " AND ".join(conditions)) if conditions else ""

    sql = f"""
        SELECT j.horodatage, j.acteur, j.produit_sku, p.nom, j.attribut, j.action,
               j.valeur_avant, j.valeur_apres, j.details, count(*) OVER () AS total
        FROM journal_cumulatif j LEFT JOIN produits p ON p.sku = j.produit_sku
        {ou}
        ORDER BY j.horodatage DESC, j.id DESC
        LIMIT %(limite)s OFFSET %(decalage)s
    """
    valeurs.update(limite=limite, decalage=decalage)
    with connexion() as conn:
        lignes = conn.execute(sql, valeurs).fetchall()
    total = lignes[0]["total"] if lignes else 0
    for ligne in lignes:
        del ligne["total"]
    return {"total": total, "evenements": lignes}


# ---------------- Adresse racine ----------------
@router.get("/", include_in_schema=False)
def accueil():
    """http://catalogue.locale/ → toujours la page de connexion."""
    return RedirectResponse("/connexion")
