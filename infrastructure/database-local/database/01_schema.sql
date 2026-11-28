--
-- PostgreSQL database dump
--


-- Dumped from database version 16.16 (Debian 16.16-1.pgdg13+1)
-- Dumped by pg_dump version 16.15

-- Started on 2026-11-19 18:00:50 UTC

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- TOC entry 4 (class 2615 OID 2200)
-- Name: public; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA IF NOT EXISTS public;


--
-- TOC entry 3628 (class 0 OID 0)
-- Dependencies: 4
-- Name: SCHEMA public; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON SCHEMA public IS 'standard public schema';


--
-- TOC entry 231 (class 1255 OID 16730)
-- Name: redact_deleted_user_audit(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.redact_deleted_user_audit() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    UPDATE public.audit_log
    SET
        user_id = NULL,
        ip_address = NULL,
        user_agent = NULL,
        entity_id = NULL
    WHERE user_id = OLD.id;

    RETURN OLD;
END;
$$;


--
-- TOC entry 230 (class 1255 OID 16728)
-- Name: reset_result_confirmation(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.reset_result_confirmation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF ROW(
        NEW.value,
        NEW.unit,
        NEW.ref_min,
        NEW.ref_max,
        NEW.ref_sex,
        NEW.ref_ranges,
        NEW.raw_value,
        NEW.ref_text,
        NEW.measured_at,
        NEW.indicator_code,
        NEW.source,
        NEW.document_id,
        NEW.user_id,
        NEW.lab_template_id
    ) IS DISTINCT FROM ROW(
        OLD.value,
        OLD.unit,
        OLD.ref_min,
        OLD.ref_max,
        OLD.ref_sex,
        OLD.ref_ranges,
        OLD.raw_value,
        OLD.ref_text,
        OLD.measured_at,
        OLD.indicator_code,
        OLD.source,
        OLD.document_id,
        OLD.user_id,
        OLD.lab_template_id
    ) THEN
        NEW.is_confirmed_by_user := FALSE;
        NEW.needs_review := TRUE;
    END IF;

    RETURN NEW;
END;
$$;


--
-- TOC entry 229 (class 1255 OID 16721)
-- Name: touch_updated_at(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.touch_updated_at() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    NEW.updated_at := NOW();
    RETURN NEW;
END;
$$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- TOC entry 227 (class 1259 OID 16697)
-- Name: audit_log; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.audit_log (
    id bigint NOT NULL,
    user_id uuid,
    action character varying(64) NOT NULL,
    entity_type character varying(64),
    entity_id uuid,
    ip_address inet,
    user_agent text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

--
-- TOC entry 226 (class 1259 OID 16696)
-- Name: audit_log_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.audit_log_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- TOC entry 3629 (class 0 OID 0)
-- Dependencies: 226
-- Name: audit_log_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.audit_log_id_seq OWNED BY public.audit_log.id;


--
-- TOC entry 222 (class 1259 OID 16613)
-- Name: deficiency_rules; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.deficiency_rules (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    indicator_code character varying(64) NOT NULL,
    condition_operator character varying(16) NOT NULL,
    threshold_value numeric(12,4) NOT NULL,
    threshold_max numeric(12,4),
    unit character varying(32) NOT NULL,
    possible_deficiency character varying(255) NOT NULL,
    attention_level character varying(16) NOT NULL,
    explanation text NOT NULL,
    doctor_question text NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT deficiency_rules_attention_level_check CHECK (((attention_level)::text = ANY ((ARRAY['info'::character varying, 'attention'::character varying, 'important'::character varying])::text[]))),
    CONSTRAINT deficiency_rules_check CHECK (((((condition_operator)::text = 'between'::text) AND (threshold_max IS NOT NULL) AND (threshold_value <= threshold_max)) OR (((condition_operator)::text <> 'between'::text) AND (threshold_max IS NULL)))),
    CONSTRAINT deficiency_rules_condition_operator_check CHECK (((condition_operator)::text = ANY ((ARRAY['lt'::character varying, 'lte'::character varying, 'gt'::character varying, 'gte'::character varying, 'between'::character varying])::text[]))),
    CONSTRAINT deficiency_rules_threshold_max_check CHECK (((threshold_max IS NULL) OR ((threshold_max)::text <> ALL (ARRAY['NaN'::text, 'Infinity'::text, '-Infinity'::text])))),
    CONSTRAINT deficiency_rules_threshold_value_check CHECK (((threshold_value)::text <> ALL (ARRAY['NaN'::text, 'Infinity'::text, '-Infinity'::text]))),
    CONSTRAINT deficiency_rules_unit_check CHECK ((btrim((unit)::text) <> ''::text))
);

--
-- TOC entry 225 (class 1259 OID 16669)
-- Name: doctor_questions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.doctor_questions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    document_id uuid,
    medical_event_id uuid,
    question_text text NOT NULL,
    reason text NOT NULL,
    generated_by character varying(16) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT doctor_questions_check CHECK ((((generated_by)::text <> 'qwen'::text) OR (char_length(question_text) <= 200))),
    CONSTRAINT doctor_questions_generated_by_check CHECK (((generated_by)::text = ANY ((ARRAY['template'::character varying, 'qwen'::character varying])::text[]))),
    CONSTRAINT doctor_questions_question_text_check CHECK (((char_length(btrim(question_text)) > 0) AND (char_length(question_text) <= 500)))
);

-- TOC entry 220 (class 1259 OID 16543)
-- Name: documents; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.documents (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    lab_template_id uuid,
    document_type character varying(32) NOT NULL,
    title character varying(255),
    file_name character varying(255) NOT NULL,
    file_key character varying(512) NOT NULL,
    file_size_bytes bigint NOT NULL,
    mime_type character varying(128) NOT NULL,
    parse_status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    parse_error_code character varying(64),
    parse_warnings jsonb DEFAULT '[]'::jsonb NOT NULL,
    parser_source character varying(64),
    parsed_text text,
    date_issued date,
    expires_at date,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT documents_file_size_bytes_check CHECK ((file_size_bytes > 0)),
    CONSTRAINT documents_mime_type_check CHECK (((mime_type)::text = 'application/pdf'::text)),
    CONSTRAINT documents_parse_status_check CHECK (((parse_status)::text = ANY ((ARRAY['pending'::character varying, 'processing'::character varying, 'parsed'::character varying, 'failed'::character varying])::text[]))),
    CONSTRAINT documents_parse_warnings_check CHECK ((jsonb_typeof(parse_warnings) = 'array'::text))
);


--
-- TOC entry 219 (class 1259 OID 16526)
-- Name: indicator_dict; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.indicator_dict (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    indicator_code character varying(64) NOT NULL,
    ru_name character varying(255) NOT NULL,
    en_name character varying(255) NOT NULL,
    short_name character varying(64),
    synonyms text[] DEFAULT '{}'::text[] NOT NULL,
    default_unit character varying(32),
    ref_min numeric(12,4),
    ref_max numeric(12,4),
    ref_note text,
    description text,
    simple_explanation text,
    category character varying(64),
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT indicator_dict_check CHECK (((ref_min IS NULL) OR (ref_max IS NULL) OR (ref_min <= ref_max))),
    CONSTRAINT indicator_dict_ref_max_check CHECK (((ref_max IS NULL) OR ((ref_max)::text <> ALL (ARRAY['NaN'::text, 'Infinity'::text, '-Infinity'::text])))),
    CONSTRAINT indicator_dict_ref_min_check CHECK (((ref_min IS NULL) OR ((ref_min)::text <> ALL (ARRAY['NaN'::text, 'Infinity'::text, '-Infinity'::text]))))
);

--
-- TOC entry 221 (class 1259 OID 16573)
-- Name: lab_results; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.lab_results (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    document_id uuid NOT NULL,
    user_id uuid NOT NULL,
    lab_template_id uuid NOT NULL,
    indicator_code character varying(64) NOT NULL,
    raw_value text,
    value numeric(12,4),
    unit character varying(32),
    ref_min numeric(12,4),
    ref_max numeric(12,4),
    ref_text character varying(255),
    ref_sex character varying(8),
    ref_ranges jsonb DEFAULT '{}'::jsonb NOT NULL,
    measured_at date,
    parse_confidence character varying(16),
    needs_review boolean DEFAULT true NOT NULL,
    is_confirmed_by_user boolean DEFAULT false NOT NULL,
    source character varying(16) DEFAULT 'parser'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT lab_results_check CHECK (((ref_min IS NULL) OR (ref_max IS NULL) OR (ref_min <= ref_max))),
    CONSTRAINT lab_results_check1 CHECK (((NOT is_confirmed_by_user) OR (NOT needs_review))),
    CONSTRAINT lab_results_parse_confidence_check CHECK (((parse_confidence)::text = ANY ((ARRAY['high'::character varying, 'medium'::character varying, 'low'::character varying])::text[]))),
    CONSTRAINT lab_results_ref_max_check CHECK (((ref_max IS NULL) OR ((ref_max)::text <> ALL (ARRAY['NaN'::text, 'Infinity'::text, '-Infinity'::text])))),
    CONSTRAINT lab_results_ref_min_check CHECK (((ref_min IS NULL) OR ((ref_min)::text <> ALL (ARRAY['NaN'::text, 'Infinity'::text, '-Infinity'::text])))),
    CONSTRAINT lab_results_ref_ranges_check CHECK ((jsonb_typeof(ref_ranges) = 'object'::text)),
    CONSTRAINT lab_results_ref_sex_check CHECK (((ref_sex)::text = ANY ((ARRAY['M'::character varying, 'F'::character varying])::text[]))),
    CONSTRAINT lab_results_source_check CHECK (((source)::text = ANY ((ARRAY['parser'::character varying, 'manual'::character varying])::text[]))),
    CONSTRAINT lab_results_value_check CHECK (((value IS NULL) OR ((value)::text <> ALL (ARRAY['NaN'::text, 'Infinity'::text, '-Infinity'::text]))))
);

--
-- TOC entry 218 (class 1259 OID 16514)
-- Name: lab_templates; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.lab_templates (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    code character varying(32) NOT NULL,
    name character varying(128) NOT NULL,
    description text,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- TOC entry 223 (class 1259 OID 16634)
-- Name: medical_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.medical_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    event_type character varying(32) NOT NULL,
    title character varying(255) NOT NULL,
    description text,
    event_date date NOT NULL,
    facility_name character varying(255),
    doctor_name character varying(255),
    is_significant boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT medical_events_event_type_check CHECK (((event_type)::text = ANY ((ARRAY['surgery'::character varying, 'hospitalization'::character varying, 'vaccination'::character varying, 'chronic_condition'::character varying, 'other'::character varying])::text[])))
);


--
-- TOC entry 228 (class 1259 OID 16758)
-- Name: reference_ranges; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.reference_ranges (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    indicator_code character varying(64) NOT NULL,
    sex character varying(16),
    age_min integer,
    age_max integer,
    age_unit character varying(8) DEFAULT 'years'::character varying NOT NULL,
    unit character varying(32) NOT NULL,
    ref_min numeric(12,4),
    ref_max numeric(12,4),
    ref_text text,
    laboratory character varying(255),
    method character varying(255),
    source_url text NOT NULL,
    source_version character varying(128),
    source_checked_at date NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chk_reference_age_max CHECK (((age_max IS NULL) OR (age_max > 0))),
    CONSTRAINT chk_reference_age_min CHECK (((age_min IS NULL) OR (age_min >= 0))),
    CONSTRAINT chk_reference_age_order CHECK (((age_min IS NULL) OR (age_max IS NULL) OR (age_min < age_max))),
    CONSTRAINT chk_reference_bounds CHECK (((ref_min IS NULL) OR (ref_max IS NULL) OR (ref_min <= ref_max))),
    CONSTRAINT chk_reference_has_bound CHECK (((ref_min IS NOT NULL) OR (ref_max IS NOT NULL))),
    CONSTRAINT chk_reference_max_finite CHECK (((ref_max IS NULL) OR ((ref_max)::text <> ALL (ARRAY['NaN'::text, 'Infinity'::text, '-Infinity'::text])))),
    CONSTRAINT chk_reference_min_finite CHECK (((ref_min IS NULL) OR ((ref_min)::text <> ALL (ARRAY['NaN'::text, 'Infinity'::text, '-Infinity'::text])))),
    CONSTRAINT reference_ranges_age_unit_check CHECK (((age_unit)::text = ANY ((ARRAY['days'::character varying, 'months'::character varying, 'years'::character varying])::text[]))),
    CONSTRAINT reference_ranges_sex_check CHECK (((sex)::text = ANY ((ARRAY['M'::character varying, 'F'::character varying])::text[]))),
    CONSTRAINT reference_ranges_source_url_check CHECK ((btrim(source_url) <> ''::text)),
    CONSTRAINT reference_ranges_unit_check CHECK ((btrim((unit)::text) <> ''::text))
);

--
-- TOC entry 217 (class 1259 OID 16495)
-- Name: user_profiles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_profiles (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    blood_type character varying(8),
    allergies text[] DEFAULT '{}'::text[] NOT NULL,
    chronic_conditions text[] DEFAULT '{}'::text[] NOT NULL,
    notes text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

-- TOC entry 216 (class 1259 OID 16481)
-- Name: users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.users (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    email character varying(255) NOT NULL,
    password_hash character varying(255) NOT NULL,
    full_name character varying(255),
    phone character varying(32),
    date_of_birth date,
    sex character varying(16),
    is_active boolean DEFAULT true NOT NULL,
    consent_given_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT users_email_check CHECK ((((email)::text = lower(btrim((email)::text))) AND ((email)::text <> ''::text)))
);

--
-- TOC entry 224 (class 1259 OID 16653)
-- Name: validity_rules; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.validity_rules (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    document_type character varying(32) NOT NULL,
    validity_days integer,
    expires_at_required boolean DEFAULT false NOT NULL,
    warning_days integer DEFAULT 14 NOT NULL,
    description text,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT validity_rules_validity_days_check CHECK ((validity_days > 0)),
    CONSTRAINT validity_rules_warning_days_check CHECK ((warning_days >= 0))
);


--
-- TOC entry 3358 (class 2604 OID 16700)
-- Name: audit_log id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_log ALTER COLUMN id SET DEFAULT nextval('public.audit_log_id_seq'::regclass);


--
-- TOC entry 3453 (class 2606 OID 16705)
-- Name: audit_log audit_log_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_log
    ADD CONSTRAINT audit_log_pkey PRIMARY KEY (id);


--
-- TOC entry 3436 (class 2606 OID 16628)
-- Name: deficiency_rules deficiency_rules_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.deficiency_rules
    ADD CONSTRAINT deficiency_rules_pkey PRIMARY KEY (id);


--
-- TOC entry 3448 (class 2606 OID 16680)
-- Name: doctor_questions doctor_questions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.doctor_questions
    ADD CONSTRAINT doctor_questions_pkey PRIMARY KEY (id);


--
-- TOC entry 3422 (class 2606 OID 16560)
-- Name: documents documents_file_key_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_file_key_key UNIQUE (file_key);


--
-- TOC entry 3424 (class 2606 OID 16562)
-- Name: documents documents_id_user_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_id_user_id_key UNIQUE (id, user_id);


--
-- TOC entry 3426 (class 2606 OID 16558)
-- Name: documents documents_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_pkey PRIMARY KEY (id);


--
-- TOC entry 3418 (class 2606 OID 16542)
-- Name: indicator_dict indicator_dict_indicator_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.indicator_dict
    ADD CONSTRAINT indicator_dict_indicator_code_key UNIQUE (indicator_code);


--
-- TOC entry 3420 (class 2606 OID 16540)
-- Name: indicator_dict indicator_dict_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.indicator_dict
    ADD CONSTRAINT indicator_dict_pkey PRIMARY KEY (id);


--
-- TOC entry 3432 (class 2606 OID 16597)
-- Name: lab_results lab_results_document_id_indicator_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lab_results
    ADD CONSTRAINT lab_results_document_id_indicator_code_key UNIQUE (document_id, indicator_code);


--
-- TOC entry 3434 (class 2606 OID 16595)
-- Name: lab_results lab_results_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lab_results
    ADD CONSTRAINT lab_results_pkey PRIMARY KEY (id);


--
-- TOC entry 3414 (class 2606 OID 16525)
-- Name: lab_templates lab_templates_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lab_templates
    ADD CONSTRAINT lab_templates_code_key UNIQUE (code);


--
-- TOC entry 3416 (class 2606 OID 16523)
-- Name: lab_templates lab_templates_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lab_templates
    ADD CONSTRAINT lab_templates_pkey PRIMARY KEY (id);


--
-- TOC entry 3440 (class 2606 OID 16647)
-- Name: medical_events medical_events_id_user_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.medical_events
    ADD CONSTRAINT medical_events_id_user_id_key UNIQUE (id, user_id);


--
-- TOC entry 3442 (class 2606 OID 16645)
-- Name: medical_events medical_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.medical_events
    ADD CONSTRAINT medical_events_pkey PRIMARY KEY (id);


--
-- TOC entry 3457 (class 2606 OID 16780)
-- Name: reference_ranges reference_ranges_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.reference_ranges
    ADD CONSTRAINT reference_ranges_pkey PRIMARY KEY (id);


--
-- TOC entry 3410 (class 2606 OID 16506)
-- Name: user_profiles user_profiles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_profiles
    ADD CONSTRAINT user_profiles_pkey PRIMARY KEY (id);


--
-- TOC entry 3412 (class 2606 OID 16508)
-- Name: user_profiles user_profiles_user_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_profiles
    ADD CONSTRAINT user_profiles_user_id_key UNIQUE (user_id);


--
-- TOC entry 3406 (class 2606 OID 16494)
-- Name: users users_email_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_email_key UNIQUE (email);


--
-- TOC entry 3408 (class 2606 OID 16492)
-- Name: users users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);


--
-- TOC entry 3444 (class 2606 OID 16668)
-- Name: validity_rules validity_rules_document_type_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.validity_rules
    ADD CONSTRAINT validity_rules_document_type_key UNIQUE (document_type);


--
-- TOC entry 3446 (class 2606 OID 16666)
-- Name: validity_rules validity_rules_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.validity_rules
    ADD CONSTRAINT validity_rules_pkey PRIMARY KEY (id);


--
-- TOC entry 3454 (class 1259 OID 16720)
-- Name: idx_audit_log_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_audit_log_user_id ON public.audit_log USING btree (user_id);


--
-- TOC entry 3437 (class 1259 OID 16715)
-- Name: idx_deficiency_rules_indicator_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_deficiency_rules_indicator_code ON public.deficiency_rules USING btree (indicator_code);


--
-- TOC entry 3449 (class 1259 OID 16718)
-- Name: idx_doctor_questions_document_owner; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_doctor_questions_document_owner ON public.doctor_questions USING btree (document_id, user_id);


--
-- TOC entry 3450 (class 1259 OID 16719)
-- Name: idx_doctor_questions_event_owner; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_doctor_questions_event_owner ON public.doctor_questions USING btree (medical_event_id, user_id);


--
-- TOC entry 3451 (class 1259 OID 16717)
-- Name: idx_doctor_questions_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_doctor_questions_user_id ON public.doctor_questions USING btree (user_id);


--
-- TOC entry 3427 (class 1259 OID 16712)
-- Name: idx_documents_lab_template_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_documents_lab_template_id ON public.documents USING btree (lab_template_id);


--
-- TOC entry 3428 (class 1259 OID 16711)
-- Name: idx_documents_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_documents_user_id ON public.documents USING btree (user_id);


--
-- TOC entry 3429 (class 1259 OID 16714)
-- Name: idx_lab_results_lab_template_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_lab_results_lab_template_id ON public.lab_results USING btree (lab_template_id);


--
-- TOC entry 3430 (class 1259 OID 16713)
-- Name: idx_lab_results_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_lab_results_user_id ON public.lab_results USING btree (user_id);


--
-- TOC entry 3438 (class 1259 OID 16716)
-- Name: idx_medical_events_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_medical_events_user_id ON public.medical_events USING btree (user_id);


--
-- TOC entry 3455 (class 1259 OID 16788)
-- Name: idx_reference_ranges_lookup; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_reference_ranges_lookup ON public.reference_ranges USING btree (indicator_code, unit, sex, age_unit) WHERE (is_active = true);


--
-- TOC entry 3475 (class 2620 OID 16725)
-- Name: documents trg_documents_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_documents_updated_at BEFORE UPDATE ON public.documents FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();


--
-- TOC entry 3478 (class 2620 OID 16727)
-- Name: medical_events trg_events_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_events_updated_at BEFORE UPDATE ON public.medical_events FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();


--
-- TOC entry 3474 (class 2620 OID 16724)
-- Name: indicator_dict trg_indicators_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_indicators_updated_at BEFORE UPDATE ON public.indicator_dict FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();


--
-- TOC entry 3473 (class 2620 OID 16723)
-- Name: user_profiles trg_profiles_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_profiles_updated_at BEFORE UPDATE ON public.user_profiles FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();


--
-- TOC entry 3471 (class 2620 OID 16731)
-- Name: users trg_redact_user_audit; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_redact_user_audit BEFORE DELETE ON public.users FOR EACH ROW EXECUTE FUNCTION public.redact_deleted_user_audit();


--
-- TOC entry 3479 (class 2620 OID 16789)
-- Name: reference_ranges trg_reference_ranges_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_reference_ranges_updated_at BEFORE UPDATE ON public.reference_ranges FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();


--
-- TOC entry 3476 (class 2620 OID 16729)
-- Name: lab_results trg_reset_result_confirmation; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_reset_result_confirmation BEFORE UPDATE ON public.lab_results FOR EACH ROW EXECUTE FUNCTION public.reset_result_confirmation();


--
-- TOC entry 3477 (class 2620 OID 16726)
-- Name: lab_results trg_results_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_results_updated_at BEFORE UPDATE ON public.lab_results FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();


--
-- TOC entry 3472 (class 2620 OID 16722)
-- Name: users trg_users_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_users_updated_at BEFORE UPDATE ON public.users FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();


--
-- TOC entry 3469 (class 2606 OID 16706)
-- Name: audit_log audit_log_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_log
    ADD CONSTRAINT audit_log_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- TOC entry 3464 (class 2606 OID 16629)
-- Name: deficiency_rules deficiency_rules_indicator_code_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.deficiency_rules
    ADD CONSTRAINT deficiency_rules_indicator_code_fkey FOREIGN KEY (indicator_code) REFERENCES public.indicator_dict(indicator_code) ON UPDATE CASCADE ON DELETE RESTRICT;


--
-- TOC entry 3466 (class 2606 OID 16686)
-- Name: doctor_questions doctor_questions_document_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.doctor_questions
    ADD CONSTRAINT doctor_questions_document_id_user_id_fkey FOREIGN KEY (document_id, user_id) REFERENCES public.documents(id, user_id) ON DELETE SET NULL (document_id);


--
-- TOC entry 3467 (class 2606 OID 16691)
-- Name: doctor_questions doctor_questions_medical_event_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.doctor_questions
    ADD CONSTRAINT doctor_questions_medical_event_id_user_id_fkey FOREIGN KEY (medical_event_id, user_id) REFERENCES public.medical_events(id, user_id) ON DELETE SET NULL (medical_event_id);


--
-- TOC entry 3468 (class 2606 OID 16681)
-- Name: doctor_questions doctor_questions_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.doctor_questions
    ADD CONSTRAINT doctor_questions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- TOC entry 3459 (class 2606 OID 16568)
-- Name: documents documents_lab_template_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_lab_template_id_fkey FOREIGN KEY (lab_template_id) REFERENCES public.lab_templates(id) ON DELETE RESTRICT;


--
-- TOC entry 3460 (class 2606 OID 16563)
-- Name: documents documents_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- TOC entry 3461 (class 2606 OID 16608)
-- Name: lab_results lab_results_document_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lab_results
    ADD CONSTRAINT lab_results_document_id_user_id_fkey FOREIGN KEY (document_id, user_id) REFERENCES public.documents(id, user_id) ON DELETE CASCADE;


--
-- TOC entry 3462 (class 2606 OID 16603)
-- Name: lab_results lab_results_lab_template_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lab_results
    ADD CONSTRAINT lab_results_lab_template_id_fkey FOREIGN KEY (lab_template_id) REFERENCES public.lab_templates(id) ON DELETE RESTRICT;


--
-- TOC entry 3463 (class 2606 OID 16598)
-- Name: lab_results lab_results_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.lab_results
    ADD CONSTRAINT lab_results_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- TOC entry 3465 (class 2606 OID 16648)
-- Name: medical_events medical_events_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.medical_events
    ADD CONSTRAINT medical_events_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- TOC entry 3470 (class 2606 OID 16781)
-- Name: reference_ranges reference_ranges_indicator_code_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.reference_ranges
    ADD CONSTRAINT reference_ranges_indicator_code_fkey FOREIGN KEY (indicator_code) REFERENCES public.indicator_dict(indicator_code) ON UPDATE CASCADE ON DELETE RESTRICT;


--
-- TOC entry 3458 (class 2606 OID 16509)
-- Name: user_profiles user_profiles_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_profiles
    ADD CONSTRAINT user_profiles_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


-- Completed on 2026-11-19 18:00:50 UTC

--
-- PostgreSQL database dump complete
--