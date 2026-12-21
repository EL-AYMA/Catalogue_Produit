import os
from pathlib import Path

import psycopg
import requests
from celery.result import AsyncResult
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg.rows import dict_row
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from app import tasks
from app.celery_app import celery
from app.securite import verifier
from app.tasks import journaliser

PG_DSN = os.environ["PG_DSN"]
CHAMPS_TEXTE = {"description_fr", "description_en"}
CHAMPS_SAISIE = {"prix", "poids_g"}
DOSSIER = Path(__file__).parent

app = FastAPI(title="Machine IA – catalogue produits")
app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ["SECRET_KEY"],
    max_age=8 * 3600,      # la session dure 8 heures
    same_site="lax",
)


def connexion():
    return psycopg.connect(PG_DSN, row_factory=dict_row)


# ---------------- Formats des données (vérifiés par Pydantic) ----------------
class TacheLancee(BaseModel):
    tache_id: str
    description: str


class EtatTache(BaseModel):
    tache_id: str
    etat: str
    resultat: dict | None = None


class Identifiants(BaseModel):
    identifiant: str = Field(min_length=1, max_length=50)
    mot_de_passe: str = Field(min_length=1, max_length=200)


class Decision(BaseModel):
    texte: str | None = None


class ValidationLot(BaseModel):
    seuil: float = Field(0.8, ge=0, le=1)


class Saisie(BaseModel):
    attribut: str
    valeur: float = Field(gt=0)


# ---------------- Connexion de l'équipe ----------------
def utilisateur_connecte(request: Request) -> dict:
    u = request.session.get("utilisateur")
    if not u:
        raise HTTPException(401, "Connexion requise")
    return u


@app.get("/connexion", response_class=HTMLResponse)
def page_connexion():
    return (DOSSIER / "connexion.html").read_text(encoding="utf-8")


@app.post("/connexion")
def se_connecter(i: Identifiants, request: Request):
    with connexion() as conn:
        u = conn.execute(
            "SELECT identifiant, nom_affiche, mot_de_passe FROM utilisateurs "
            "WHERE identifiant = %s AND actif",
            (i.identifiant.strip().lower(),),
        ).fetchone()
    if u is None or not verifier(i.mot_de_passe, u["mot_de_passe"]):
        raise HTTPException(401, "Identifiant ou mot de passe incorrect")
    request.session["utilisateur"] = {"identifiant": u["identifiant"], "nom": u["nom_affiche"]}
    return {"ok": True}


@app.get("/deconnexion")
def se_deconnecter(request: Request):
    request.session.clear()
    return RedirectResponse("/connexion")


@app.get("/moi")
def moi(u: dict = Depends(utilisateur_connecte)):
    return u


# ---------------- Santé et pilotage des agents ----------------
@app.get("/sante")
def sante():
    etat = {"api": "ok"}
    try:
        psycopg.connect(PG_DSN, connect_timeout=5).close()
        etat["base"] = "ok"
    except Exception:
        etat["base"] = "injoignable"
    try:
        requests.get(f"{os.environ['OLLAMA_URL']}/api/tags", timeout=5).raise_for_status()
        etat["ollama"] = "ok"
    except Exception:
        etat["ollama"] = "injoignable"
    return etat


@app.post("/agents/controle/{sku}", response_model=TacheLancee)
def controler_un_produit(sku: str):
    t = tasks.agent1_controler.delay(sku)
    return TacheLancee(tache_id=t.id, description=f"IA 1 : contrôle du produit {sku}")


@app.post("/agents/controle-lot", response_model=TacheLancee)
def controler_un_lot(limite: int = Query(10, ge=1, le=2000)):
    t = tasks.agent1_controler_lot.delay(limite)
    return TacheLancee(tache_id=t.id, description=f"IA 1 : contrôle de {limite} produits")


@app.post("/agents/redaction/{sku}", response_model=TacheLancee)
def rediger_un_produit(sku: str, attribut: str = Query("description_fr")):
    t = tasks.agent2_rediger.delay(sku, attribut)
    return TacheLancee(tache_id=t.id, description=f"IA 2 : rédaction de {attribut} pour {sku}")


@app.post("/agents/redaction-lot", response_model=TacheLancee)
def rediger_un_lot(limite: int = Query(10, ge=1, le=5000)):
    t = tasks.agent2_rediger_lot.delay(limite)
    return TacheLancee(tache_id=t.id, description=f"IA 2 : rédaction de {limite} descriptions")


@app.get("/taches/{tache_id}", response_model=EtatTache)
def etat_tache(tache_id: str):
    r = AsyncResult(tache_id, app=celery)
    if r.successful():
        resultat = r.result
    elif r.failed():
        resultat = {"erreur": str(r.result)}
    else:
        resultat = None
    return EtatTache(tache_id=tache_id, etat=r.state, resultat=resultat)


# ---------------- Validation par l'équipe catalogue (connexion obligatoire) ----------------
@app.get("/validation", response_class=HTMLResponse)
def page_validation(request: Request):
    if not request.session.get("utilisateur"):
        return RedirectResponse("/connexion")
    return HTMLResponse((DOSSIER / "validation.html").read_text(encoding="utf-8"))


@app.get("/propositions")
def lister_propositions(statut: str = "en_attente",
                        limite: int = Query(50, ge=1, le=500),
                        u: dict = Depends(utilisateur_connecte)):
    with connexion() as conn:
        return conn.execute(
            """
            SELECT pr.id, pr.sku, p.nom, pr.attribut, pr.valeur_proposee, pr.confiance,
                   pr.statut, pr.cree_le,
                   COALESCE(j.details->'problemes', '[]'::jsonb) AS problemes
            FROM propositions pr
            JOIN produits p ON p.sku = pr.sku
            LEFT JOIN journal_cumulatif j
                   ON j.action = 'proposition_creee'
                  AND (j.details->>'proposition_id')::bigint = pr.id
            WHERE pr.statut = %s
            ORDER BY pr.confiance NULLS FIRST, pr.id
            LIMIT %s
            """,
            (statut, limite),
        ).fetchall()


def _accepter(conn, prop, texte_final, par):
    champ = prop["attribut"]
    if champ not in CHAMPS_TEXTE:
        raise HTTPException(400, "Champ non modifiable")
    conn.execute(
        f"UPDATE produits SET {champ} = %s, maj_le = now() WHERE sku = %s",
        (texte_final, prop["sku"]),
    )
    conn.execute(
        "UPDATE propositions SET statut = 'acceptee', decide_le = now(), decide_par = %s "
        "WHERE id = %s",
        (par, prop["id"]),
    )
    action = ("proposition_acceptee" if texte_final == prop["valeur_proposee"]
              else "proposition_corrigee")
    journaliser(conn, f"equipe:{par}", prop["sku"], champ, action,
                avant=prop["valeur_proposee"], apres=texte_final,
                details={"proposition_id": prop["id"]})
    return action


def _proposition_en_attente(conn, prop_id):
    prop = conn.execute(
        "SELECT * FROM propositions WHERE id = %s AND statut = 'en_attente'", (prop_id,)
    ).fetchone()
    if prop is None:
        raise HTTPException(404, "Proposition introuvable ou déjà traitée")
    return prop


@app.post("/propositions/{prop_id}/accepter")
def accepter(prop_id: int, d: Decision, u: dict = Depends(utilisateur_connecte)):
    with connexion() as conn:
        prop = _proposition_en_attente(conn, prop_id)
        texte = (d.texte or prop["valeur_proposee"]).strip()
        action = _accepter(conn, prop, texte, u["identifiant"])
    return {"id": prop_id, "resultat": action}


@app.post("/propositions/{prop_id}/refuser")
def refuser(prop_id: int, d: Decision, u: dict = Depends(utilisateur_connecte)):
    with connexion() as conn:
        prop = _proposition_en_attente(conn, prop_id)
        conn.execute(
            "UPDATE propositions SET statut = 'refusee', decide_le = now(), decide_par = %s "
            "WHERE id = %s",
            (u["identifiant"], prop_id),
        )
        journaliser(conn, f"equipe:{u['identifiant']}", prop["sku"], prop["attribut"],
                    "proposition_refusee", avant=prop["valeur_proposee"],
                    details={"proposition_id": prop_id})
    return {"id": prop_id, "resultat": "proposition_refusee"}


@app.post("/propositions/accepter-lot")
def accepter_lot(v: ValidationLot, u: dict = Depends(utilisateur_connecte)):
    with connexion() as conn:
        props = conn.execute(
            """
            SELECT pr.* FROM propositions pr
            JOIN journal_cumulatif j
              ON j.action = 'proposition_creee'
             AND (j.details->>'proposition_id')::bigint = pr.id
            WHERE pr.statut = 'en_attente'
              AND pr.confiance >= %s
              AND jsonb_array_length(COALESCE(j.details->'problemes', '[]'::jsonb)) = 0
            """,
            (v.seuil,),
        ).fetchall()
        for prop in props:
            _accepter(conn, prop, prop["valeur_proposee"], u["identifiant"])
    return {"acceptees": len(props)}


@app.get("/a-completer")
def a_completer(limite: int = Query(100, ge=1, le=2000),
                u: dict = Depends(utilisateur_connecte)):
    with connexion() as conn:
        return conn.execute(
            """
            SELECT DISTINCT ON (j.produit_sku, j.attribut)
                   j.produit_sku AS sku, p.nom, j.attribut, j.details->>'probleme' AS probleme
            FROM journal_cumulatif j
            JOIN produits p ON p.sku = j.produit_sku
            WHERE j.action = 'anomalie_detectee'
              AND j.attribut IN ('prix', 'poids_g')
              AND ((j.attribut = 'prix' AND (p.prix IS NULL OR p.prix <= 0))
                OR (j.attribut = 'poids_g' AND (p.poids_g IS NULL OR p.poids_g <= 0)))
            ORDER BY j.produit_sku, j.attribut, j.id DESC
            LIMIT %s
            """,
            (limite,),
        ).fetchall()


@app.post("/produits/{sku}/saisie")
def saisir(sku: str, s: Saisie, u: dict = Depends(utilisateur_connecte)):
    if s.attribut not in CHAMPS_SAISIE:
        raise HTTPException(400, "Seuls le prix et le poids peuvent être saisis ici")
    with connexion() as conn:
        p = conn.execute(f"SELECT {s.attribut} FROM produits WHERE sku = %s", (sku,)).fetchone()
        if p is None:
            raise HTTPException(404, "Produit introuvable")
        conn.execute(
            f"UPDATE produits SET {s.attribut} = %s, maj_le = now() WHERE sku = %s",
            (s.valeur, sku),
        )
        avant = p[s.attribut]
        journaliser(conn, f"equipe:{u['identifiant']}", sku, s.attribut, "valeur_saisie_equipe",
                    avant=None if avant is None else str(avant), apres=str(s.valeur))
    return {"sku": sku, "attribut": s.attribut, "valeur": s.valeur}



# ---------------- Export du catalogue corrigé ----------------
@app.get("/export/catalogue.csv")
def export_catalogue(complets: bool = False):
    import csv
    import io

    from fastapi.responses import StreamingResponse

    colonnes = ["sku", "nom", "famille", "categorie", "description_fr",
                "description_en", "poids_g", "prix", "maj_le"]
    requete = "SELECT " + ", ".join(colonnes) + " FROM produits"
    if complets:
        requete += (" WHERE description_fr IS NOT NULL AND description_en IS NOT NULL"
                    " AND poids_g > 0 AND prix > 0")
    requete += " ORDER BY sku"
    with connexion() as conn:
        lignes = conn.execute(requete).fetchall()

    tampon = io.StringIO()
    tampon.write("\ufeff")  # pour qu'Excel affiche bien les accents
    ecrivain = csv.DictWriter(tampon, fieldnames=colonnes, delimiter=";")
    ecrivain.writeheader()
    ecrivain.writerows(lignes)
    return StreamingResponse(
        iter([tampon.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=catalogue_corrige.csv"},
    )




# ---------------- Données pour Power BI (protégées par une clé) ----------------
from fastapi import Header
import secrets as _secrets


def cle_powerbi(x_api_key: str | None = Header(default=None)):
    attendue = os.environ.get("API_KEY_POWERBI", "")
    if not x_api_key or not attendue or not _secrets.compare_digest(x_api_key, attendue):
        raise HTTPException(401, "Clé d'API invalide ou absente")


COMPLETUDE_SQL = (
    "((description_fr IS NOT NULL)::int + (description_en IS NOT NULL)::int"
    " + ((poids_g > 0) IS TRUE)::int + ((prix > 0) IS TRUE)::int) * 25"
)


@app.get("/powerbi/resume", dependencies=[Depends(cle_powerbi)])
def powerbi_resume():
    with connexion() as conn:
        res = conn.execute(
            f"""
            SELECT count(*) AS produits,
                   round(avg({COMPLETUDE_SQL}), 1) AS completude_moyenne,
                   count(*) FILTER (WHERE description_fr IS NOT NULL AND description_en IS NOT NULL
                                    AND poids_g > 0 AND prix > 0) AS fiches_completes,
                   count(*) FILTER (WHERE description_fr IS NULL) AS sans_description_fr,
                   count(*) FILTER (WHERE description_en IS NULL) AS sans_description_en,
                   count(*) FILTER (WHERE (poids_g > 0) IS NOT TRUE) AS sans_poids,
                   count(*) FILTER (WHERE (prix > 0) IS NOT TRUE) AS sans_prix
            FROM produits
            """
        ).fetchone()
        props = conn.execute(
            """
            SELECT count(*) FILTER (WHERE statut = 'en_attente') AS propositions_en_attente,
                   count(*) FILTER (WHERE statut = 'acceptee') AS propositions_acceptees,
                   count(*) FILTER (WHERE statut = 'refusee') AS propositions_refusees
            FROM propositions
            """
        ).fetchone()
        controles = conn.execute(
            "SELECT count(DISTINCT produit_sku) AS produits_controles FROM journal_cumulatif "
            "WHERE action = 'controle_effectue'"
        ).fetchone()
    decidees = props["propositions_acceptees"] + props["propositions_refusees"]
    taux = round(100 * props["propositions_acceptees"] / decidees, 1) if decidees else None
    return {**res, **props, **controles, "taux_acceptation": taux}


@app.get("/powerbi/produits", dependencies=[Depends(cle_powerbi)])
def powerbi_produits():
    with connexion() as conn:
        return conn.execute(
            f"""
            SELECT sku, nom, famille, categorie,
                   (description_fr IS NOT NULL) AS a_description_fr,
                   (description_en IS NOT NULL) AS a_description_en,
                   ((poids_g > 0) IS TRUE) AS a_poids,
                   ((prix > 0) IS TRUE) AS a_prix,
                   {COMPLETUDE_SQL} AS completude,
                   completude AS completude_akeneo,
                   maj_le
            FROM produits ORDER BY sku
            """
        ).fetchall()


@app.get("/powerbi/corrections", dependencies=[Depends(cle_powerbi)])
def powerbi_corrections():
    with connexion() as conn:
        return conn.execute(
            """
            SELECT pr.id, pr.sku, p.nom, p.famille, pr.attribut, pr.ia, pr.confiance,
                   pr.statut, pr.cree_le, pr.decide_le, pr.decide_par
            FROM propositions pr JOIN produits p ON p.sku = pr.sku
            ORDER BY pr.id
            """
        ).fetchall()


@app.get("/powerbi/activite", dependencies=[Depends(cle_powerbi)])
def powerbi_activite():
    with connexion() as conn:
        return conn.execute(
            """
            SELECT (horodatage AT TIME ZONE 'Europe/Paris')::date AS jour,
                   CASE WHEN acteur LIKE 'equipe:%%' THEN 'equipe' ELSE acteur END AS acteur,
                   action,
                   count(*) AS nombre
            FROM journal_cumulatif
            GROUP BY 1, 2, 3
            ORDER BY 1, 2, 3
            """
        ).fetchall()


# ---------------- Pages CatalogAI (maquettes) ----------------
from app.routes_catalogai import router as router_catalogai
app.include_router(router_catalogai)
