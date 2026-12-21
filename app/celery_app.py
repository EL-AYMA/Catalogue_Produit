import os

from celery import Celery
from celery.schedules import crontab

celery = Celery(
    "orchestrateur",
    broker=os.environ["REDIS_URL"],
    backend=os.environ["REDIS_URL"],
    include=["app.tasks"],
)

# Chaque agent a sa file d'attente
celery.conf.task_routes = {
    "app.tasks.agent1_*": {"queue": "fiabilisation"},
    "app.tasks.agent2_*": {"queue": "enrichissement"},
}

# Le réveil : le travail de nuit, à l'heure de Paris
celery.conf.timezone = "Europe/Paris"
celery.conf.beat_schedule = {
    "controle-de-nuit": {
        "task": "app.tasks.agent1_controler_lot",
        "schedule": crontab(hour=1, minute=0),
        "args": (int(os.environ.get("LOT_CONTROLE_NUIT", 200)),),
    },
    "redaction-de-nuit": {
        "task": "app.tasks.agent2_rediger_lot",
        "schedule": crontab(hour=3, minute=0),
        "args": (int(os.environ.get("LOT_REDACTION_NUIT", 40)),),
    },
}

