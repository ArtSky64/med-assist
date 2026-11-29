CREATE INDEX IF NOT EXISTS idx_lab_results_indicator_history
    ON public.lab_results (user_id, indicator_code, btrim(unit), measured_at, id)
    WHERE is_confirmed_by_user AND value IS NOT NULL AND measured_at IS NOT NULL;
