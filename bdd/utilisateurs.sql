CREATE TABLE utilisateurs (
    id           SERIAL PRIMARY KEY,
    identifiant  VARCHAR(50)  UNIQUE NOT NULL,
    nom_affiche  VARCHAR(100) NOT NULL,
    mot_de_passe TEXT NOT NULL,
    actif        BOOLEAN NOT NULL DEFAULT true,
    cree_le      TIMESTAMPTZ NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE ON utilisateurs TO app_ia;
GRANT USAGE ON SEQUENCE utilisateurs_id_seq TO app_ia;
