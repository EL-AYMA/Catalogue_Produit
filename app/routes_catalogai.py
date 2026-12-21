"""Routes des pages CatalogAI (maquettes) : pages HTML, style et script communs.

Ce fichier est séparé de main.py pour que le travail sur les maquettes
ne modifie pas les routes existantes (validation, agents, Power BI).
Les pages et leurs données (adresses /api/...) seront ajoutées ici, page par page.
"""
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

DOSSIER = Path(__file__).parent
router = APIRouter()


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
