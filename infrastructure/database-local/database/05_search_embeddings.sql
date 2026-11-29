CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

ALTER TABLE public.indicator_dict ADD COLUMN IF NOT EXISTS embedding public.vector(1024);
ALTER TABLE public.deficiency_rules ADD COLUMN IF NOT EXISTS embedding public.vector(1024);
ALTER TABLE public.indicator_dict ADD COLUMN IF NOT EXISTS embedding_fingerprint text;
ALTER TABLE public.deficiency_rules ADD COLUMN IF NOT EXISTS embedding_fingerprint text;
