-- =============================================================================
-- Talk2Everything NL2SQL MCP framework schema - clean installation
-- =============================================================================
-- Target database : Oracle Autonomous Database / Oracle Database with the
--                   required DBMS_CLOUD_AI_AGENT features
-- Target owner    : NL2SQL (or another dedicated NL2SQL MCP schema)
-- Generated from : nl2sql_mcp_server.py and scripts/adb_nl2sql_*.sql
-- Catalog checked: 2026-07-11
--
-- Run this entry point while connected as the NL2SQL schema owner:
--   sql NL2SQL/<password>@<service> @scripts/install_nl2sql_schema.sql
--
-- Keep these sibling modules beside this file. SQL*Plus/SQLcl @@ resolves them
-- relative to this installation script:
--   * adb_nl2sql_mcp_tools.sql
--   * adb_nl2sql_export_jobs.sql
--
-- This is a clean-install script, not an in-place upgrade script. It fails if
-- any NL2SQL MCP framework table or stored-code object already exists. Oracle
-- DDL commits implicitly, so use an empty target schema and correct any failure
-- before retrying.
--
-- Framework object coverage:
--   * 3 tables
--       - NL2_SUBJECT_AREA_TABLE_MAP
--       - NL2_SUBJECT_AREA_SIGNAL_LIB
--       - NL2SQL_EXPORT_JOBS
--   * 4 independent indexes, plus primary-key backing indexes
--   * 2 package specifications and 2 package bodies
--   * 6 standalone wrapper functions
--   * 6 DBMS_CLOUD_AI_AGENT MCP tool registrations
--   * an optional cross-schema EXECUTE grant to T2E
--
-- Deliberate exclusions:
--   * all subject-area business/data tables and views, including NL2_HR_*,
--     NL2_SC_*, AI_FCCS_*, AI_HR_*, IPO_*, SM_*, and similar domain objects
--   * all sample, synthetic, evaluation, golden-dataset, and business data
--   * rows in the subject-area map and signal library, because those rows point
--     to subject-area objects and belong with their respective subject installer
--   * unrelated packages, functions, procedures, types, jobs, models, chat
--     tables, RAG objects, and application artifacts found in the shared source
--     schema
--
-- The repository's generic NL2SQL_ADB_MCP_PKG source is authoritative here.
-- Subject-specific extensions found in the shared deployed package (including
-- dependencies on IPO_* tables) are intentionally excluded.
--
-- There are no framework sequences, triggers, views, materialized views,
-- synonyms, database links, object types, standalone procedures, static
-- scheduler jobs, or mining models. NL2SQL_EXPORT_PKG creates short-lived
-- scheduler jobs dynamically when an export is requested.
--
-- Prerequisites that this schema-owner script cannot provision:
--   * CREATE TABLE, CREATE INDEX, CREATE PROCEDURE, and CREATE JOB privileges
--   * EXECUTE access to DBMS_SQL, DBMS_CLOUD, DBMS_CLOUD_AI_AGENT,
--     DBMS_SCHEDULER, and the Oracle JSON object types used by the packages
--   * an enabled OCI resource principal and schema-local
--     OCI$RESOURCE_PRINCIPAL credential when full-result export is enabled
--   * Object Storage IAM permission for the configured export bucket
-- =============================================================================

WHENEVER SQLERROR EXIT SQL.SQLCODE ROLLBACK
SET DEFINE OFF
SET ECHO ON
SET SERVEROUTPUT ON

PROMPT Checking that the target schema has no NL2SQL MCP framework objects...

DECLARE
    l_existing_objects PLS_INTEGER;
BEGIN
    SELECT COUNT(*)
      INTO l_existing_objects
      FROM user_objects
     WHERE object_name IN (
               'NL2_SUBJECT_AREA_TABLE_MAP',
               'NL2_SUBJECT_AREA_SIGNAL_LIB',
               'NL2SQL_EXPORT_JOBS',
               'NL2SQL_ADB_MCP_PKG',
               'NL2SQL_EXPORT_PKG',
               'LIST_SUBJECT_AREAS',
               'DETERMINE_SUBJECT_AREA',
               'SEARCH_SCHEMA_OBJECTS',
               'GET_TABLE_METADATA',
               'GET_SAMPLE_DATA',
               'EXECUTE_READ_ONLY_SQL'
           )
       AND object_type IN (
               'TABLE',
               'PACKAGE',
               'PACKAGE BODY',
               'FUNCTION'
           );

    IF l_existing_objects > 0 THEN
        raise_application_error(
            -20001,
            'NL2SQL MCP framework objects already exist. Use an empty schema or an upgrade script.'
        );
    END IF;
END;
/

-- =============================================================================
-- 1. Generic subject-area routing metadata
-- =============================================================================
-- These tables are framework objects. They are intentionally installed empty.
-- A subject-area installer should create its business tables/views first and
-- then load only its own map and signal rows. SIGNAL_ID values are supplied by
-- those installers; the deployed framework does not use a sequence or trigger.
-- =============================================================================

PROMPT Creating empty subject-area routing metadata tables...

CREATE TABLE nl2_subject_area_table_map (
    subject_area_name    VARCHAR2(100) NOT NULL,
    table_name           VARCHAR2(128) NOT NULL,
    table_role           VARCHAR2(60) NOT NULL,
    display_sequence     NUMBER(4) NOT NULL,
    is_active_flag       CHAR(1) DEFAULT 'Y' NOT NULL,
    created_at           TIMESTAMP NOT NULL,
    CONSTRAINT nl2_subj_area_table_map_pk
        PRIMARY KEY (subject_area_name, table_name),
    CONSTRAINT nl2_subj_area_map_active_ck
        CHECK (is_active_flag IN ('Y', 'N'))
);

CREATE TABLE nl2_subject_area_signal_lib (
    signal_id             NUMBER NOT NULL,
    subject_area_name     VARCHAR2(100) NOT NULL,
    signal_type           VARCHAR2(30) NOT NULL,
    signal_text           VARCHAR2(400) NOT NULL,
    signal_weight         NUMBER(8,2) NOT NULL,
    source_table_name     VARCHAR2(128),
    display_sequence      NUMBER(6) NOT NULL,
    is_active_flag        CHAR(1) DEFAULT 'Y' NOT NULL,
    created_at            TIMESTAMP NOT NULL,
    CONSTRAINT nl2_subj_signal_lib_pk PRIMARY KEY (signal_id),
    CONSTRAINT nl2_subj_signal_active_ck
        CHECK (is_active_flag IN ('Y', 'N'))
);

CREATE INDEX nl2_subj_area_name_ix
    ON nl2_subject_area_table_map (subject_area_name, display_sequence);

CREATE INDEX nl2_subj_signal_area_ix
    ON nl2_subject_area_signal_lib (
        subject_area_name,
        signal_type,
        display_sequence
    );

COMMENT ON TABLE nl2_subject_area_table_map IS
    'Subject area to schema object mapping table for NL2SQL routing. One row per subject area and table or view pairing.';

COMMENT ON COLUMN nl2_subject_area_table_map.subject_area_name IS
    'Business-facing subject area name.';
COMMENT ON COLUMN nl2_subject_area_table_map.table_name IS
    'Table or view name that belongs to the subject area.';
COMMENT ON COLUMN nl2_subject_area_table_map.table_role IS
    'Short explanation of how the object is used, such as fact, dimension, or metric view.';
COMMENT ON COLUMN nl2_subject_area_table_map.display_sequence IS
    'Suggested ordering of objects within the subject area.';
COMMENT ON COLUMN nl2_subject_area_table_map.is_active_flag IS
    'Y when the mapping is active and available to NL2SQL discovery.';
COMMENT ON COLUMN nl2_subject_area_table_map.created_at IS
    'Timestamp when the mapping row was created.';

COMMENT ON TABLE nl2_subject_area_signal_lib IS
    'Weighted library of subject-area keywords, KPI names, metric synonyms, and natural-language examples used to classify NL2SQL questions.';

COMMENT ON COLUMN nl2_subject_area_signal_lib.signal_id IS
    'Stable identifier supplied by the subject-area configuration installer.';
COMMENT ON COLUMN nl2_subject_area_signal_lib.subject_area_name IS
    'Business-facing subject area name.';
COMMENT ON COLUMN nl2_subject_area_signal_lib.signal_type IS
    'Signal category such as KEYWORD, METRIC, KPI, BUSINESS_TERM, or QUESTION_EXAMPLE.';
COMMENT ON COLUMN nl2_subject_area_signal_lib.signal_text IS
    'Phrase, keyword, KPI name, synonym, or example question used for subject-area matching.';
COMMENT ON COLUMN nl2_subject_area_signal_lib.signal_weight IS
    'Relative signal importance; higher values provide stronger routing evidence.';
COMMENT ON COLUMN nl2_subject_area_signal_lib.source_table_name IS
    'Optional source table or view where the metric or concept originates.';
COMMENT ON COLUMN nl2_subject_area_signal_lib.display_sequence IS
    'Suggested ordering of the signal within its subject area.';
COMMENT ON COLUMN nl2_subject_area_signal_lib.is_active_flag IS
    'Y when the signal is active and used by NL2SQL routing.';
COMMENT ON COLUMN nl2_subject_area_signal_lib.created_at IS
    'Timestamp when the signal row was created.';

-- =============================================================================
-- 2. Generic native ADB MCP package, wrappers, and tool registrations
-- =============================================================================
-- This module creates, in order:
--   NL2SQL_ADB_MCP_PKG specification and body
--   LIST_SUBJECT_AREAS
--   DETERMINE_SUBJECT_AREA
--   SEARCH_SCHEMA_OBJECTS
--   GET_TABLE_METADATA
--   GET_SAMPLE_DATA
--   EXECUTE_READ_ONLY_SQL
-- and registers the six wrappers with DBMS_CLOUD_AI_AGENT.
--
-- The package compiles against only the two generic metadata tables above and
-- Oracle dictionary/runtime APIs. It discovers subject-area tables at runtime;
-- none are installation dependencies.
-- =============================================================================

PROMPT Installing generic NL2SQL native ADB MCP tools...
@@adb_nl2sql_mcp_tools.sql

-- =============================================================================
-- 3. Full-result export framework
-- =============================================================================
-- This module creates, in order:
--   NL2SQL_EXPORT_JOBS
--   NL2SQL_EXPORT_JOBS_CREATED_IX
--   NL2SQL_EXPORT_JOBS_STATUS_IX
--   NL2SQL_EXPORT_PKG specification and body
--
-- Its final compatibility block grants package execution to T2EVERYTHING only
-- when that legacy/current application owner exists. Section 4 handles T2E.
-- =============================================================================

PROMPT Installing NL2SQL export-job framework...
@@adb_nl2sql_export_jobs.sql

COMMENT ON TABLE nl2sql_export_jobs IS
    'Lifecycle and Object Storage destination metadata for asynchronous NL2SQL full-result CSV exports.';

COMMENT ON COLUMN nl2sql_export_jobs.job_id IS
    'Application-generated export job identifier.';
COMMENT ON COLUMN nl2sql_export_jobs.source_type IS
    'Export origin, normally nl2sql.';
COMMENT ON COLUMN nl2sql_export_jobs.conversation_id IS
    'Optional T2E conversation identifier for traceability.';
COMMENT ON COLUMN nl2sql_export_jobs.message_id IS
    'Optional T2E message identifier for traceability.';
COMMENT ON COLUMN nl2sql_export_jobs.user_question IS
    'Original user question associated with the exported SQL result.';
COMMENT ON COLUMN nl2sql_export_jobs.submitted_by IS
    'Optional submitting user or service identity.';
COMMENT ON COLUMN nl2sql_export_jobs.sql_query IS
    'Validated read-only SELECT or WITH query used for the export.';
COMMENT ON COLUMN nl2sql_export_jobs.status IS
    'Export lifecycle status such as QUEUED, RUNNING, SUCCEEDED, FAILED, EXPIRED, or DELETED.';
COMMENT ON COLUMN nl2sql_export_jobs.object_uri IS
    'Complete Object Storage URI supplied to DBMS_CLOUD.EXPORT_DATA.';
COMMENT ON COLUMN nl2sql_export_jobs.object_name IS
    'Object Storage object name or prefix.';
COMMENT ON COLUMN nl2sql_export_jobs.file_name IS
    'Download-facing export file name.';
COMMENT ON COLUMN nl2sql_export_jobs.credential_name IS
    'Schema-local DBMS_CLOUD credential used for export.';
COMMENT ON COLUMN nl2sql_export_jobs.retention_days IS
    'Requested export retention period in days.';
COMMENT ON COLUMN nl2sql_export_jobs.error_message IS
    'Most recent export failure detail.';
COMMENT ON COLUMN nl2sql_export_jobs.created_at IS
    'Timestamp when the export job was submitted.';
COMMENT ON COLUMN nl2sql_export_jobs.started_at IS
    'Timestamp when asynchronous export execution started.';
COMMENT ON COLUMN nl2sql_export_jobs.completed_at IS
    'Timestamp when export execution finished.';
COMMENT ON COLUMN nl2sql_export_jobs.expires_at IS
    'Timestamp after which a successful export is considered expired.';
COMMENT ON COLUMN nl2sql_export_jobs.deleted_at IS
    'Timestamp when the export was marked deleted or expired.';

-- =============================================================================
-- 4. Optional application-schema grant
-- =============================================================================
-- T2E normally reaches the query tools through MCP and the backend may connect
-- directly as NL2SQL for exports. The grant is retained for deployments where
-- T2E invokes the export package across schemas. It is skipped when T2E does
-- not yet exist; rerun the GRANT manually after creating that user.
-- =============================================================================

PROMPT Granting export package execution to T2E when that user exists...

DECLARE
    l_t2e_exists PLS_INTEGER;
BEGIN
    SELECT COUNT(*)
      INTO l_t2e_exists
      FROM all_users
     WHERE username = 'T2E';

    IF l_t2e_exists > 0 THEN
        EXECUTE IMMEDIATE 'GRANT EXECUTE ON nl2sql_export_pkg TO T2E';
    ELSE
        DBMS_OUTPUT.PUT_LINE(
            'T2E user does not exist; skipped GRANT EXECUTE ON NL2SQL_EXPORT_PKG.'
        );
    END IF;
END;
/

COMMIT;

-- =============================================================================
-- 5. Subject-area onboarding order (not executed here)
-- =============================================================================
-- For each independently installed subject area:
--   1. Create its business tables and views in dependency order.
--   2. Add table and column comments used by GET_TABLE_METADATA.
--   3. Load that subject's NL2_SUBJECT_AREA_TABLE_MAP rows.
--   4. Load that subject's NL2_SUBJECT_AREA_SIGNAL_LIB rows with stable IDs.
--   5. Test LIST_SUBJECT_AREAS, DETERMINE_SUBJECT_AREA,
--      SEARCH_SCHEMA_OBJECTS, GET_TABLE_METADATA, and GET_SAMPLE_DATA.
--
-- Do not load subject routing rows before their target tables/views exist. The
-- generic routing tables deliberately have no FK to USER_OBJECTS, so ordering
-- must be enforced by each subject-area installer.
--
-- The current registered multi-subject snapshot is available as:
--   @install_nl2sql_subject_data.sql
-- It includes the mapped Finance, Human Resources, Supply Chain Management,
-- and Ross IPO datasets plus the base-table closure required by mapped views.

-- =============================================================================
-- 6. Installation verification
-- =============================================================================

PROMPT Checking framework object status...

SELECT object_type, object_name, status
  FROM user_objects
 WHERE object_name IN (
           'NL2_SUBJECT_AREA_TABLE_MAP',
           'NL2_SUBJECT_AREA_SIGNAL_LIB',
           'NL2SQL_EXPORT_JOBS',
           'NL2SQL_ADB_MCP_PKG',
           'NL2SQL_EXPORT_PKG',
           'LIST_SUBJECT_AREAS',
           'DETERMINE_SUBJECT_AREA',
           'SEARCH_SCHEMA_OBJECTS',
           'GET_TABLE_METADATA',
           'GET_SAMPLE_DATA',
           'EXECUTE_READ_ONLY_SQL',
           'NL2_SUBJ_AREA_NAME_IX',
           'NL2_SUBJ_SIGNAL_AREA_IX',
           'NL2SQL_EXPORT_JOBS_CREATED_IX',
           'NL2SQL_EXPORT_JOBS_STATUS_IX'
       )
 ORDER BY object_type, object_name;

PROMPT Checking package/function compilation errors...

SELECT name, type, line, position, text
  FROM user_errors
 WHERE name IN (
           'NL2SQL_ADB_MCP_PKG',
           'NL2SQL_EXPORT_PKG',
           'LIST_SUBJECT_AREAS',
           'DETERMINE_SUBJECT_AREA',
           'SEARCH_SCHEMA_OBJECTS',
           'GET_TABLE_METADATA',
           'GET_SAMPLE_DATA',
           'EXECUTE_READ_ONLY_SQL'
       )
 ORDER BY name, sequence;

PROMPT Checking native ADB MCP tool registrations...

SELECT tool_name
  FROM user_ai_agent_tools
 WHERE tool_name IN (
           'LIST_SUBJECT_AREAS',
           'DETERMINE_SUBJECT_AREA',
           'SEARCH_SCHEMA_OBJECTS',
           'GET_TABLE_METADATA',
           'GET_SAMPLE_DATA',
           'EXECUTE_READ_ONLY_SQL'
       )
 ORDER BY tool_name;

PROMPT Confirming that framework metadata and export history start empty...

SELECT 'NL2_SUBJECT_AREA_TABLE_MAP' AS table_name, COUNT(*) AS row_count
  FROM nl2_subject_area_table_map
UNION ALL
SELECT 'NL2_SUBJECT_AREA_SIGNAL_LIB', COUNT(*)
  FROM nl2_subject_area_signal_lib
UNION ALL
SELECT 'NL2SQL_EXPORT_JOBS', COUNT(*)
  FROM nl2sql_export_jobs;

PROMPT NL2SQL MCP framework schema installation completed successfully.
