-- =============================================================================
-- Talk2Everything framework schema (T2E) - clean installation
-- =============================================================================
-- Target database : Oracle Database / Autonomous Database
-- Target owner    : T2E (or another dedicated application schema)
-- Generated from : app/database.py plus the deployed framework catalog
-- Catalog checked: 2026-07-10
--
-- Run this script while connected as the target schema owner, for example:
--   sql T2E/<password>@<service> @scripts/install_t2e_schema.sql
--
-- This is a clean-install script, not an in-place upgrade script. It fails when
-- any framework table or named T2E sequence/trigger already exists. Oracle DDL
-- commits implicitly, so install into an empty schema and correct any failure
-- before retrying.
--
-- Object coverage in the deployed framework catalog:
--   * 21 tables (including constraints and identity generators)
--   * application indexes, including unique indexes
--   * 6 compatibility sequences
--   * 6 before-insert triggers
--   * essential, portable configuration DML
--
-- No framework views, materialized views, synonyms, database links, types,
-- packages, procedures, functions, or scheduled jobs currently exist in the
-- T2E application schema. Oracle-managed LOB indexes and ISEQ$$_ identity
-- sequences are generated automatically and must not be scripted explicitly.
--
-- WORKFLOW_DEFINITIONS exists in the deployed framework catalog (from the
-- Workflow feature line) although it is not present in this checkout's ORM.
-- It is retained here so a new framework schema has full deployed coverage.
--
-- Portability and security:
--   * Tablespace, storage, wallet, and schema-qualified clauses are omitted.
--   * Secrets and instance-specific credentials are never seeded.
--   * Edit the two internal MCP URLs in section 6 when the service DNS names
--     differ from the deployment-guide defaults.
-- =============================================================================

WHENEVER SQLERROR EXIT SQL.SQLCODE ROLLBACK
SET DEFINE OFF
SET ECHO ON
SET SERVEROUTPUT ON

PROMPT Checking that the target schema does not already contain T2E objects...

DECLARE
    l_existing_objects PLS_INTEGER;
BEGIN
    SELECT COUNT(*)
      INTO l_existing_objects
      FROM user_objects
     WHERE (
               object_type = 'TABLE'
           AND object_name IN (
               'MCP_SERVERS',
               'APP_SETTINGS',
               'MODEL_CONFIGS',
               'MCP_TOOL_VISIBILITY',
               'MCP_TOOL_DESCRIPTION_OVERRIDE',
               'MCP_TOOL_APPROVAL_CONFIG',
               'WORKER_AGENTS',
               'WORKFLOW_DEFINITIONS',
               'AGENT_CENTER_AGENTS',
               'AGENT_CENTER_REVISIONS',
               'AGENT_CENTER_REVISION_TOOLS',
               'AGENT_CENTER_TOOL_BINDINGS',
               'CONVERSATIONS',
               'CHAT_MESSAGES',
               'CHAT_MESSAGE_ATTACHMENTS',
               'SQL_SANDBOX_VERSIONS',
               'AGENT_CENTER_A2A_CONTEXTS',
               'WORKER_AGENT_TOOL_MAPPINGS',
               'A2A_THREAD_MAPPINGS',
               'DASHBOARDS',
               'DASHBOARD_VISUALIZATIONS'
           )
           )
        OR object_name IN (
               'T2E_MCP_SERVERS_ID_SEQ',
               'T2E_CONVERSATIONS_ID_SEQ',
               'T2E_CHAT_MSG_ID_SEQ',
               'T2E_MSG_ATTACH_ID_SEQ',
               'T2E_SQL_SB_VER_ID_SEQ',
               'T2E_MODEL_CONFIGS_ID_SEQ',
               'T2E_MCP_SERVERS_BI',
               'T2E_CONVERSATIONS_BI',
               'T2E_CHAT_MESSAGES_BI',
               'T2E_MSG_ATTACH_BI',
               'T2E_SQL_SB_VER_BI',
               'T2E_MODEL_CONFIGS_BI'
           );

    IF l_existing_objects > 0 THEN
        raise_application_error(
            -20001,
            'T2E framework objects already exist. Use an empty schema or an upgrade script.'
        );
    END IF;
END;
/

-- =============================================================================
-- 1. Root tables: no foreign-key dependencies
-- =============================================================================

PROMPT Creating root tables...

-- Legacy-compatible ID column: populated by T2E_MCP_SERVERS_BI in section 4.
CREATE TABLE mcp_servers (
    id                         NUMBER NOT NULL,
    name                       VARCHAR2(255 CHAR) NOT NULL,
    transport_type             VARCHAR2(50 CHAR) NOT NULL,
    url                        VARCHAR2(1024 CHAR),
    api_key                    VARCHAR2(1024 CHAR),
    command                    CLOB,
    args                       CLOB,
    env                        CLOB,
    cwd                        VARCHAR2(1024 CHAR),
    is_active                  NUMBER NOT NULL,
    exclude_optional_params    NUMBER NOT NULL,
    include_in_llm             NUMBER NOT NULL,
    system_instruction         CLOB,
    auth_type                  VARCHAR2(50 CHAR),
    token_url                  VARCHAR2(1024 CHAR),
    token_username             VARCHAR2(255 CHAR),
    token_password             VARCHAR2(1024 CHAR),
    token_grant_type           VARCHAR2(100 CHAR),
    token_request_format       VARCHAR2(20 CHAR),
    oauth2_access_token_url    VARCHAR2(1024 CHAR),
    oauth2_client_id           VARCHAR2(255 CHAR),
    oauth2_client_secret       VARCHAR2(1024 CHAR),
    oauth2_scope               VARCHAR2(1024 CHAR),
    CONSTRAINT pk_mcp_servers PRIMARY KEY (id)
);

CREATE TABLE app_settings (
    key      VARCHAR2(255 CHAR) NOT NULL,
    value    CLOB,
    CONSTRAINT pk_app_settings PRIMARY KEY (key)
);

-- Legacy-compatible ID column: populated by T2E_MODEL_CONFIGS_BI in section 4.
CREATE TABLE model_configs (
    id             NUMBER NOT NULL,
    model_id       VARCHAR2(255 CHAR) NOT NULL,
    enabled        NUMBER NOT NULL,
    text_input     NUMBER NOT NULL,
    image_input    NUMBER NOT NULL,
    pdf_input      NUMBER NOT NULL,
    web_search     NUMBER NOT NULL,
    CONSTRAINT pk_model_configs PRIMARY KEY (id),
    CONSTRAINT uq_model_configs_model_id UNIQUE (model_id)
);

CREATE TABLE mcp_tool_visibility (
    tool_name    VARCHAR2(255 CHAR) NOT NULL,
    enabled      NUMBER NOT NULL,
    CONSTRAINT pk_mcp_tool_visibility PRIMARY KEY (tool_name)
);

CREATE TABLE mcp_tool_description_override (
    tool_name      VARCHAR2(255 CHAR) NOT NULL,
    description    CLOB NOT NULL,
    CONSTRAINT pk_mcp_tool_desc_override PRIMARY KEY (tool_name)
);

CREATE TABLE mcp_tool_approval_config (
    tool_name                 VARCHAR2(255 CHAR) NOT NULL,
    require_approval          NUMBER NOT NULL,
    primary_action_label      VARCHAR2(50 CHAR) NOT NULL,
    secondary_action_label    VARCHAR2(50 CHAR) NOT NULL,
    CONSTRAINT pk_mcp_tool_approval_config PRIMARY KEY (tool_name)
);

CREATE TABLE worker_agents (
    id                                  NUMBER GENERATED BY DEFAULT AS IDENTITY,
    name                                VARCHAR2(255 CHAR) NOT NULL,
    description                         CLOB,
    system_prompt                       CLOB,
    model_id                            VARCHAR2(255 CHAR),
    a2a_discovery_url                   VARCHAR2(1024 CHAR),
    a2a_catalog_url                     VARCHAR2(1024 CHAR),
    a2a_search_query                    VARCHAR2(255 CHAR),
    a2a_auth_type                       VARCHAR2(50 CHAR),
    a2a_auth_token                      CLOB,
    a2a_token_url                       VARCHAR2(1024 CHAR),
    a2a_user                            VARCHAR2(255 CHAR),
    a2a_password                        VARCHAR2(1024 CHAR),
    a2a_scope                           VARCHAR2(1024 CHAR),
    a2a_continuation_enabled            NUMBER NOT NULL,
    a2a_continuation_extract_paths      CLOB,
    a2a_continuation_inject_path        VARCHAR2(255 CHAR),
    delegation_input_mode               VARCHAR2(40 CHAR) NOT NULL,
    response_mode                       VARCHAR2(20 CHAR) NOT NULL,
    is_active                           NUMBER NOT NULL,
    created_at                          DATE NOT NULL,
    CONSTRAINT pk_worker_agents PRIMARY KEY (id),
    CONSTRAINT uq_worker_agents_name UNIQUE (name)
);

-- Deployed Workflow feature-line object; its portable built-in is seeded below.
CREATE TABLE workflow_definitions (
    id                 NUMBER GENERATED BY DEFAULT AS IDENTITY,
    slug               VARCHAR2(255 CHAR) NOT NULL,
    name               VARCHAR2(255 CHAR) NOT NULL,
    description        CLOB,
    is_builtin         NUMBER NOT NULL,
    is_enabled         NUMBER NOT NULL,
    definition_json    CLOB NOT NULL,
    created_at         DATE NOT NULL,
    updated_at         DATE NOT NULL,
    CONSTRAINT pk_workflow_definitions PRIMARY KEY (id)
);

CREATE TABLE agent_center_agents (
    id                      NUMBER GENERATED BY DEFAULT AS IDENTITY,
    slug                    VARCHAR2(255 CHAR) NOT NULL,
    name                    VARCHAR2(255 CHAR) NOT NULL,
    description             CLOB,
    icon_key                VARCHAR2(100 CHAR),
    category                VARCHAR2(100 CHAR),
    display_order           NUMBER NOT NULL,
    status                  VARCHAR2(20 CHAR) NOT NULL,
    draft_config_json       CLOB NOT NULL,
    current_revision_id     NUMBER,
    created_at              DATE NOT NULL,
    updated_at              DATE NOT NULL,
    CONSTRAINT pk_agent_center_agents PRIMARY KEY (id)
);

CREATE TABLE dashboards (
    id            NUMBER GENERATED BY DEFAULT AS IDENTITY,
    user_name     VARCHAR2(255 CHAR) NOT NULL,
    name          VARCHAR2(255 CHAR) NOT NULL,
    created_at    DATE NOT NULL,
    updated_at    DATE NOT NULL,
    CONSTRAINT pk_dashboards PRIMARY KEY (id)
);

CREATE TABLE a2a_thread_mappings (
    id                NUMBER GENERATED BY DEFAULT AS IDENTITY,
    thread_id         VARCHAR2(255 CHAR) NOT NULL,
    worker_name       VARCHAR2(255 CHAR) NOT NULL,
    a2a_context_id    VARCHAR2(255 CHAR) NOT NULL,
    created_at        DATE NOT NULL,
    CONSTRAINT pk_a2a_thread_mappings PRIMARY KEY (id)
);

-- =============================================================================
-- 2. Child tables, ordered by foreign-key dependency
-- =============================================================================

PROMPT Creating dependency-ordered child tables...

CREATE TABLE agent_center_revisions (
    id                              NUMBER GENERATED BY DEFAULT AS IDENTITY,
    agent_id                        NUMBER NOT NULL,
    revision_number                 NUMBER NOT NULL,
    runtime_type                    VARCHAR2(20 CHAR) NOT NULL,
    system_prompt                   CLOB,
    scope_instructions              CLOB NOT NULL,
    allowed_examples_json           CLOB NOT NULL,
    denied_examples_json            CLOB NOT NULL,
    refusal_message                 CLOB NOT NULL,
    model_id                        VARCHAR2(255 CHAR),
    require_capability_evidence     NUMBER NOT NULL,
    a2a_config_json                 CLOB,
    created_at                      DATE NOT NULL,
    CONSTRAINT pk_agent_center_revisions PRIMARY KEY (id),
    CONSTRAINT uq_agent_center_revision UNIQUE (agent_id, revision_number),
    CONSTRAINT fk_agent_revision_agent
        FOREIGN KEY (agent_id)
        REFERENCES agent_center_agents (id)
        ON DELETE CASCADE
);

CREATE TABLE agent_center_revision_tools (
    id                        NUMBER GENERATED BY DEFAULT AS IDENTITY,
    agent_revision_id         NUMBER NOT NULL,
    mcp_server_id             NUMBER NOT NULL,
    original_tool_name        VARCHAR2(255 CHAR) NOT NULL,
    runtime_tool_name         VARCHAR2(255 CHAR) NOT NULL,
    schema_hash               VARCHAR2(64 CHAR),
    approval_required         NUMBER NOT NULL,
    primary_action_label      VARCHAR2(50 CHAR) NOT NULL,
    secondary_action_label    VARCHAR2(50 CHAR) NOT NULL,
    CONSTRAINT pk_agent_center_revision_tools PRIMARY KEY (id),
    CONSTRAINT uq_agent_center_revision_tool
        UNIQUE (agent_revision_id, runtime_tool_name),
    CONSTRAINT fk_agent_rev_tool_revision
        FOREIGN KEY (agent_revision_id)
        REFERENCES agent_center_revisions (id)
        ON DELETE CASCADE,
    CONSTRAINT fk_agent_rev_tool_mcp_server
        FOREIGN KEY (mcp_server_id)
        REFERENCES mcp_servers (id)
);

CREATE TABLE agent_center_tool_bindings (
    id                          NUMBER GENERATED BY DEFAULT AS IDENTITY,
    agent_revision_tool_id      NUMBER NOT NULL,
    parameter_path              VARCHAR2(512 CHAR) NOT NULL,
    source_type                 VARCHAR2(30 CHAR) NOT NULL,
    value_json                  CLOB,
    source_key                  VARCHAR2(255 CHAR),
    CONSTRAINT pk_agent_center_tool_bindings PRIMARY KEY (id),
    CONSTRAINT uq_agent_center_tool_binding
        UNIQUE (agent_revision_tool_id, parameter_path),
    CONSTRAINT fk_agent_tool_binding_tool
        FOREIGN KEY (agent_revision_tool_id)
        REFERENCES agent_center_revision_tools (id)
        ON DELETE CASCADE
);

-- Legacy-compatible ID column: populated by T2E_CONVERSATIONS_BI in section 4.
-- The two agent FKs are declared by the current ORM. They are intentionally
-- included even though an older deployed schema migration added only columns.
CREATE TABLE conversations (
    id                    NUMBER NOT NULL,
    title                 VARCHAR2(255 CHAR) NOT NULL,
    user_name             VARCHAR2(255 CHAR) NOT NULL,
    created_at            DATE NOT NULL,
    updated_at            DATE NOT NULL,
    conversation_kind     VARCHAR2(30 CHAR) DEFAULT 'standard' NOT NULL,
    agent_id              NUMBER,
    agent_revision_id     NUMBER,
    CONSTRAINT pk_conversations PRIMARY KEY (id),
    CONSTRAINT fk_conversation_agent
        FOREIGN KEY (agent_id)
        REFERENCES agent_center_agents (id),
    CONSTRAINT fk_conversation_agent_revision
        FOREIGN KEY (agent_revision_id)
        REFERENCES agent_center_revisions (id)
);

-- Legacy-compatible ID column: populated by T2E_CHAT_MESSAGES_BI in section 4.
CREATE TABLE chat_messages (
    id                    NUMBER NOT NULL,
    role                  VARCHAR2(50 CHAR) NOT NULL,
    content               CLOB NOT NULL,
    created_at            DATE NOT NULL,
    conversation_id       NUMBER NOT NULL,
    execution_metadata    CLOB,
    CONSTRAINT pk_chat_messages PRIMARY KEY (id),
    CONSTRAINT fk_chat_message_conversation
        FOREIGN KEY (conversation_id)
        REFERENCES conversations (id)
);

-- Legacy-compatible ID column: populated by T2E_MSG_ATTACH_BI in section 4.
CREATE TABLE chat_message_attachments (
    id                 NUMBER NOT NULL,
    message_id         NUMBER NOT NULL,
    mime_type          CLOB NOT NULL,
    data_bytes         BLOB NOT NULL,
    thumbnail_bytes    BLOB,
    file_name          CLOB,
    created_at         DATE NOT NULL,
    CONSTRAINT pk_chat_message_attachments PRIMARY KEY (id),
    CONSTRAINT fk_message_attachment_message
        FOREIGN KEY (message_id)
        REFERENCES chat_messages (id)
        ON DELETE CASCADE
);

-- Legacy-compatible ID column: populated by T2E_SQL_SB_VER_BI in section 4.
CREATE TABLE sql_sandbox_versions (
    id                NUMBER NOT NULL,
    message_id        NUMBER NOT NULL,
    version_number    NUMBER NOT NULL,
    sql_query         CLOB NOT NULL,
    results_json      CLOB,
    analysis          CLOB,
    created_at        DATE NOT NULL,
    CONSTRAINT pk_sql_sandbox_versions PRIMARY KEY (id),
    CONSTRAINT fk_sql_sandbox_version_message
        FOREIGN KEY (message_id)
        REFERENCES chat_messages (id)
        ON DELETE CASCADE
);

CREATE TABLE agent_center_a2a_contexts (
    id                    NUMBER GENERATED BY DEFAULT AS IDENTITY,
    conversation_id       NUMBER NOT NULL,
    agent_revision_id     NUMBER NOT NULL,
    remote_agent_key      VARCHAR2(255 CHAR) NOT NULL,
    remote_context_id     VARCHAR2(255 CHAR) NOT NULL,
    created_at            DATE NOT NULL,
    updated_at            DATE NOT NULL,
    CONSTRAINT pk_agent_center_a2a_contexts PRIMARY KEY (id),
    CONSTRAINT uq_agent_center_a2a_context
        UNIQUE (conversation_id, agent_revision_id),
    CONSTRAINT fk_agent_a2a_context_conversation
        FOREIGN KEY (conversation_id)
        REFERENCES conversations (id)
        ON DELETE CASCADE,
    CONSTRAINT fk_agent_a2a_context_revision
        FOREIGN KEY (agent_revision_id)
        REFERENCES agent_center_revisions (id)
);

CREATE TABLE worker_agent_tool_mappings (
    id                 NUMBER GENERATED BY DEFAULT AS IDENTITY,
    worker_agent_id    NUMBER NOT NULL,
    tool_name          VARCHAR2(255 CHAR) NOT NULL,
    CONSTRAINT pk_worker_agent_tool_mappings PRIMARY KEY (id),
    CONSTRAINT fk_worker_tool_mapping_worker
        FOREIGN KEY (worker_agent_id)
        REFERENCES worker_agents (id)
        ON DELETE CASCADE
);

CREATE TABLE dashboard_visualizations (
    id              NUMBER GENERATED BY DEFAULT AS IDENTITY,
    dashboard_id    NUMBER NOT NULL,
    title           VARCHAR2(255 CHAR) NOT NULL,
    sql_query       CLOB NOT NULL,
    vega_spec       CLOB NOT NULL,
    viz_type        VARCHAR2(50 CHAR) NOT NULL,
    x_field         VARCHAR2(255 CHAR),
    y_field         VARCHAR2(255 CHAR),
    z_field         VARCHAR2(255 CHAR),
    "size"          VARCHAR2(20 CHAR) NOT NULL,
    order_index     NUMBER NOT NULL,
    created_at      DATE NOT NULL,
    updated_at      DATE NOT NULL,
    CONSTRAINT pk_dashboard_visualizations PRIMARY KEY (id),
    CONSTRAINT fk_dashboard_viz_dashboard
        FOREIGN KEY (dashboard_id)
        REFERENCES dashboards (id)
        ON DELETE CASCADE
);

-- =============================================================================
-- 3. Application indexes
-- =============================================================================
-- Unique constraints above create their own backing indexes. The indexes below
-- are the independently declared application indexes. The three CONVERSATIONS
-- indexes are present in the ORM but were absent from the legacy migrated
-- catalog, so a clean installation creates them as intended.
-- =============================================================================

PROMPT Creating application indexes...

CREATE INDEX ix_a2a_thread_mappings_thread_id
    ON a2a_thread_mappings (thread_id);

CREATE INDEX ix_agent_center_a2a_contexts_agent_revision_id
    ON agent_center_a2a_contexts (agent_revision_id);

CREATE INDEX ix_agent_center_a2a_contexts_conversation_id
    ON agent_center_a2a_contexts (conversation_id);

CREATE INDEX ix_agent_center_agents_current_revision_id
    ON agent_center_agents (current_revision_id);

CREATE UNIQUE INDEX ix_agent_center_agents_slug
    ON agent_center_agents (slug);

CREATE INDEX ix_agent_center_agents_status
    ON agent_center_agents (status);

CREATE INDEX ix_agent_center_revisions_agent_id
    ON agent_center_revisions (agent_id);

CREATE INDEX ix_agent_center_revision_tools_agent_revision_id
    ON agent_center_revision_tools (agent_revision_id);

CREATE INDEX ix_agent_center_revision_tools_mcp_server_id
    ON agent_center_revision_tools (mcp_server_id);

CREATE INDEX ix_agent_center_tool_bindings_agent_revision_tool_id
    ON agent_center_tool_bindings (agent_revision_tool_id);

CREATE INDEX ix_chat_messages_conversation_id
    ON chat_messages (conversation_id);

CREATE INDEX ix_chat_message_attachments_message_id
    ON chat_message_attachments (message_id);

CREATE INDEX ix_conversations_agent_id
    ON conversations (agent_id);

CREATE INDEX ix_conversations_agent_revision_id
    ON conversations (agent_revision_id);

CREATE INDEX ix_conversations_conversation_kind
    ON conversations (conversation_kind);

CREATE INDEX ix_dashboards_user_name
    ON dashboards (user_name);

CREATE INDEX ix_dashboard_visualizations_dashboard_id
    ON dashboard_visualizations (dashboard_id);

CREATE INDEX ix_sql_sandbox_versions_message_id
    ON sql_sandbox_versions (message_id);

CREATE INDEX ix_worker_agent_tool_mappings_worker_agent_id
    ON worker_agent_tool_mappings (worker_agent_id);

CREATE UNIQUE INDEX ix_workflow_definitions_slug
    ON workflow_definitions (slug);

-- =============================================================================
-- 4. Compatibility sequences and triggers
-- =============================================================================
-- These six deployed tables predate identity columns. Their named sequences and
-- triggers are part of the framework catalog and allow application inserts to
-- omit ID. Other numeric-ID tables use Oracle identity columns in their table
-- definitions and therefore require no hand-maintained sequence or trigger.
-- =============================================================================

PROMPT Creating compatibility sequences...

CREATE SEQUENCE t2e_mcp_servers_id_seq
    START WITH 1 INCREMENT BY 1 NOCACHE NOCYCLE NOORDER;

CREATE SEQUENCE t2e_conversations_id_seq
    START WITH 1 INCREMENT BY 1 NOCACHE NOCYCLE NOORDER;

CREATE SEQUENCE t2e_chat_msg_id_seq
    START WITH 1 INCREMENT BY 1 NOCACHE NOCYCLE NOORDER;

CREATE SEQUENCE t2e_msg_attach_id_seq
    START WITH 1 INCREMENT BY 1 NOCACHE NOCYCLE NOORDER;

CREATE SEQUENCE t2e_sql_sb_ver_id_seq
    START WITH 1 INCREMENT BY 1 NOCACHE NOCYCLE NOORDER;

CREATE SEQUENCE t2e_model_configs_id_seq
    START WITH 1 INCREMENT BY 1 NOCACHE NOCYCLE NOORDER;

PROMPT Creating compatibility triggers...

CREATE OR REPLACE TRIGGER t2e_mcp_servers_bi
    BEFORE INSERT ON mcp_servers
    FOR EACH ROW
    WHEN (NEW.id IS NULL)
BEGIN
    SELECT t2e_mcp_servers_id_seq.NEXTVAL INTO :NEW.id FROM dual;
END;
/

CREATE OR REPLACE TRIGGER t2e_conversations_bi
    BEFORE INSERT ON conversations
    FOR EACH ROW
    WHEN (NEW.id IS NULL)
BEGIN
    SELECT t2e_conversations_id_seq.NEXTVAL INTO :NEW.id FROM dual;
END;
/

CREATE OR REPLACE TRIGGER t2e_chat_messages_bi
    BEFORE INSERT ON chat_messages
    FOR EACH ROW
    WHEN (NEW.id IS NULL)
BEGIN
    SELECT t2e_chat_msg_id_seq.NEXTVAL INTO :NEW.id FROM dual;
END;
/

CREATE OR REPLACE TRIGGER t2e_msg_attach_bi
    BEFORE INSERT ON chat_message_attachments
    FOR EACH ROW
    WHEN (NEW.id IS NULL)
BEGIN
    SELECT t2e_msg_attach_id_seq.NEXTVAL INTO :NEW.id FROM dual;
END;
/

CREATE OR REPLACE TRIGGER t2e_sql_sb_ver_bi
    BEFORE INSERT ON sql_sandbox_versions
    FOR EACH ROW
    WHEN (NEW.id IS NULL)
BEGIN
    SELECT t2e_sql_sb_ver_id_seq.NEXTVAL INTO :NEW.id FROM dual;
END;
/

CREATE OR REPLACE TRIGGER t2e_model_configs_bi
    BEFORE INSERT ON model_configs
    FOR EACH ROW
    WHEN (NEW.id IS NULL)
BEGIN
    SELECT t2e_model_configs_id_seq.NEXTVAL INTO :NEW.id FROM dual;
END;
/

-- =============================================================================
-- 5. Essential portable configuration
-- =============================================================================
-- MERGE makes the seed safe to reuse independently of the clean-install DDL.
-- Values mirror app/app_settings.py and app/database.py defaults. Blank prompts
-- are stored as NULL because Oracle treats an empty VARCHAR2 as NULL; the
-- application then supplies its built-in prompt templates.
-- =============================================================================

PROMPT Seeding portable application defaults...

MERGE INTO app_settings d
USING (
    SELECT 'system_prompt' AS setting_key,
           CAST(NULL AS VARCHAR2(4000)) AS setting_value FROM dual
    UNION ALL SELECT 'agent_mode', 'react' FROM dual
    UNION ALL SELECT 'active_workflow_slug', 'nl2sql_optional_visualization' FROM dual
    UNION ALL SELECT 'supervisor_prompt', NULL FROM dual
    UNION ALL SELECT 'answer_trace_enabled', 'true' FROM dual
    UNION ALL SELECT 'execution_details_enabled', 'true' FROM dual
    UNION ALL SELECT 'nl2sql_right_panel_enabled', 'false' FROM dual
    UNION ALL SELECT 'sql_sandbox_enabled', 'true' FROM dual
    UNION ALL SELECT 'dashboards_enabled', 'true' FROM dual
    UNION ALL SELECT 'clipboard_image_paste_enabled', 'true' FROM dual
    UNION ALL SELECT 'file_upload_enabled', 'true' FROM dual
    UNION ALL SELECT 'web_search_enabled', 'true' FROM dual
    UNION ALL SELECT 'dashboard_sql_tool_name', NULL FROM dual
) s
ON (d.key = s.setting_key)
WHEN NOT MATCHED THEN
    INSERT (key, value)
    VALUES (s.setting_key, TO_CLOB(s.setting_value));

-- Built-in definition used when the Workflow feature line is deployed. Keeping
-- this seed here makes WORKFLOW_DEFINITIONS usable while remaining harmless to
-- releases that do not expose Workflow mode.
MERGE INTO workflow_definitions d
USING (
    SELECT
        'nl2sql_optional_visualization' AS slug,
        'NL2SQL with Optional Visualization' AS name,
        'Deterministic analytics workflow that runs NL2SQL, executes the query, and generates a chart only when the result is chartable.' AS description,
        q'~{"kind": "nl2sql_optional_visualization", "version": 2, "tools": {"connect": "", "generate_sql": "", "execute_sql": "", "visualize": ""}, "steps": [{"id": "determine_subject_area", "label": "Determine Subject Area", "tool": "", "instruction": "Determine the best subject area for the user's analytics question."}, {"id": "generate_sql", "label": "Generate SQL", "tool": "", "instruction": "Generate the SQL needed to answer the user's analytics question."}, {"id": "execute_sql", "label": "Execute SQL", "tool": "", "instruction": "Execute the generated SQL from the previous step."}, {"id": "generate_visualization", "label": "Generate Visualization", "tool": "", "instruction": "Generate a visualization specification from the executed SQL result.", "run_if_chartable": true}], "visualization": {"enabled": true, "auto_when_chartable": true, "respect_user_no_chart": true, "require_explicit_chart_request": false}, "final_answer": {"include_sql": true, "include_table": true, "include_visualization_note": true}, "limits": {"max_tool_calls": 8, "timeout_seconds": 120}}~' AS definition_json
    FROM dual
) s
ON (d.slug = s.slug)
WHEN NOT MATCHED THEN
    INSERT (
        slug,
        name,
        description,
        is_builtin,
        is_enabled,
        definition_json,
        created_at,
        updated_at
    )
    VALUES (
        s.slug,
        s.name,
        TO_CLOB(s.description),
        1,
        1,
        TO_CLOB(s.definition_json),
        SYSDATE,
        SYSDATE
    );

-- =============================================================================
-- 6. Essential internal MCP registrations
-- =============================================================================
-- These are portable container-service defaults from docs/DEPLOYMENT_OCI.md.
-- Change the URLs before running when the target uses different DNS names,
-- ports, paths, or an external ingress. No API keys, passwords, OAuth secrets,
-- commands, environment JSON, or local working directories are inserted.
-- Existing rows are not overwritten when this DML is run separately.
-- For a like-for-like configuration import that preserves source IDs, skip this
-- section and import MCP_SERVERS first; otherwise remap dependent MCP_SERVER_ID
-- values in AGENT_CENTER_REVISION_TOOLS to the newly generated target IDs.
-- =============================================================================

PROMPT Registering internal MCP services without credentials...

MERGE INTO mcp_servers d
USING (
    SELECT 'AgenticTools' AS name,
           'sse' AS transport_type,
           'http://mcp-agentic:8081/sse' AS url,
           1 AS is_active,
           0 AS exclude_optional_params,
           1 AS include_in_llm
      FROM dual
    UNION ALL
    SELECT 'NL2SQL',
           'sse',
           'http://mcp-nl2sql:8082/sse',
           1,
           0,
           1
      FROM dual
) s
ON (d.name = s.name)
WHEN NOT MATCHED THEN
    INSERT (
        name,
        transport_type,
        url,
        is_active,
        exclude_optional_params,
        include_in_llm,
        auth_type
    )
    VALUES (
        s.name,
        s.transport_type,
        s.url,
        s.is_active,
        s.exclude_optional_params,
        s.include_in_llm,
        'none'
    );

COMMIT;

-- =============================================================================
-- 7. Configuration migration guidance
-- =============================================================================
-- For a like-for-like migration, export only configuration that is actually
-- required in the target and load it in this dependency order:
--
--   1. MCP_SERVERS (remove/re-key API_KEY, TOKEN_PASSWORD,
--      OAUTH2_CLIENT_SECRET, and secrets embedded in ENV)
--   2. MODEL_CONFIGS, APP_SETTINGS
--   3. MCP_TOOL_VISIBILITY, MCP_TOOL_DESCRIPTION_OVERRIDE,
--      MCP_TOOL_APPROVAL_CONFIG
--   4. WORKER_AGENTS, then WORKER_AGENT_TOOL_MAPPINGS
--   5. WORKFLOW_DEFINITIONS (only when the Workflow runtime is deployed)
--   6. AGENT_CENTER_AGENTS, AGENT_CENTER_REVISIONS,
--      AGENT_CENTER_REVISION_TOOLS, AGENT_CENTER_TOOL_BINDINGS
--      (remap MCP_SERVER_ID unless source MCP server IDs were preserved)
--
-- Do not treat conversations, chat messages, attachments, sandbox versions,
-- A2A thread/context mappings, dashboards, or visualizations as installation
-- configuration. Migrate those separately only when historical/user data is
-- explicitly required, using the same parent-before-child dependency order.
-- After importing explicit IDs, advance identity/compatibility generators past
-- MAX(ID) before accepting application traffic.

-- =============================================================================
-- 8. Installation verification
-- =============================================================================

PROMPT Verifying installed T2E object status...

SELECT object_type, status, COUNT(*) AS object_count
  FROM user_objects
 WHERE object_name IN (
           'MCP_SERVERS',
           'APP_SETTINGS',
           'MODEL_CONFIGS',
           'MCP_TOOL_VISIBILITY',
           'MCP_TOOL_DESCRIPTION_OVERRIDE',
           'MCP_TOOL_APPROVAL_CONFIG',
           'WORKER_AGENTS',
           'WORKFLOW_DEFINITIONS',
           'AGENT_CENTER_AGENTS',
           'AGENT_CENTER_REVISIONS',
           'AGENT_CENTER_REVISION_TOOLS',
           'AGENT_CENTER_TOOL_BINDINGS',
           'CONVERSATIONS',
           'CHAT_MESSAGES',
           'CHAT_MESSAGE_ATTACHMENTS',
           'SQL_SANDBOX_VERSIONS',
           'AGENT_CENTER_A2A_CONTEXTS',
           'WORKER_AGENT_TOOL_MAPPINGS',
           'A2A_THREAD_MAPPINGS',
           'DASHBOARDS',
           'DASHBOARD_VISUALIZATIONS',
           'T2E_MCP_SERVERS_ID_SEQ',
           'T2E_CONVERSATIONS_ID_SEQ',
           'T2E_CHAT_MSG_ID_SEQ',
           'T2E_MSG_ATTACH_ID_SEQ',
           'T2E_SQL_SB_VER_ID_SEQ',
           'T2E_MODEL_CONFIGS_ID_SEQ',
           'T2E_MCP_SERVERS_BI',
           'T2E_CONVERSATIONS_BI',
           'T2E_CHAT_MESSAGES_BI',
           'T2E_MSG_ATTACH_BI',
           'T2E_SQL_SB_VER_BI',
           'T2E_MODEL_CONFIGS_BI'
       )
 GROUP BY object_type, status
 ORDER BY object_type, status;

SELECT key, DBMS_LOB.SUBSTR(value, 200, 1) AS value
  FROM app_settings
 ORDER BY key;

SELECT id, name, transport_type, url, is_active, include_in_llm
  FROM mcp_servers
 ORDER BY id;

PROMPT T2E framework schema installation completed successfully.
