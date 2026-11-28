
BEGIN;

INSERT INTO public.lab_templates (code, name, description)
VALUES
    ('basic', 'Базовый ОАК',
     'Проектный шаблон: HCT, HGB, RBC, PLT, WBC.'),
    ('extended', 'Расширенный ОАК',
     'Проектный шаблон: HCT, HGB, RBC, PLT, WBC, MCV, MCH, MCHC и RDW. Конкретный вариант RDW необходимо согласовать с парсером.')
ON CONFLICT (code) DO UPDATE
SET name = EXCLUDED.name,
    description = EXCLUDED.description,
    is_active = true
WHERE lab_templates.name IS DISTINCT FROM EXCLUDED.name
   OR lab_templates.description IS DISTINCT FROM EXCLUDED.description
   OR lab_templates.is_active IS DISTINCT FROM true;


WITH seed (
    indicator_code, ru_name, en_name, short_name,
    synonyms, default_unit, description, category
) AS (
    VALUES
    ('HGB', 'Гемоглобин', 'Hemoglobin', 'HGB',
     ARRAY['Hb', 'гемоглобин']::TEXT[], 'г/л',
     'Концентрация гемоглобина в крови.', 'cbc'),

    ('RBC', 'Эритроциты', 'Red blood cell count', 'RBC',
     ARRAY['эритроциты']::TEXT[], '×10¹²/л',
     'Количество эритроцитов в единице объёма крови.', 'cbc'),

    ('HCT', 'Гематокрит', 'Hematocrit', 'HCT',
     ARRAY['гематокрит']::TEXT[], '%',
     'Доля объёма цельной крови, приходящаяся на эритроциты.', 'cbc'),

    ('PLT', 'Тромбоциты', 'Platelet count', 'PLT',
     ARRAY['тромбоциты']::TEXT[], '×10⁹/л',
     'Количество тромбоцитов в единице объёма крови.', 'cbc'),

    ('WBC', 'Лейкоциты', 'White blood cell count', 'WBC',
     ARRAY['лейкоциты']::TEXT[], '×10⁹/л',
     'Общее количество лейкоцитов в единице объёма крови.', 'cbc'),

    ('RDW', 'Распределение эритроцитов по объёму', 'Red cell distribution width', 'RDW',
     ARRAY[]::TEXT[], NULL,
     'Общий код RDW из контракта парсера. Если бланк различает RDW-CV и RDW-SD, используйте соответствующий отдельный код.', 'cbc'),

    ('MCV', 'Средний объём эритроцита', 'Mean corpuscular volume', 'MCV',
     ARRAY['средний объем эритроцита', 'средний объём эритроцита']::TEXT[], 'фл',
     'Средний объём эритроцитов.', 'cbc'),

    ('MCH', 'Среднее содержание гемоглобина в эритроците',
     'Mean corpuscular hemoglobin', 'MCH',
     ARRAY['среднее содержание гемоглобина в эритроците']::TEXT[], 'пг',
     'Среднее количество гемоглобина в одном эритроците.', 'cbc'),

    ('MCHC', 'Средняя концентрация гемоглобина в эритроцитах',
     'Mean corpuscular hemoglobin concentration', 'MCHC',
     ARRAY['средняя концентрация гемоглобина в эритроцитах']::TEXT[], 'г/л',
     'Средняя концентрация гемоглобина в объёме эритроцитов.', 'cbc'),

    ('RDW_CV', 'Распределение эритроцитов по объёму, коэффициент вариации',
     'Red cell distribution width, CV', 'RDW-CV',
     ARRAY['RDW-CV']::TEXT[], '%',
     'Относительный показатель неоднородности объёмов эритроцитов.', 'cbc'),

    ('RDW_SD', 'Ширина распределения эритроцитов по объёму',
     'Red cell distribution width, SD', 'RDW-SD',
     ARRAY['RDW-SD']::TEXT[], 'фл',
     'Показатель ширины распределения объёмов эритроцитов.', 'cbc'),

    ('MPV', 'Средний объём тромбоцита', 'Mean platelet volume', 'MPV',
     ARRAY['средний объем тромбоцита', 'средний объём тромбоцита']::TEXT[], 'фл',
     'Средний объём тромбоцитов.', 'cbc'),

    ('NEUT_ABS', 'Нейтрофилы, абсолютное количество', 'Neutrophil count', 'NEUT#',
     ARRAY['NEUT#', 'NEU#', 'нейтрофилы абсолютные']::TEXT[], '×10⁹/л',
     'Абсолютное количество нейтрофилов.', 'cbc_differential'),

    ('NEUT_PCT', 'Нейтрофилы, относительное количество', 'Neutrophil percentage', 'NEUT%',
     ARRAY['NEUT%', 'NEU%', 'нейтрофилы относительные']::TEXT[], '%',
     'Доля нейтрофилов среди лейкоцитов.', 'cbc_differential'),

    ('LYMPH_ABS', 'Лимфоциты, абсолютное количество', 'Lymphocyte count', 'LYMPH#',
     ARRAY['LYMPH#', 'LYM#', 'лимфоциты абсолютные']::TEXT[], '×10⁹/л',
     'Абсолютное количество лимфоцитов.', 'cbc_differential'),

    ('LYMPH_PCT', 'Лимфоциты, относительное количество', 'Lymphocyte percentage', 'LYMPH%',
     ARRAY['LYMPH%', 'LYM%', 'лимфоциты относительные']::TEXT[], '%',
     'Доля лимфоцитов среди лейкоцитов.', 'cbc_differential'),

    ('MONO_ABS', 'Моноциты, абсолютное количество', 'Monocyte count', 'MONO#',
     ARRAY['MONO#', 'MON#', 'моноциты абсолютные']::TEXT[], '×10⁹/л',
     'Абсолютное количество моноцитов.', 'cbc_differential'),

    ('MONO_PCT', 'Моноциты, относительное количество', 'Monocyte percentage', 'MONO%',
     ARRAY['MONO%', 'MON%', 'моноциты относительные']::TEXT[], '%',
     'Доля моноцитов среди лейкоцитов.', 'cbc_differential'),

    ('EOS_ABS', 'Эозинофилы, абсолютное количество', 'Eosinophil count', 'EOS#',
     ARRAY['EOS#', 'эозинофилы абсолютные']::TEXT[], '×10⁹/л',
     'Абсолютное количество эозинофилов.', 'cbc_differential'),

    ('EOS_PCT', 'Эозинофилы, относительное количество', 'Eosinophil percentage', 'EOS%',
     ARRAY['EOS%', 'эозинофилы относительные']::TEXT[], '%',
     'Доля эозинофилов среди лейкоцитов.', 'cbc_differential'),

    ('BASO_ABS', 'Базофилы, абсолютное количество', 'Basophil count', 'BASO#',
     ARRAY['BASO#', 'BAS#', 'базофилы абсолютные']::TEXT[], '×10⁹/л',
     'Абсолютное количество базофилов.', 'cbc_differential'),

    ('BASO_PCT', 'Базофилы, относительное количество', 'Basophil percentage', 'BASO%',
     ARRAY['BASO%', 'BAS%', 'базофилы относительные']::TEXT[], '%',
     'Доля базофилов среди лейкоцитов.', 'cbc_differential'),

    ('FERRITIN', 'Ферритин', 'Ferritin', 'Ferritin',
     ARRAY['ферритин', 'ferritin']::TEXT[], NULL,
     'Показатель для ручного добавления. Единицу и референс брать из бланка.', 'iron_studies'),

    ('IRON', 'Железо', 'Iron', 'Fe',
     ARRAY['железо', 'iron', 'fe']::TEXT[], NULL,
     'Показатель для ручного добавления. Единицу и референс брать из бланка.', 'iron_studies'),

    ('B12', 'Витамин B12', 'Vitamin B12', 'B12',
     ARRAY['витамин b12', 'цианокобаламин', 'cobalamin']::TEXT[], NULL,
     'Показатель для ручного добавления. Единицу и референс брать из бланка.', 'vitamins'),

    ('FOLATE', 'Фолат', 'Folate', 'Folate',
     ARRAY['фолат', 'фолиевая кислота', 'folic acid']::TEXT[], NULL,
     'Показатель для ручного добавления. Единицу и референс брать из бланка.', 'vitamins'),

    ('VITAMIN_D', 'Витамин D', 'Vitamin D', '25(OH)D',
     ARRAY['витамин d', '25-oh vitamin d', '25(oh)d']::TEXT[], NULL,
     'Показатель для ручного добавления. Единицу и референс брать из бланка.', 'vitamins'),

    ('TSH', 'Тиреотропный гормон', 'Thyroid-stimulating hormone', 'TSH',
     ARRAY['ттг', 'тиреотропный гормон', 'thyrotropin']::TEXT[], NULL,
     'Показатель для ручного добавления. Единицу и референс брать из бланка.', 'thyroid')
)
INSERT INTO public.indicator_dict (
    indicator_code, ru_name, en_name, short_name,
    synonyms, default_unit, description, simple_explanation,
    category, ref_min, ref_max, ref_note
)
SELECT
    indicator_code, ru_name, en_name, short_name,
    synonyms, default_unit, description, description,
    category, NULL, NULL,
    CASE
        WHEN indicator_code IN ('RDW_CV', 'RDW_SD')
            THEN 'Не смешивать RDW-CV и RDW-SD. Код RDW исходного контракта требует согласования. Использовать применимый референс из бланка.'
        WHEN category = 'cbc_differential'
            THEN 'Абсолютные и относительные результаты различаются. Использовать применимый референс и единицу из бланка.'
        ELSE 'Использовать применимый референс из бланка. Единица по умолчанию не заменяет единицу результата.'
    END
FROM seed
ON CONFLICT (indicator_code) DO UPDATE
SET is_active = true
WHERE NOT indicator_dict.is_active;

-- No validity period is approved yet: explicit document expiry can be used,
-- while a computed date stays unknown until the team configures approved values.
-- Clear only the previous seed's explicitly provisional 14/3 values; preserve
-- any rule whose description has since been changed by the team.
UPDATE public.validity_rules
SET validity_days = NULL,
    warning_days = 0,
    description = 'Срок действия не утверждён. Использовать явный expires_at; иначе статус unknown до согласования validity_days и warning_days.'
WHERE document_type = 'oak'
  AND description = 'Временное правило прототипа из проектного задания; срок требует согласования командой.';

INSERT INTO public.validity_rules (
    document_type, validity_days, expires_at_required, warning_days, description
)
VALUES (
    'oak', NULL, false, 0,
    'Срок действия не утверждён. Использовать явный expires_at; иначе статус unknown до согласования validity_days и warning_days.'
)
ON CONFLICT (document_type) DO UPDATE
SET is_active = true
WHERE NOT validity_rules.is_active;

-- Fail the database initialization if the minimum catalog is incomplete.
DO $$
DECLARE
    missing_indicators text[];
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.lab_templates WHERE code = 'basic' AND is_active
    ) OR NOT EXISTS (
        SELECT 1 FROM public.lab_templates WHERE code = 'extended' AND is_active
    ) THEN
        RAISE EXCEPTION 'Seed must provide active basic and extended lab templates';
    END IF;

    SELECT array_agg(required.indicator_code ORDER BY required.indicator_code)
    INTO missing_indicators
    FROM (VALUES
        ('HGB'), ('RBC'), ('HCT'), ('PLT'), ('WBC'), ('RDW'), ('MCV'),
        ('MCH'), ('MCHC'), ('RDW_CV'), ('RDW_SD'), ('MPV'), ('NEUT_ABS'),
        ('NEUT_PCT'), ('LYMPH_ABS'), ('LYMPH_PCT'), ('MONO_ABS'),
        ('MONO_PCT'), ('EOS_ABS'), ('EOS_PCT'), ('BASO_ABS'), ('BASO_PCT'),
        ('FERRITIN'), ('IRON'), ('B12'), ('FOLATE'), ('VITAMIN_D'), ('TSH')
    ) AS required(indicator_code)
    LEFT JOIN public.indicator_dict AS actual
        ON actual.indicator_code = required.indicator_code AND actual.is_active
    WHERE actual.indicator_code IS NULL;

    IF missing_indicators IS NOT NULL THEN
        RAISE EXCEPTION 'Seed is missing active indicator codes: %', missing_indicators;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM public.validity_rules WHERE document_type = 'oak' AND is_active
    ) THEN
        RAISE EXCEPTION 'Seed must provide an active oak validity rule';
    END IF;
END $$;

COMMIT;

-- Verification. A clean database should return 12 / 2 / 28.

SELECT
    (SELECT COUNT(*)
     FROM information_schema.tables
     WHERE table_schema = 'public'
       AND table_type = 'BASE TABLE') AS tables_count,
    (SELECT COUNT(*) FROM public.lab_templates) AS templates_count,
    (SELECT COUNT(*) FROM public.indicator_dict) AS indicators_count;

-- Inspect actual codes rather than relying on counts alone.
SELECT code, name, is_active
FROM public.lab_templates
ORDER BY code;

SELECT indicator_code, ru_name, default_unit, is_active
FROM public.indicator_dict
ORDER BY indicator_code;

-- Intentionally not filled:
-- reference_ranges and deficiency_rules remain empty until separately reviewed.
-- `validity_rules` contains `oak` without an invented period until one is approved.
-- users, user_profiles, documents, lab_results, medical_events,
-- doctor_questions, audit_log are written by backend, not this seed.
-- Additional indicator codes are prototype proposals and must be checked with parser/frontend owners.
-- Required indicator membership is NOT stored structurally in lab_templates;
-- its description is documentation, not an executable parser contract.
