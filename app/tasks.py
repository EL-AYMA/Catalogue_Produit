import json
import os
import re

import psycopg
import requests
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, ValidationError

from app.celery_app import celery

OLLAMA = os.environ["OLLAMA_URL"]
PG_DSN = os.environ["PG_DSN"]
MODELE_CONTROLEUR = os.environ.get("MODELE_CONTROLEUR", "qwen2.5:3b")
MODELE_REDACTEUR = os.environ.get("MODELE_REDACTEUR", "mistral")


# ---------- Formats attendus des réponses des IA (vérifiés par Pydantic) ----------
class Incoherence(BaseModel):
    attribut: str
    probleme: str


class AvisControleur(BaseModel):
    incoherences: list[Incoherence] = []


class Redaction(BaseModel):
    description: str = Field(min_length=20, max_length=2000)
    confiance: float = Field(default=0.5, ge=0, le=1)


# ---------- Outils ----------
def connexion():
    return psycopg.connect(PG_DSN, row_factory=dict_row)


def demander_ollama(modele, systeme, question):
    """Envoie une question à une IA d'Ollama et renvoie sa réponse JSON."""
    r = requests.post(
        f"{OLLAMA}/api/chat",
        json={
            "model": modele,
            "messages": [
                {"role": "system", "content": systeme},
                {"role": "user", "content": question},
            ],
            "format": "json",
            "stream": False,
            "options": {"temperature": 0.1},
        },
        timeout=600,
    )
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"])


def journaliser(conn, acteur, sku, attribut, action, avant=None, apres=None, details=None):
    conn.execute(
        "INSERT INTO journal_cumulatif "
        "(acteur, produit_sku, attribut, action, valeur_avant, valeur_apres, details) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (acteur, sku, attribut, action, avant, apres, Jsonb(details or {})),
    )


# =====================================================================
#                      IA 1 : LE CONTRÔLEUR (Qwen)
# =====================================================================
def regles_fixes(p):
    """Renvoie (attribut, problème, rédigeable par l'IA 2, source)."""
    anomalies = []
    if not p["description_fr"]:
        anomalies.append(("description_fr", "Description française manquante", True, "regle"))
    if not p["description_en"]:
        anomalies.append(("description_en", "Description anglaise manquante", True, "regle"))
    if p["poids_g"] is None:
        anomalies.append(("poids_g", "Poids manquant", False, "regle"))
    elif p["poids_g"] <= 0:
        anomalies.append(("poids_g", "Poids nul ou négatif", False, "regle"))
    if p["prix"] is None:
        anomalies.append(("prix", "Prix manquant", False, "regle"))
    elif p["prix"] <= 0:
        anomalies.append(("prix", "Prix nul ou négatif", False, "regle"))
    return anomalies


SYSTEME_CONTROLEUR = (
    "Tu es contrôleur qualité d'un catalogue e-commerce. "
    "Tu réponds uniquement en JSON, en français."
)


def controle_ia(p):
    fiche = {
        "nom": p["nom"],
        "marque": p["marque"],
        "famille": p["famille"],
        "categorie": p["categorie"],
        "poids_g": float(p["poids_g"]) if p["poids_g"] is not None else None,
        "prix": float(p["prix"]) if p["prix"] is not None else None,
    }
    question = (
        "Voici une fiche produit :\n"
        + json.dumps(fiche, ensure_ascii=False)
        + "\n\nSignale uniquement les incohérences évidentes : catégorie ou famille "
        "qui ne correspond pas au nom du produit, poids ou prix invraisemblable "
        "pour ce type de produit. Ne signale pas les valeurs manquantes (null). "
        'Réponds au format {"incoherences": [{"attribut": "...", "probleme": "..."}]}. '
        "Si tout est cohérent, renvoie une liste vide."
    )
    try:
        avis = AvisControleur.model_validate(
            demander_ollama(MODELE_CONTROLEUR, SYSTEME_CONTROLEUR, question)
        )
    except (ValidationError, ValueError, KeyError):
        return []
    return [(i.attribut, i.probleme, False, "ia") for i in avis.incoherences]


@celery.task(name="app.tasks.agent1_controler")
def agent1_controler(sku):
    """IA 1 : contrôle une fiche et note les problèmes dans le journal."""
    with connexion() as conn:
        p = conn.execute("SELECT * FROM produits WHERE sku = %s", (sku,)).fetchone()
        if p is None:
            return {"sku": sku, "erreur": "produit introuvable"}

        anomalies = regles_fixes(p) + controle_ia(p)
        for attribut, probleme, redigeable, source in anomalies:
            avant = p.get(attribut)
            journaliser(
                conn, "ia_controleur", sku, attribut, "anomalie_detectee",
                avant=None if avant is None else str(avant),
                details={"probleme": probleme, "source": source, "a_rediger": redigeable},
            )
        journaliser(conn, "ia_controleur", sku, None, "controle_effectue",
                    details={"nb_anomalies": len(anomalies)})

    return {
        "sku": sku,
        "nom": p["nom"],
        "a_rediger_par_ia2": [a[0] for a in anomalies if a[2]],
        "pour_equipe_catalogue": [f"{a[0]} : {a[1]}" for a in anomalies if not a[2]],
    }


@celery.task(name="app.tasks.agent1_controler_lot")
def agent1_controler_lot(limite=10):
    """Envoie au contrôle les fiches les moins complètes en premier."""
    with connexion() as conn:
        lignes = conn.execute(
            """
            SELECT p.sku FROM produits p
            WHERE NOT EXISTS (
                SELECT 1 FROM journal_cumulatif j
                WHERE j.produit_sku = p.sku AND j.action = 'controle_effectue'
                  AND j.horodatage >= p.maj_le)
            ORDER BY p.completude NULLS FIRST, p.sku
            LIMIT %s
            """,
            (limite,),
        ).fetchall()
    for ligne in lignes:
        agent1_controler.delay(ligne["sku"])
    return {"produits_envoyes": len(lignes)}


# =====================================================================
#                      IA 2 : LE RÉDACTEUR (Mistral)
# =====================================================================
LANGUES = {"description_fr": "en français", "description_en": "en anglais"}

ATTRIBUTS_IGNORES = {"name", "description", "price", "weight", "sku", "picture", "image"}

SYSTEME_REDACTEUR = (
    "Tu es rédacteur pour un site e-commerce. Tu écris des descriptions produits "
    "claires et factuelles. Tu n'inventes JAMAIS de caractéristique, de chiffre "
    "ou d'avantage absent des données fournies. Tu réponds uniquement en JSON."
)


def caracteristiques(attributs):
    """Extrait les caractéristiques simples d'une fiche (15 au maximum)."""
    res = {}
    for code, valeurs in (attributs or {}).items():
        if code in ATTRIBUTS_IGNORES or not valeurs:
            continue
        data = valeurs[0].get("data")
        if data is False:
            continue
        if isinstance(data, (str, int, float, bool)) and data != "":
            if isinstance(data, str) and len(data) > 80:
                continue
            res[code] = data
        elif isinstance(data, dict) and data.get("amount") not in (None, ""):
            res[code] = f"{data['amount']} {data.get('unit', '')}".strip()
        if len(res) >= 15:
            break
    return res


# ---------- Le garde-fou : nos propres vérifications ----------
def mots_cles_du_nom(nom):
    """La marque et les numéros de modèle (mots contenant un chiffre)."""
    principal = nom.split("+")[0]
    mots = re.findall(r"[\w-]+", principal)
    cles = [m for m in mots if any(c.isdigit() for c in m)]
    if mots:
        cles.insert(0, mots[0])
    return cles


def verifier(p, texte, nb_caracteristiques):
    """Renvoie (confiance calculée, liste des problèmes)."""
    problemes = []
    confiance = 1.0
    texte_min = texte.lower()
    manquants = [m for m in mots_cles_du_nom(p["nom"]) if m.lower() not in texte_min]
    if manquants:
        problemes.append(f"nom du produit déformé (absent : {', '.join(manquants)})")
        confiance -= 0.4
    nb_mots = len(texte.split())
    if nb_mots < 40:
        problemes.append(f"description trop courte ({nb_mots} mots)")
        confiance -= 0.2
    elif nb_mots > 130:
        problemes.append(f"description trop longue ({nb_mots} mots)")
        confiance -= 0.2
    if nb_caracteristiques < 3:
        problemes.append("fiche pauvre en informations")
        confiance -= 0.2
    return round(max(confiance, 0.1), 2), problemes


def rediger(p, attribut):
    carac = caracteristiques(p["attributs"])
    donnees = {
        "nom": p["nom"],
        "marque": p["marque"],
        "famille": p["famille"],
        "categorie": p["categorie"],
        "caracteristiques": carac,
    }
    if attribut == "description_fr" and p["description_en"]:
        donnees["description_anglaise_existante"] = p["description_en"]

    question = (
        f"Rédige une description {LANGUES[attribut]} de 50 à 90 mots pour ce produit, "
        "à partir UNIQUEMENT de ces données :\n"
        + json.dumps(donnees, ensure_ascii=False)
        + f"\n\nUtilise le nom exact du produit : « {p['nom']} ». "
        "N'ajoute aucune caractéristique ni aucun chiffre absent des données. "
        "Ton clair et commercial, sans exagération. "
        "Ne mentionne jamais ce que le produit ne fait pas. "
        'Réponds au format {"description": "...", "confiance": 0.0 à 1.0}.'
    )

    meilleure = None
    for essai in (1, 2):
        try:
            redaction = Redaction.model_validate(
                demander_ollama(MODELE_REDACTEUR, SYSTEME_REDACTEUR, question)
            )
        except (ValidationError, ValueError, KeyError):
            continue
        confiance, problemes = verifier(p, redaction.description, len(carac))
        resultat = {
            "description": redaction.description,
            "confiance": confiance,
            "confiance_ia": redaction.confiance,
            "problemes": problemes,
            "essais": essai,
        }
        if meilleure is None or confiance > meilleure["confiance"]:
            meilleure = resultat
        if not problemes:
            break
        # On explique son erreur à l'IA avant de lui redemander
        question += (
            "\n\nTa réponse précédente posait ces problèmes : "
            + "; ".join(problemes)
            + ". Corrige-les."
        )
    return meilleure


@celery.task(name="app.tasks.agent2_rediger")
def agent2_rediger(sku, attribut):
    """IA 2 : rédige une description, la vérifie et l'enregistre comme proposition."""
    if attribut not in LANGUES:
        return {"sku": sku, "erreur": f"attribut non rédigeable : {attribut}"}

    with connexion() as conn:
        p = conn.execute("SELECT * FROM produits WHERE sku = %s", (sku,)).fetchone()
        if p is None:
            return {"sku": sku, "erreur": "produit introuvable"}
        if p[attribut]:
            return {"sku": sku, "attribut": attribut, "info": "déjà renseigné"}
        deja = conn.execute(
            "SELECT 1 FROM propositions WHERE sku = %s AND attribut = %s "
            "AND statut IN ('en_attente', 'acceptee')",
            (sku, attribut),
        ).fetchone()
        if deja:
            return {"sku": sku, "attribut": attribut, "info": "proposition déjà existante"}

        r = rediger(p, attribut)
        if r is None:
            journaliser(conn, "ia_redacteur", sku, attribut, "redaction_echouee",
                        details={"modele": MODELE_REDACTEUR})
            return {"sku": sku, "attribut": attribut, "erreur": "réponse de l'IA invalide"}

        prop = conn.execute(
            "INSERT INTO propositions (sku, attribut, valeur_avant, valeur_proposee, ia, confiance) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (sku, attribut, None, r["description"], "ia_redacteur", r["confiance"]),
        ).fetchone()
        journaliser(
            conn, "ia_redacteur", sku, attribut, "proposition_creee",
            apres=r["description"],
            details={
                "proposition_id": prop["id"],
                "confiance": r["confiance"],
                "confiance_ia": r["confiance_ia"],
                "problemes": r["problemes"],
                "essais": r["essais"],
                "modele": MODELE_REDACTEUR,
            },
        )

    return {"sku": sku, "attribut": attribut, "proposition_id": prop["id"], **r}


@celery.task(name="app.tasks.agent2_rediger_lot")
def agent2_rediger_lot(limite=10):
    """Reprend dans le journal les descriptions signalées par l'IA 1."""
    with connexion() as conn:
        lignes = conn.execute(
            """
            SELECT DISTINCT j.produit_sku AS sku, j.attribut
            FROM journal_cumulatif j
            WHERE j.action = 'anomalie_detectee'
              AND (j.details->>'a_rediger')::boolean
              AND NOT EXISTS (
                  SELECT 1 FROM propositions pr
                  WHERE pr.sku = j.produit_sku AND pr.attribut = j.attribut
                    AND pr.statut IN ('en_attente', 'acceptee'))
            ORDER BY 1, 2
            LIMIT %s
            """,
            (limite,),
        ).fetchall()
    for ligne in lignes:
        agent2_rediger.delay(ligne["sku"], ligne["attribut"])
    return {"redactions_envoyees": len(lignes)}
