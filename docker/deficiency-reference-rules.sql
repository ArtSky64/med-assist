BEGIN;

ALTER TABLE public.deficiency_rules
    ADD COLUMN IF NOT EXISTS threshold_source text NOT NULL DEFAULT 'fixed',
    ALTER COLUMN threshold_value DROP NOT NULL,
    ALTER COLUMN unit DROP NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.deficiency_rules'::regclass
          AND conname = 'deficiency_rules_threshold_source_check'
    ) THEN
        ALTER TABLE public.deficiency_rules ADD CONSTRAINT deficiency_rules_threshold_source_check
        CHECK (
            (threshold_source = 'fixed' AND threshold_value IS NOT NULL AND unit IS NOT NULL)
            OR (threshold_source = 'ref_min' AND condition_operator = 'lt'
                AND threshold_value IS NULL AND threshold_max IS NULL)
        );
    END IF;
END;
$$;

COMMIT;
