-- =====================================================================================
--  aiagents.sql - the database shape of platform-aiagent, in one file
-- =====================================================================================
--
--  THIS FILE IS A GENERATED SNAPSHOT. IT IS NOT A MIGRATION AND MUST NOT BE RUN
--  AGAINST A PLATFORM DATABASE.
--
--  This service owns no schema. Every table, function, role and grant below is created
--  by migrations in the platform-db repository, schema `agent` and `agent_checkpoint`.
--  Those migrations are the source of truth; this file is a readable copy of what they
--  add up to, for understanding the service without reading 26 migration files.
--
--  Regenerate it after a schema change rather than editing it:
--
--    docker exec -i platform-db-local pg_dump -U postgres -d platform \
--      --schema-only --no-owner --no-tablespaces -n agent -n agent_checkpoint
--
--  Taken from:  platform-db DDL 76.1 agent model invocation own key ddl
--               platform-db DML 50.1 agent permission seed
--  PostgreSQL:  18.7
--  Generated:   2026-12-23
--
-- -------------------------------------------------------------------------------------
--  WHAT IS HERE: 23 tables, all with forced row-level security
-- -------------------------------------------------------------------------------------
--
--  schema `agent` - 20 tables, written only by the login `agent_app`
--
--    Conversation and its runs
--      conversation          a thread; carries its own summary and the agent it is bound to
--      message               what the conversation remembers between runs (USER / ASSISTANT)
--      run                   one execution of the agent for one message; its id is the
--                            checkpoint thread id. epoch + owner_instance + lease_expires_at
--                            are what make exactly one executor per run
--      run_event             the event stream the browser reads; the SSE replay source
--      pending_work          due work (RECOVER, APPROVAL_EXPIRY, RESERVATION_REAP, RETENTION)
--
--    Approval and audit
--      approval              a tool call waiting for a person; decided once
--      tool_execution        the stored result of a tool that writes, so a replay repeats nothing
--      idempotency_request   an Idempotency-Key and the run it created
--      audit_event           who did what to what; the service may insert and read, never
--                            update or delete
--
--    Money
--      budget                a tenant's own soft and hard limits
--      budget_balance        what is spent and held, per scope and day
--      reservation           one hold for one model attempt, settled or reaped
--      model_invocation      what each attempt actually cost
--
--    What it knows and remembers
--      knowledge_source      which datasets of which knowledge base a tenant may search
--      memory_episode        one episode per closed conversation
--      memory_fact           facts about a person, written only by the confirmed tool
--
--    A tenant's own agents (ADR-0020, ADR-0024)
--      agent                 a tenant's agent
--      agent_version         a published version; never changed once published
--      agent_alias           a name that points at a version
--      model_credential      that a tenant's own provider key exists. Never the key itself
--
--  schema `agent_checkpoint` - 3 tables, LangGraph's own
--
--      checkpoints, checkpoint_blobs, checkpoint_writes
--
--    These are the library's tables, keyed by thread_id (the run id) and carrying no
--    tenant_id column. The service never names them in its own SQL: it reaches them
--    through its own pool, with the tenant set for the session, and never calls the
--    library's setup(). Row-level security is forced on them all the same.
--
-- -------------------------------------------------------------------------------------
--  HOW THE SERVICE REACHES THEM
-- -------------------------------------------------------------------------------------
--
--  Two entry points, and no others (src/agent_platform/persistence/db.py):
--
--    member_transaction()   a signed-in person. Calls agent.enter_tenant(issuer, subject,
--                           tenant), which decides membership and sets app.tenant_id for
--                           the transaction. The token says who; it never says which tenant.
--    tenant_transaction()   background work whose tenant comes from our own rows.
--
--  Without app.tenant_id no row is visible: every policy below is USING (tenant_id =
--  current_setting('app.tenant_id')). Forced RLS means the table owner is not exempt.
--
--  The login is `agent_app`, a member of `agent_app_rw`. It has no right on schema
--  `platform`; agent.enter_tenant is SECURITY DEFINER and is its only view of identities,
--  memberships and permissions.
--
-- =====================================================================================


-- Dumped from database version 18.7
-- Dumped by pg_dump version 18.7

--
-- Name: agent; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA agent;

--
-- Name: agent_checkpoint; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA agent_checkpoint;

--
-- Name: enter_tenant(text, text, uuid); Type: FUNCTION; Schema: agent; Owner: -
--

CREATE FUNCTION agent.enter_tenant(p_issuer text, p_subject text, p_tenant uuid) RETURNS TABLE(user_id uuid, permissions text[])
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog'
    AS $$
BEGIN
  PERFORM set_config('app.tenant_id', p_tenant::text, true);
  RETURN QUERY
    SELECT u.id,
           COALESCE((SELECT array_agg(rp.permission_code ORDER BY rp.permission_code)
                     FROM platform.role_permission rp WHERE rp.role_code = m.role_code), '{}')
    FROM platform.external_identity e
    JOIN platform.platform_user u ON u.id = e.user_id AND u.status = 'ACTIVE'
    JOIN platform.tenant_membership m ON m.user_id = u.id AND m.tenant_id = p_tenant AND m.status = 'ACTIVE'
    JOIN platform.tenant t ON t.id = m.tenant_id AND t.status = 'ACTIVE'
    WHERE e.issuer = p_issuer AND e.subject = p_subject;
  IF NOT FOUND THEN
    PERFORM set_config('app.tenant_id', '', true);
  END IF;
END
$$;

--
-- Name: agent; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.agent (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    slug text NOT NULL,
    name text NOT NULL,
    description text,
    status text DEFAULT 'ACTIVE'::text NOT NULL,
    parent_agent_id uuid,
    draft jsonb,
    draft_updated_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text,
    CONSTRAINT agent_name_check CHECK (((length(name) >= 1) AND (length(name) <= 200))),
    CONSTRAINT agent_slug_check CHECK ((slug ~ '^[a-z][a-z0-9-]{1,62}$'::text)),
    CONSTRAINT agent_status_check CHECK ((status = ANY (ARRAY['ACTIVE'::text, 'ARCHIVED'::text])))
);

ALTER TABLE ONLY agent.agent FORCE ROW LEVEL SECURITY;

--
-- Name: agent_alias; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.agent_alias (
    tenant_id uuid NOT NULL,
    agent_id uuid NOT NULL,
    alias text NOT NULL,
    version_id uuid NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text NOT NULL,
    CONSTRAINT agent_alias_alias_check CHECK ((alias ~ '^[a-z][a-z0-9-]{1,30}$'::text))
);

ALTER TABLE ONLY agent.agent_alias FORCE ROW LEVEL SECURITY;

--
-- Name: agent_version; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.agent_version (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    agent_id uuid NOT NULL,
    version integer NOT NULL,
    definition jsonb NOT NULL,
    digest text NOT NULL,
    changelog text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text NOT NULL,
    CONSTRAINT agent_version_digest_check CHECK ((digest ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT agent_version_version_check CHECK ((version > 0))
);

ALTER TABLE ONLY agent.agent_version FORCE ROW LEVEL SECURITY;

--
-- Name: approval; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.approval (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    run_id uuid NOT NULL,
    tool_call_id text NOT NULL,
    tool text NOT NULL,
    arguments jsonb NOT NULL,
    action_hash text NOT NULL,
    mode text NOT NULL,
    requester_id uuid NOT NULL,
    status text DEFAULT 'PENDING'::text NOT NULL,
    reviewer_id uuid,
    decided_at timestamp with time zone,
    expires_at timestamp with time zone NOT NULL,
    consumed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT approval_mode_check CHECK ((mode = ANY (ARRAY['USER_CONFIRM'::text, 'STAFF_APPROVAL'::text]))),
    CONSTRAINT approval_status_check CHECK ((status = ANY (ARRAY['PENDING'::text, 'APPROVED'::text, 'REJECTED'::text, 'EXPIRED'::text, 'SUPERSEDED'::text, 'CANCELLED'::text])))
);

ALTER TABLE ONLY agent.approval FORCE ROW LEVEL SECURITY;

--
-- Name: audit_event; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.audit_event (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    actor_user_id uuid,
    action text NOT NULL,
    resource_type text NOT NULL,
    resource_id uuid,
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY agent.audit_event FORCE ROW LEVEL SECURITY;

--
-- Name: budget; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.budget (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    scope text NOT NULL,
    key uuid,
    soft_limit numeric(18,8),
    hard_limit numeric(18,8) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text NOT NULL,
    CONSTRAINT budget_check CHECK (((scope = 'USER'::text) OR (key IS NULL))),
    CONSTRAINT budget_check1 CHECK (((soft_limit IS NULL) OR (soft_limit <= hard_limit))),
    CONSTRAINT budget_hard_limit_check CHECK ((hard_limit >= (0)::numeric)),
    CONSTRAINT budget_scope_check CHECK ((scope = ANY (ARRAY['TENANT'::text, 'USER'::text]))),
    CONSTRAINT budget_soft_limit_check CHECK ((soft_limit >= (0)::numeric))
);

ALTER TABLE ONLY agent.budget FORCE ROW LEVEL SECURITY;

--
-- Name: budget_balance; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.budget_balance (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    scope text NOT NULL,
    key uuid NOT NULL,
    period_start date NOT NULL,
    spent numeric(18,8) DEFAULT 0 NOT NULL,
    reserved numeric(18,8) DEFAULT 0 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT budget_balance_reserved_check CHECK ((reserved >= (0)::numeric)),
    CONSTRAINT budget_balance_scope_check CHECK ((scope = ANY (ARRAY['RUN'::text, 'CONVERSATION'::text, 'USER'::text, 'TENANT'::text]))),
    CONSTRAINT budget_balance_spent_check CHECK ((spent >= (0)::numeric))
);

ALTER TABLE ONLY agent.budget_balance FORCE ROW LEVEL SECURITY;

--
-- Name: conversation; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.conversation (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    title text,
    summary text,
    spec_version text,
    status text DEFAULT 'OPEN'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text,
    summary_seq bigint DEFAULT 0 NOT NULL,
    agent_id uuid,
    CONSTRAINT conversation_status_check CHECK ((status = ANY (ARRAY['OPEN'::text, 'CLOSED'::text])))
);

ALTER TABLE ONLY agent.conversation FORCE ROW LEVEL SECURITY;

--
-- Name: idempotency_request; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.idempotency_request (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    idempotency_key text NOT NULL,
    request_hash text NOT NULL,
    resource_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT idempotency_request_idempotency_key_check CHECK (((length(idempotency_key) >= 8) AND (length(idempotency_key) <= 128)))
);

ALTER TABLE ONLY agent.idempotency_request FORCE ROW LEVEL SECURITY;

--
-- Name: knowledge_source; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.knowledge_source (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    dataset_id text NOT NULL,
    audience text NOT NULL,
    name text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text NOT NULL,
    provider text DEFAULT 'ragflow'::text NOT NULL,
    CONSTRAINT knowledge_source_audience_check CHECK ((audience = ANY (ARRAY['customer'::text, 'staff'::text]))),
    CONSTRAINT knowledge_source_provider_check CHECK ((provider = ANY (ARRAY['ragflow'::text, 'r2r'::text])))
);

ALTER TABLE ONLY agent.knowledge_source FORCE ROW LEVEL SECURITY;

--
-- Name: memory_episode; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.memory_episode (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    summary text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone
);

ALTER TABLE ONLY agent.memory_episode FORCE ROW LEVEL SECURITY;

--
-- Name: memory_fact; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.memory_fact (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    key text NOT NULL,
    value text NOT NULL,
    source_message_id uuid,
    confidence numeric(3,2) DEFAULT 1 NOT NULL,
    sensitivity text DEFAULT 'NORMAL'::text NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    superseded_by uuid,
    valid_from timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text NOT NULL,
    CONSTRAINT memory_fact_confidence_check CHECK (((confidence >= (0)::numeric) AND (confidence <= (1)::numeric))),
    CONSTRAINT memory_fact_key_check CHECK ((key ~ '^[a-z0-9_.]{1,64}$'::text)),
    CONSTRAINT memory_fact_sensitivity_check CHECK ((sensitivity = ANY (ARRAY['NORMAL'::text, 'SENSITIVE'::text]))),
    CONSTRAINT memory_fact_value_check CHECK ((length(value) <= 500))
);

ALTER TABLE ONLY agent.memory_fact FORCE ROW LEVEL SECURITY;

--
-- Name: message; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.message (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    run_id uuid NOT NULL,
    seq bigint NOT NULL,
    role text NOT NULL,
    content text NOT NULL,
    sources jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT message_role_check CHECK ((role = ANY (ARRAY['USER'::text, 'ASSISTANT'::text])))
);

ALTER TABLE ONLY agent.message FORCE ROW LEVEL SECURITY;

--
-- Name: message_seq_seq; Type: SEQUENCE; Schema: agent; Owner: -
--

ALTER TABLE agent.message ALTER COLUMN seq ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME agent.message_seq_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

--
-- Name: model_credential; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.model_credential (
    tenant_id uuid NOT NULL,
    provider text NOT NULL,
    key_hint text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text NOT NULL,
    CONSTRAINT model_credential_key_hint_check CHECK ((length(key_hint) <= 4)),
    CONSTRAINT model_credential_provider_check CHECK ((provider = ANY (ARRAY['anthropic'::text, 'gemini'::text])))
);

ALTER TABLE ONLY agent.model_credential FORCE ROW LEVEL SECURITY;

--
-- Name: model_invocation; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.model_invocation (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    reservation_id uuid NOT NULL,
    node text NOT NULL,
    model text NOT NULL,
    status text NOT NULL,
    input_tokens integer DEFAULT 0 NOT NULL,
    output_tokens integer DEFAULT 0 NOT NULL,
    cache_read_tokens integer DEFAULT 0 NOT NULL,
    cache_write_tokens integer DEFAULT 0 NOT NULL,
    cost numeric(18,8) DEFAULT 0 NOT NULL,
    price_version text NOT NULL,
    latency_ms integer,
    error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    own_key boolean DEFAULT false NOT NULL,
    CONSTRAINT model_invocation_status_check CHECK ((status = ANY (ARRAY['OK'::text, 'FAILED'::text, 'USAGE_MISSING'::text, 'USAGE_UNKNOWN'::text])))
);

ALTER TABLE ONLY agent.model_invocation FORCE ROW LEVEL SECURITY;

--
-- Name: pending_work; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.pending_work (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    kind text NOT NULL,
    ref_id uuid NOT NULL,
    due_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT pending_work_kind_check CHECK ((kind = ANY (ARRAY['RECOVER'::text, 'APPROVAL_EXPIRY'::text, 'RESERVATION_REAP'::text, 'RETENTION'::text])))
);

ALTER TABLE ONLY agent.pending_work FORCE ROW LEVEL SECURITY;

--
-- Name: reservation; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.reservation (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    call_no integer NOT NULL,
    attempt integer NOT NULL,
    amount numeric(18,8) NOT NULL,
    balances uuid[] NOT NULL,
    status text DEFAULT 'HELD'::text NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    settled_at timestamp with time zone,
    CONSTRAINT reservation_amount_check CHECK ((amount >= (0)::numeric)),
    CONSTRAINT reservation_status_check CHECK ((status = ANY (ARRAY['HELD'::text, 'SETTLED'::text, 'ORPHANED'::text, 'REAPED'::text])))
);

ALTER TABLE ONLY agent.reservation FORCE ROW LEVEL SECURITY;

--
-- Name: run; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.run (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    user_id uuid NOT NULL,
    kind text DEFAULT 'TURN'::text NOT NULL,
    status text DEFAULT 'QUEUED'::text NOT NULL,
    reason text,
    versions jsonb DEFAULT '{}'::jsonb NOT NULL,
    counters jsonb DEFAULT '{}'::jsonb NOT NULL,
    epoch integer DEFAULT 0 NOT NULL,
    owner_instance text,
    lease_expires_at timestamp with time zone,
    cancel_requested boolean DEFAULT false NOT NULL,
    executing_ms bigint DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    finished_at timestamp with time zone,
    agent_version_id uuid,
    CONSTRAINT run_check CHECK (((status = ANY (ARRAY['QUEUED'::text, 'RUNNING'::text, 'RESUMING'::text])) OR ((owner_instance IS NULL) AND (lease_expires_at IS NULL)))),
    CONSTRAINT run_kind_check CHECK ((kind = ANY (ARRAY['TURN'::text, 'CLOSE'::text]))),
    CONSTRAINT run_status_check CHECK ((status = ANY (ARRAY['QUEUED'::text, 'RUNNING'::text, 'WAITING_APPROVAL'::text, 'RESUMING'::text, 'COMPLETED'::text, 'FAILED'::text, 'CANCELLED'::text])))
);

ALTER TABLE ONLY agent.run FORCE ROW LEVEL SECURITY;

--
-- Name: run_event; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.run_event (
    id bigint NOT NULL,
    tenant_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    run_id uuid NOT NULL,
    type text NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY agent.run_event FORCE ROW LEVEL SECURITY;

--
-- Name: run_event_id_seq; Type: SEQUENCE; Schema: agent; Owner: -
--

ALTER TABLE agent.run_event ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME agent.run_event_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

--
-- Name: tool_execution; Type: TABLE; Schema: agent; Owner: -
--

CREATE TABLE agent.tool_execution (
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    tool_call_id text NOT NULL,
    tool text NOT NULL,
    result text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY agent.tool_execution FORCE ROW LEVEL SECURITY;

--
-- Name: checkpoint_blobs; Type: TABLE; Schema: agent_checkpoint; Owner: -
--

CREATE TABLE agent_checkpoint.checkpoint_blobs (
    thread_id text NOT NULL,
    checkpoint_ns text DEFAULT ''::text NOT NULL,
    channel text NOT NULL,
    version text NOT NULL,
    type text NOT NULL,
    blob bytea
);

ALTER TABLE ONLY agent_checkpoint.checkpoint_blobs FORCE ROW LEVEL SECURITY;

--
-- Name: checkpoint_writes; Type: TABLE; Schema: agent_checkpoint; Owner: -
--

CREATE TABLE agent_checkpoint.checkpoint_writes (
    thread_id text NOT NULL,
    checkpoint_ns text DEFAULT ''::text NOT NULL,
    checkpoint_id text NOT NULL,
    task_id text NOT NULL,
    idx integer NOT NULL,
    channel text NOT NULL,
    type text,
    blob bytea NOT NULL,
    task_path text DEFAULT ''::text NOT NULL
);

ALTER TABLE ONLY agent_checkpoint.checkpoint_writes FORCE ROW LEVEL SECURITY;

--
-- Name: checkpoints; Type: TABLE; Schema: agent_checkpoint; Owner: -
--

CREATE TABLE agent_checkpoint.checkpoints (
    thread_id text NOT NULL,
    checkpoint_ns text DEFAULT ''::text NOT NULL,
    checkpoint_id text NOT NULL,
    parent_checkpoint_id text,
    type text,
    checkpoint jsonb NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL
);

ALTER TABLE ONLY agent_checkpoint.checkpoints FORCE ROW LEVEL SECURITY;

--
-- Name: agent_alias agent_alias_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent_alias
    ADD CONSTRAINT agent_alias_pkey PRIMARY KEY (tenant_id, agent_id, alias);

--
-- Name: agent agent_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent
    ADD CONSTRAINT agent_pkey PRIMARY KEY (id);

--
-- Name: agent agent_tenant_id_id_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent
    ADD CONSTRAINT agent_tenant_id_id_key UNIQUE (tenant_id, id);

--
-- Name: agent agent_tenant_id_slug_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent
    ADD CONSTRAINT agent_tenant_id_slug_key UNIQUE (tenant_id, slug);

--
-- Name: agent_version agent_version_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent_version
    ADD CONSTRAINT agent_version_pkey PRIMARY KEY (id);

--
-- Name: agent_version agent_version_tenant_id_agent_id_id_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent_version
    ADD CONSTRAINT agent_version_tenant_id_agent_id_id_key UNIQUE (tenant_id, agent_id, id);

--
-- Name: agent_version agent_version_tenant_id_agent_id_version_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent_version
    ADD CONSTRAINT agent_version_tenant_id_agent_id_version_key UNIQUE (tenant_id, agent_id, version);

--
-- Name: agent_version agent_version_tenant_id_id_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent_version
    ADD CONSTRAINT agent_version_tenant_id_id_key UNIQUE (tenant_id, id);

--
-- Name: approval approval_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.approval
    ADD CONSTRAINT approval_pkey PRIMARY KEY (id);

--
-- Name: approval approval_tenant_id_id_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.approval
    ADD CONSTRAINT approval_tenant_id_id_key UNIQUE (tenant_id, id);

--
-- Name: audit_event audit_event_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.audit_event
    ADD CONSTRAINT audit_event_pkey PRIMARY KEY (id);

--
-- Name: budget_balance budget_balance_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.budget_balance
    ADD CONSTRAINT budget_balance_pkey PRIMARY KEY (id);

--
-- Name: budget_balance budget_balance_tenant_id_scope_key_period_start_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.budget_balance
    ADD CONSTRAINT budget_balance_tenant_id_scope_key_period_start_key UNIQUE (tenant_id, scope, key, period_start);

--
-- Name: budget budget_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.budget
    ADD CONSTRAINT budget_pkey PRIMARY KEY (id);

--
-- Name: budget budget_tenant_id_scope_key_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.budget
    ADD CONSTRAINT budget_tenant_id_scope_key_key UNIQUE NULLS NOT DISTINCT (tenant_id, scope, key);

--
-- Name: conversation conversation_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.conversation
    ADD CONSTRAINT conversation_pkey PRIMARY KEY (id);

--
-- Name: conversation conversation_tenant_id_id_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.conversation
    ADD CONSTRAINT conversation_tenant_id_id_key UNIQUE (tenant_id, id);

--
-- Name: idempotency_request idempotency_request_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.idempotency_request
    ADD CONSTRAINT idempotency_request_pkey PRIMARY KEY (id);

--
-- Name: idempotency_request idempotency_request_tenant_id_user_id_idempotency_key_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.idempotency_request
    ADD CONSTRAINT idempotency_request_tenant_id_user_id_idempotency_key_key UNIQUE (tenant_id, user_id, idempotency_key);

--
-- Name: knowledge_source knowledge_source_dataset_id_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.knowledge_source
    ADD CONSTRAINT knowledge_source_dataset_id_key UNIQUE (dataset_id);

--
-- Name: knowledge_source knowledge_source_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.knowledge_source
    ADD CONSTRAINT knowledge_source_pkey PRIMARY KEY (id);

--
-- Name: knowledge_source knowledge_source_tenant_provider_audience_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.knowledge_source
    ADD CONSTRAINT knowledge_source_tenant_provider_audience_key UNIQUE (tenant_id, provider, audience);

--
-- Name: memory_episode memory_episode_conversation_id_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.memory_episode
    ADD CONSTRAINT memory_episode_conversation_id_key UNIQUE (conversation_id);

--
-- Name: memory_episode memory_episode_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.memory_episode
    ADD CONSTRAINT memory_episode_pkey PRIMARY KEY (id);

--
-- Name: memory_fact memory_fact_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.memory_fact
    ADD CONSTRAINT memory_fact_pkey PRIMARY KEY (id);

--
-- Name: message message_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.message
    ADD CONSTRAINT message_pkey PRIMARY KEY (id);

--
-- Name: message message_run_id_role_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.message
    ADD CONSTRAINT message_run_id_role_key UNIQUE (run_id, role);

--
-- Name: message message_tenant_id_id_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.message
    ADD CONSTRAINT message_tenant_id_id_key UNIQUE (tenant_id, id);

--
-- Name: model_credential model_credential_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.model_credential
    ADD CONSTRAINT model_credential_pkey PRIMARY KEY (tenant_id, provider);

--
-- Name: model_invocation model_invocation_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.model_invocation
    ADD CONSTRAINT model_invocation_pkey PRIMARY KEY (id);

--
-- Name: pending_work pending_work_kind_ref_id_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.pending_work
    ADD CONSTRAINT pending_work_kind_ref_id_key UNIQUE (kind, ref_id);

--
-- Name: pending_work pending_work_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.pending_work
    ADD CONSTRAINT pending_work_pkey PRIMARY KEY (id);

--
-- Name: reservation reservation_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.reservation
    ADD CONSTRAINT reservation_pkey PRIMARY KEY (id);

--
-- Name: reservation reservation_run_id_call_no_attempt_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.reservation
    ADD CONSTRAINT reservation_run_id_call_no_attempt_key UNIQUE (run_id, call_no, attempt);

--
-- Name: run_event run_event_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.run_event
    ADD CONSTRAINT run_event_pkey PRIMARY KEY (id);

--
-- Name: run run_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.run
    ADD CONSTRAINT run_pkey PRIMARY KEY (id);

--
-- Name: run run_tenant_id_id_key; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.run
    ADD CONSTRAINT run_tenant_id_id_key UNIQUE (tenant_id, id);

--
-- Name: tool_execution tool_execution_pkey; Type: CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.tool_execution
    ADD CONSTRAINT tool_execution_pkey PRIMARY KEY (run_id, tool_call_id);

--
-- Name: checkpoint_blobs checkpoint_blobs_pkey; Type: CONSTRAINT; Schema: agent_checkpoint; Owner: -
--

ALTER TABLE ONLY agent_checkpoint.checkpoint_blobs
    ADD CONSTRAINT checkpoint_blobs_pkey PRIMARY KEY (thread_id, checkpoint_ns, channel, version);

--
-- Name: checkpoint_writes checkpoint_writes_pkey; Type: CONSTRAINT; Schema: agent_checkpoint; Owner: -
--

ALTER TABLE ONLY agent_checkpoint.checkpoint_writes
    ADD CONSTRAINT checkpoint_writes_pkey PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx);

--
-- Name: checkpoints checkpoints_pkey; Type: CONSTRAINT; Schema: agent_checkpoint; Owner: -
--

ALTER TABLE ONLY agent_checkpoint.checkpoints
    ADD CONSTRAINT checkpoints_pkey PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id);

--
-- Name: approval_call_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE UNIQUE INDEX approval_call_idx ON agent.approval USING btree (run_id, tool_call_id) WHERE (status <> 'SUPERSEDED'::text);

--
-- Name: approval_queue_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX approval_queue_idx ON agent.approval USING btree (tenant_id, status, created_at);

--
-- Name: audit_event_recent_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX audit_event_recent_idx ON agent.audit_event USING btree (tenant_id, created_at DESC);

--
-- Name: conversation_agent_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX conversation_agent_idx ON agent.conversation USING btree (tenant_id, agent_id) WHERE (agent_id IS NOT NULL);

--
-- Name: conversation_owner_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX conversation_owner_idx ON agent.conversation USING btree (tenant_id, user_id, created_at DESC);

--
-- Name: memory_episode_user_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX memory_episode_user_idx ON agent.memory_episode USING btree (tenant_id, user_id, created_at DESC);

--
-- Name: memory_fact_current_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE UNIQUE INDEX memory_fact_current_idx ON agent.memory_fact USING btree (tenant_id, user_id, key) WHERE (superseded_by IS NULL);

--
-- Name: memory_fact_superseded_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX memory_fact_superseded_idx ON agent.memory_fact USING btree (superseded_by) WHERE (superseded_by IS NOT NULL);

--
-- Name: message_conversation_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX message_conversation_idx ON agent.message USING btree (tenant_id, conversation_id, seq);

--
-- Name: model_invocation_day_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX model_invocation_day_idx ON agent.model_invocation USING btree (tenant_id, created_at);

--
-- Name: model_invocation_run_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX model_invocation_run_idx ON agent.model_invocation USING btree (tenant_id, run_id);

--
-- Name: pending_work_due_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX pending_work_due_idx ON agent.pending_work USING btree (due_at);

--
-- Name: reservation_held_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX reservation_held_idx ON agent.reservation USING btree (tenant_id, run_id) WHERE (status = 'HELD'::text);

--
-- Name: run_agent_version_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX run_agent_version_idx ON agent.run USING btree (tenant_id, agent_version_id) WHERE (agent_version_id IS NOT NULL);

--
-- Name: run_conversation_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX run_conversation_idx ON agent.run USING btree (tenant_id, conversation_id, created_at DESC);

--
-- Name: run_event_run_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX run_event_run_idx ON agent.run_event USING btree (tenant_id, run_id);

--
-- Name: run_event_stream_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX run_event_stream_idx ON agent.run_event USING btree (tenant_id, conversation_id, id);

--
-- Name: run_one_active_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE UNIQUE INDEX run_one_active_idx ON agent.run USING btree (tenant_id, conversation_id) WHERE (status = ANY (ARRAY['QUEUED'::text, 'RUNNING'::text, 'WAITING_APPROVAL'::text, 'RESUMING'::text]));

--
-- Name: run_recent_idx; Type: INDEX; Schema: agent; Owner: -
--

CREATE INDEX run_recent_idx ON agent.run USING btree (tenant_id, created_at DESC);

--
-- Name: agent_alias agent_alias_tenant_id_agent_id_version_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent_alias
    ADD CONSTRAINT agent_alias_tenant_id_agent_id_version_id_fkey FOREIGN KEY (tenant_id, agent_id, version_id) REFERENCES agent.agent_version(tenant_id, agent_id, id);

--
-- Name: agent_alias agent_alias_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent_alias
    ADD CONSTRAINT agent_alias_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: agent agent_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent
    ADD CONSTRAINT agent_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: agent agent_tenant_id_parent_agent_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent
    ADD CONSTRAINT agent_tenant_id_parent_agent_id_fkey FOREIGN KEY (tenant_id, parent_agent_id) REFERENCES agent.agent(tenant_id, id);

--
-- Name: agent_version agent_version_tenant_id_agent_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent_version
    ADD CONSTRAINT agent_version_tenant_id_agent_id_fkey FOREIGN KEY (tenant_id, agent_id) REFERENCES agent.agent(tenant_id, id);

--
-- Name: agent_version agent_version_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.agent_version
    ADD CONSTRAINT agent_version_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: approval approval_requester_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.approval
    ADD CONSTRAINT approval_requester_id_fkey FOREIGN KEY (requester_id) REFERENCES platform.platform_user(id);

--
-- Name: approval approval_reviewer_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.approval
    ADD CONSTRAINT approval_reviewer_id_fkey FOREIGN KEY (reviewer_id) REFERENCES platform.platform_user(id);

--
-- Name: approval approval_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.approval
    ADD CONSTRAINT approval_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: approval approval_tenant_id_run_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.approval
    ADD CONSTRAINT approval_tenant_id_run_id_fkey FOREIGN KEY (tenant_id, run_id) REFERENCES agent.run(tenant_id, id) ON DELETE CASCADE;

--
-- Name: audit_event audit_event_actor_user_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.audit_event
    ADD CONSTRAINT audit_event_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES platform.platform_user(id);

--
-- Name: audit_event audit_event_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.audit_event
    ADD CONSTRAINT audit_event_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: budget_balance budget_balance_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.budget_balance
    ADD CONSTRAINT budget_balance_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: budget budget_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.budget
    ADD CONSTRAINT budget_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: conversation conversation_agent_fk; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.conversation
    ADD CONSTRAINT conversation_agent_fk FOREIGN KEY (tenant_id, agent_id) REFERENCES agent.agent(tenant_id, id);

--
-- Name: conversation conversation_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.conversation
    ADD CONSTRAINT conversation_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: conversation conversation_user_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.conversation
    ADD CONSTRAINT conversation_user_id_fkey FOREIGN KEY (user_id) REFERENCES platform.platform_user(id);

--
-- Name: idempotency_request idempotency_request_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.idempotency_request
    ADD CONSTRAINT idempotency_request_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: idempotency_request idempotency_request_user_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.idempotency_request
    ADD CONSTRAINT idempotency_request_user_id_fkey FOREIGN KEY (user_id) REFERENCES platform.platform_user(id);

--
-- Name: knowledge_source knowledge_source_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.knowledge_source
    ADD CONSTRAINT knowledge_source_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: memory_episode memory_episode_tenant_id_conversation_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.memory_episode
    ADD CONSTRAINT memory_episode_tenant_id_conversation_id_fkey FOREIGN KEY (tenant_id, conversation_id) REFERENCES agent.conversation(tenant_id, id) ON DELETE CASCADE;

--
-- Name: memory_episode memory_episode_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.memory_episode
    ADD CONSTRAINT memory_episode_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: memory_episode memory_episode_user_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.memory_episode
    ADD CONSTRAINT memory_episode_user_id_fkey FOREIGN KEY (user_id) REFERENCES platform.platform_user(id);

--
-- Name: memory_fact memory_fact_superseded_by_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.memory_fact
    ADD CONSTRAINT memory_fact_superseded_by_fkey FOREIGN KEY (superseded_by) REFERENCES agent.memory_fact(id);

--
-- Name: memory_fact memory_fact_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.memory_fact
    ADD CONSTRAINT memory_fact_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: memory_fact memory_fact_user_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.memory_fact
    ADD CONSTRAINT memory_fact_user_id_fkey FOREIGN KEY (user_id) REFERENCES platform.platform_user(id);

--
-- Name: message message_tenant_id_conversation_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.message
    ADD CONSTRAINT message_tenant_id_conversation_id_fkey FOREIGN KEY (tenant_id, conversation_id) REFERENCES agent.conversation(tenant_id, id) ON DELETE CASCADE;

--
-- Name: message message_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.message
    ADD CONSTRAINT message_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: message message_tenant_id_run_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.message
    ADD CONSTRAINT message_tenant_id_run_id_fkey FOREIGN KEY (tenant_id, run_id) REFERENCES agent.run(tenant_id, id) ON DELETE CASCADE;

--
-- Name: model_credential model_credential_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.model_credential
    ADD CONSTRAINT model_credential_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: model_invocation model_invocation_reservation_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.model_invocation
    ADD CONSTRAINT model_invocation_reservation_id_fkey FOREIGN KEY (reservation_id) REFERENCES agent.reservation(id) ON DELETE CASCADE;

--
-- Name: model_invocation model_invocation_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.model_invocation
    ADD CONSTRAINT model_invocation_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: model_invocation model_invocation_tenant_id_run_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.model_invocation
    ADD CONSTRAINT model_invocation_tenant_id_run_id_fkey FOREIGN KEY (tenant_id, run_id) REFERENCES agent.run(tenant_id, id) ON DELETE CASCADE;

--
-- Name: pending_work pending_work_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.pending_work
    ADD CONSTRAINT pending_work_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: reservation reservation_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.reservation
    ADD CONSTRAINT reservation_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: reservation reservation_tenant_id_run_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.reservation
    ADD CONSTRAINT reservation_tenant_id_run_id_fkey FOREIGN KEY (tenant_id, run_id) REFERENCES agent.run(tenant_id, id) ON DELETE CASCADE;

--
-- Name: run run_agent_version_fk; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.run
    ADD CONSTRAINT run_agent_version_fk FOREIGN KEY (tenant_id, agent_version_id) REFERENCES agent.agent_version(tenant_id, id);

--
-- Name: run_event run_event_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.run_event
    ADD CONSTRAINT run_event_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: run_event run_event_tenant_id_run_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.run_event
    ADD CONSTRAINT run_event_tenant_id_run_id_fkey FOREIGN KEY (tenant_id, run_id) REFERENCES agent.run(tenant_id, id) ON DELETE CASCADE;

--
-- Name: run run_tenant_id_conversation_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.run
    ADD CONSTRAINT run_tenant_id_conversation_id_fkey FOREIGN KEY (tenant_id, conversation_id) REFERENCES agent.conversation(tenant_id, id) ON DELETE CASCADE;

--
-- Name: run run_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.run
    ADD CONSTRAINT run_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: run run_user_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.run
    ADD CONSTRAINT run_user_id_fkey FOREIGN KEY (user_id) REFERENCES platform.platform_user(id);

--
-- Name: tool_execution tool_execution_tenant_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.tool_execution
    ADD CONSTRAINT tool_execution_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES platform.tenant(id);

--
-- Name: tool_execution tool_execution_tenant_id_run_id_fkey; Type: FK CONSTRAINT; Schema: agent; Owner: -
--

ALTER TABLE ONLY agent.tool_execution
    ADD CONSTRAINT tool_execution_tenant_id_run_id_fkey FOREIGN KEY (tenant_id, run_id) REFERENCES agent.run(tenant_id, id) ON DELETE CASCADE;

--
-- Name: agent; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.agent ENABLE ROW LEVEL SECURITY;

--
-- Name: agent_alias; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.agent_alias ENABLE ROW LEVEL SECURITY;

--
-- Name: agent_version; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.agent_version ENABLE ROW LEVEL SECURITY;

--
-- Name: approval; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.approval ENABLE ROW LEVEL SECURITY;

--
-- Name: audit_event; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.audit_event ENABLE ROW LEVEL SECURITY;

--
-- Name: budget; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.budget ENABLE ROW LEVEL SECURITY;

--
-- Name: budget_balance; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.budget_balance ENABLE ROW LEVEL SECURITY;

--
-- Name: conversation; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.conversation ENABLE ROW LEVEL SECURITY;

--
-- Name: idempotency_request; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.idempotency_request ENABLE ROW LEVEL SECURITY;

--
-- Name: knowledge_source; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.knowledge_source ENABLE ROW LEVEL SECURITY;

--
-- Name: memory_episode; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.memory_episode ENABLE ROW LEVEL SECURITY;

--
-- Name: memory_fact; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.memory_fact ENABLE ROW LEVEL SECURITY;

--
-- Name: message; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.message ENABLE ROW LEVEL SECURITY;

--
-- Name: model_credential; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.model_credential ENABLE ROW LEVEL SECURITY;

--
-- Name: model_invocation; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.model_invocation ENABLE ROW LEVEL SECURITY;

--
-- Name: pending_work; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.pending_work ENABLE ROW LEVEL SECURITY;

--
-- Name: reservation; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.reservation ENABLE ROW LEVEL SECURITY;

--
-- Name: run; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.run ENABLE ROW LEVEL SECURITY;

--
-- Name: run_event; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.run_event ENABLE ROW LEVEL SECURITY;

--
-- Name: agent tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.agent USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: agent_alias tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.agent_alias USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: agent_version tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.agent_version USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: approval tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.approval USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: audit_event tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.audit_event USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: budget tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.budget USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: budget_balance tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.budget_balance USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: conversation tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.conversation USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: idempotency_request tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.idempotency_request USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: knowledge_source tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.knowledge_source USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: memory_episode tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.memory_episode USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: memory_fact tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.memory_fact USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: message tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.message USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: model_credential tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.model_credential USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: model_invocation tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.model_invocation USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: pending_work tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.pending_work USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: reservation tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.reservation USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: run tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.run USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: run_event tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.run_event USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: tool_execution tenant_scope; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY tenant_scope ON agent.tool_execution USING ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)) WITH CHECK ((tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid));

--
-- Name: tool_execution; Type: ROW SECURITY; Schema: agent; Owner: -
--

ALTER TABLE agent.tool_execution ENABLE ROW LEVEL SECURITY;

--
-- Name: pending_work unscoped_read; Type: POLICY; Schema: agent; Owner: -
--

CREATE POLICY unscoped_read ON agent.pending_work FOR SELECT USING ((NULLIF(current_setting('app.tenant_id'::text, true), ''::text) IS NULL));

--
-- Name: checkpoint_blobs; Type: ROW SECURITY; Schema: agent_checkpoint; Owner: -
--

ALTER TABLE agent_checkpoint.checkpoint_blobs ENABLE ROW LEVEL SECURITY;

--
-- Name: checkpoint_writes; Type: ROW SECURITY; Schema: agent_checkpoint; Owner: -
--

ALTER TABLE agent_checkpoint.checkpoint_writes ENABLE ROW LEVEL SECURITY;

--
-- Name: checkpoints; Type: ROW SECURITY; Schema: agent_checkpoint; Owner: -
--

ALTER TABLE agent_checkpoint.checkpoints ENABLE ROW LEVEL SECURITY;

--
-- Name: checkpoint_blobs tenant_scope; Type: POLICY; Schema: agent_checkpoint; Owner: -
--

CREATE POLICY tenant_scope ON agent_checkpoint.checkpoint_blobs USING ((EXISTS ( SELECT 1
   FROM agent.run r
  WHERE ((r.id = (checkpoint_blobs.thread_id)::uuid) AND (r.tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid))))) WITH CHECK ((EXISTS ( SELECT 1
   FROM agent.run r
  WHERE ((r.id = (checkpoint_blobs.thread_id)::uuid) AND (r.tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)))));

--
-- Name: checkpoint_writes tenant_scope; Type: POLICY; Schema: agent_checkpoint; Owner: -
--

CREATE POLICY tenant_scope ON agent_checkpoint.checkpoint_writes USING ((EXISTS ( SELECT 1
   FROM agent.run r
  WHERE ((r.id = (checkpoint_writes.thread_id)::uuid) AND (r.tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid))))) WITH CHECK ((EXISTS ( SELECT 1
   FROM agent.run r
  WHERE ((r.id = (checkpoint_writes.thread_id)::uuid) AND (r.tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)))));

--
-- Name: checkpoints tenant_scope; Type: POLICY; Schema: agent_checkpoint; Owner: -
--

CREATE POLICY tenant_scope ON agent_checkpoint.checkpoints USING ((EXISTS ( SELECT 1
   FROM agent.run r
  WHERE ((r.id = (checkpoints.thread_id)::uuid) AND (r.tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid))))) WITH CHECK ((EXISTS ( SELECT 1
   FROM agent.run r
  WHERE ((r.id = (checkpoints.thread_id)::uuid) AND (r.tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid)))));

--
-- Name: SCHEMA agent; Type: ACL; Schema: -; Owner: -
--

GRANT USAGE ON SCHEMA agent TO agent_app_rw;

--
-- Name: SCHEMA agent_checkpoint; Type: ACL; Schema: -; Owner: -
--

GRANT USAGE ON SCHEMA agent_checkpoint TO agent_app_rw;

--
-- Name: FUNCTION enter_tenant(p_issuer text, p_subject text, p_tenant uuid); Type: ACL; Schema: agent; Owner: -
--

REVOKE ALL ON FUNCTION agent.enter_tenant(p_issuer text, p_subject text, p_tenant uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION agent.enter_tenant(p_issuer text, p_subject text, p_tenant uuid) TO agent_app_rw;

--
-- Name: TABLE agent; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,UPDATE ON TABLE agent.agent TO agent_app_rw;

--
-- Name: TABLE agent_alias; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,UPDATE ON TABLE agent.agent_alias TO agent_app_rw;

--
-- Name: TABLE agent_version; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT ON TABLE agent.agent_version TO agent_app_rw;

--
-- Name: TABLE approval; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.approval TO agent_app_rw;

--
-- Name: TABLE audit_event; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT ON TABLE agent.audit_event TO agent_app_rw;

--
-- Name: TABLE budget; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.budget TO agent_app_rw;

--
-- Name: TABLE budget_balance; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.budget_balance TO agent_app_rw;

--
-- Name: TABLE conversation; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.conversation TO agent_app_rw;

--
-- Name: TABLE idempotency_request; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE ON TABLE agent.idempotency_request TO agent_app_rw;

--
-- Name: TABLE knowledge_source; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE ON TABLE agent.knowledge_source TO agent_app_rw;

--
-- Name: TABLE memory_episode; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.memory_episode TO agent_app_rw;

--
-- Name: TABLE memory_fact; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.memory_fact TO agent_app_rw;

--
-- Name: TABLE message; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.message TO agent_app_rw;

--
-- Name: TABLE model_credential; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.model_credential TO agent_app_rw;

--
-- Name: TABLE model_invocation; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.model_invocation TO agent_app_rw;

--
-- Name: TABLE pending_work; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.pending_work TO agent_app_rw;

--
-- Name: TABLE reservation; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.reservation TO agent_app_rw;

--
-- Name: TABLE run; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.run TO agent_app_rw;

--
-- Name: TABLE run_event; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent.run_event TO agent_app_rw;

--
-- Name: TABLE tool_execution; Type: ACL; Schema: agent; Owner: -
--

GRANT SELECT,INSERT ON TABLE agent.tool_execution TO agent_app_rw;

--
-- Name: TABLE checkpoint_blobs; Type: ACL; Schema: agent_checkpoint; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent_checkpoint.checkpoint_blobs TO agent_app_rw;

--
-- Name: TABLE checkpoint_writes; Type: ACL; Schema: agent_checkpoint; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent_checkpoint.checkpoint_writes TO agent_app_rw;

--
-- Name: TABLE checkpoints; Type: ACL; Schema: agent_checkpoint; Owner: -
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE agent_checkpoint.checkpoints TO agent_app_rw;
