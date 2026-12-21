"""Création ou mise à jour d'un compte de l'équipe catalogue."""
import getpass
import os
import sys

import psycopg

from app.securite import hacher


def main():
    identifiant = input("Identifiant (ex. marie.dupont) : ").strip().lower()
    nom = input("Nom affiché (ex. Marie Dupont) : ").strip()
    mdp = getpass.getpass("Mot de passe (8 caractères minimum) : ")
    if len(mdp) < 8 or mdp != getpass.getpass("Confirmez le mot de passe : "):
        print("Mots de passe différents ou trop courts. Rien n'a été enregistré.")
        sys.exit(1)
    with psycopg.connect(os.environ["PG_DSN"]) as conn:
        conn.execute(
            "INSERT INTO utilisateurs (identifiant, nom_affiche, mot_de_passe) "
            "VALUES (%s, %s, %s) ON CONFLICT (identifiant) DO UPDATE "
            "SET nom_affiche = EXCLUDED.nom_affiche, mot_de_passe = EXCLUDED.mot_de_passe",
            (identifiant, nom, hacher(mdp)),
        )
    print(f"Compte « {identifiant} » enregistré.")


if __name__ == "__main__":
    main()
