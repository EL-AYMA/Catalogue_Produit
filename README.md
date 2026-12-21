# CatalogAI

Fiabilisation et enrichissement automatique d'un catalogue produits grâce à des agents d'IA générative.

## Contenu du projet
- `app/` : API FastAPI, agents IA (Celery), pages web
- `bdd/` : base de données PostgreSQL (VM1)
- `docker-compose.yml` : lancement des services de la machine IA (VM2)

## Démarrage
1. Copier `.env.example` en `.env`
2. Remplacer chaque `CHANGER_MOI` par ses propres valeurs
3. Lancer `docker compose up -d`
