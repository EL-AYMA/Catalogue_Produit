-- 1. Base de données et utilisateur dédié à la machine IA
CREATE DATABASE catalogue;
CREATE ROLE app_ia LOGIN PASSWORD 'CHANGER_MOI';
GRANT CONNECT ON DATABASE catalogue TO app_ia;

\c catalogue

-- 2. Le catalogue produits
CREATE TABLE produits (
    sku            VARCHAR(100) PRIMARY KEY,
    nom            TEXT NOT NULL,
    famille        VARCHAR(150),
    marque         VARCHAR(150),
    categorie      VARCHAR(150),
    description_fr TEXT,
    description_en TEXT,
    poids_g        NUMERIC,
    prix           NUMERIC,
    attributs      JSONB,
    completude     INTEGER,
    maj_le         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 3. Les propositions des IA, en attente de validation
CREATE TABLE propositions (
    id              BIGSERIAL PRIMARY KEY,
    sku             VARCHAR(100) NOT NULL REFERENCES produits(sku),
    attribut        VARCHAR(100) NOT NULL,
    valeur_avant    TEXT,
    valeur_proposee TEXT NOT NULL,
    ia              VARCHAR(30)  NOT NULL,
    confiance       NUMERIC,
    statut          VARCHAR(20)  NOT NULL DEFAULT 'en_attente',
    cree_le         TIMESTAMPTZ  NOT NULL DEFAULT now(),
    decide_le       TIMESTAMPTZ,
    decide_par      VARCHAR(100)
);
CREATE INDEX idx_propositions_statut ON propositions(statut);

-- 4. Le journal cumulatif (ajout seul)
CREATE TABLE journal_cumulatif (
    id            BIGSERIAL PRIMARY KEY,
    horodatage    TIMESTAMPTZ NOT NULL DEFAULT now(),
    acteur        VARCHAR(50)  NOT NULL,
    produit_sku   VARCHAR(100) NOT NULL,
    attribut      VARCHAR(100),
    action        VARCHAR(40)  NOT NULL,
    valeur_avant  TEXT,
    valeur_apres  TEXT,
    details       JSONB
);

CREATE FUNCTION journal_interdit_modif() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Le journal cumulatif est en ajout seul : modification et suppression interdites';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER journal_append_only
    BEFORE UPDATE OR DELETE ON journal_cumulatif
    FOR EACH ROW EXECUTE FUNCTION journal_interdit_modif();

-- 5. Droits de la machine IA (le strict nécessaire)
GRANT SELECT, INSERT, UPDATE ON produits, propositions TO app_ia;
GRANT SELECT, INSERT ON journal_cumulatif TO app_ia;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO app_ia;
