-- NL2SQL full-result CSV export support.
--
-- Run this script as the NL2SQL schema owner. The package owns query execution
-- and Object Storage export via the schema-local OCI$RESOURCE_PRINCIPAL
-- DBMS_CLOUD credential.

DECLARE
  l_count NUMBER;
BEGIN
  SELECT COUNT(*) INTO l_count FROM user_tables WHERE table_name = 'NL2SQL_EXPORT_JOBS';
  IF l_count = 0 THEN
    EXECUTE IMMEDIATE q'[
      CREATE TABLE nl2sql_export_jobs (
        job_id            VARCHAR2(64) PRIMARY KEY,
        source_type       VARCHAR2(30) DEFAULT 'nl2sql' NOT NULL,
        conversation_id   NUMBER,
        message_id        VARCHAR2(128),
        user_question     CLOB,
        submitted_by      VARCHAR2(255),
        sql_query         CLOB NOT NULL,
        status            VARCHAR2(30) DEFAULT 'QUEUED' NOT NULL,
        object_uri        VARCHAR2(4000) NOT NULL,
        object_name       VARCHAR2(1024) NOT NULL,
        file_name         VARCHAR2(512) NOT NULL,
        credential_name   VARCHAR2(255) DEFAULT 'OCI$RESOURCE_PRINCIPAL' NOT NULL,
        retention_days    NUMBER DEFAULT 7 NOT NULL,
        error_message     CLOB,
        created_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
        started_at        TIMESTAMP,
        completed_at      TIMESTAMP,
        expires_at        TIMESTAMP,
        deleted_at        TIMESTAMP
      )
    ]';
  END IF;

  SELECT COUNT(*) INTO l_count
    FROM user_tab_cols
   WHERE table_name = 'NL2SQL_EXPORT_JOBS'
     AND column_name = 'USER_QUESTION';
  IF l_count = 0 THEN
    EXECUTE IMMEDIATE 'ALTER TABLE nl2sql_export_jobs ADD (user_question CLOB)';
  END IF;

  SELECT COUNT(*) INTO l_count FROM user_indexes WHERE index_name = 'NL2SQL_EXPORT_JOBS_CREATED_IX';
  IF l_count = 0 THEN
    EXECUTE IMMEDIATE 'CREATE INDEX nl2sql_export_jobs_created_ix ON nl2sql_export_jobs(created_at DESC)';
  END IF;

  SELECT COUNT(*) INTO l_count FROM user_indexes WHERE index_name = 'NL2SQL_EXPORT_JOBS_STATUS_IX';
  IF l_count = 0 THEN
    EXECUTE IMMEDIATE 'CREATE INDEX nl2sql_export_jobs_status_ix ON nl2sql_export_jobs(status)';
  END IF;
END;
/

CREATE OR REPLACE PACKAGE nl2sql_export_pkg AUTHID DEFINER AS
  FUNCTION submit_export_job(
    p_job_id          IN VARCHAR2,
    p_sql_query       IN CLOB,
    p_user_question   IN CLOB,
    p_source_type     IN VARCHAR2,
    p_conversation_id IN NUMBER,
    p_message_id      IN VARCHAR2,
    p_submitted_by    IN VARCHAR2,
    p_object_uri      IN VARCHAR2,
    p_object_name     IN VARCHAR2,
    p_file_name       IN VARCHAR2,
    p_retention_days  IN NUMBER DEFAULT 7,
    p_credential_name IN VARCHAR2 DEFAULT 'OCI$RESOURCE_PRINCIPAL'
  ) RETURN CLOB;

  PROCEDURE run_export_job(p_job_id IN VARCHAR2);

  FUNCTION get_export_job(p_job_id IN VARCHAR2) RETURN CLOB;

  FUNCTION list_export_jobs(p_limit IN NUMBER DEFAULT 50) RETURN CLOB;

  FUNCTION mark_export_deleted(p_job_id IN VARCHAR2) RETURN CLOB;

  FUNCTION mark_expired_exports RETURN CLOB;
END nl2sql_export_pkg;
/

CREATE OR REPLACE PACKAGE BODY nl2sql_export_pkg AS
  c_default_retention_days CONSTANT NUMBER := 7;

  FUNCTION owner_name RETURN VARCHAR2 IS
  BEGIN
    RETURN SYS_CONTEXT('USERENV', 'CURRENT_USER');
  END owner_name;

  PROCEDURE validate_read_only_sql(p_sql_query IN CLOB) IS
    l_sql CLOB := TRIM(p_sql_query);
  BEGIN
    IF l_sql IS NULL THEN
      RAISE_APPLICATION_ERROR(-20001, 'SQL query is required');
    END IF;
    IF INSTR(l_sql, ';') > 0 THEN
      RAISE_APPLICATION_ERROR(-20002, 'Semicolons are not allowed');
    END IF;
    IF NOT REGEXP_LIKE(l_sql, '^\s*(SELECT|WITH)\s', 'i') THEN
      RAISE_APPLICATION_ERROR(-20003, 'Only SELECT or WITH queries can be exported');
    END IF;
    IF REGEXP_LIKE(l_sql, '\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|GRANT|REVOKE|EXECUTE|MERGE|CREATE|CALL|BEGIN|DECLARE)\b', 'i') THEN
      RAISE_APPLICATION_ERROR(-20004, 'Read-only violation: forbidden keyword');
    END IF;
    IF REGEXP_LIKE(l_sql, '\bFOR\s+UPDATE\b', 'i') THEN
      RAISE_APPLICATION_ERROR(-20005, 'Read-only violation: FOR UPDATE is not allowed');
    END IF;
  END validate_read_only_sql;

  FUNCTION job_to_json(p_job_id IN VARCHAR2) RETURN CLOB IS
    l_obj JSON_OBJECT_T := JSON_OBJECT_T();
    l_found BOOLEAN := FALSE;
  BEGIN
    FOR r IN (
      SELECT job_id,
             source_type,
             conversation_id,
             message_id,
             user_question,
             submitted_by,
             status,
             object_uri,
             object_name,
             file_name,
             retention_days,
             error_message,
             created_at,
             started_at,
             completed_at,
             expires_at,
             deleted_at
        FROM nl2sql_export_jobs
       WHERE job_id = p_job_id
    ) LOOP
      l_found := TRUE;
      l_obj.put('job_id', r.job_id);
      l_obj.put('source_type', r.source_type);
      IF r.conversation_id IS NULL THEN l_obj.put_null('conversation_id'); ELSE l_obj.put('conversation_id', r.conversation_id); END IF;
      IF r.message_id IS NULL THEN l_obj.put_null('message_id'); ELSE l_obj.put('message_id', r.message_id); END IF;
      IF r.user_question IS NULL THEN l_obj.put_null('user_question'); ELSE l_obj.put('user_question', r.user_question); END IF;
      IF r.submitted_by IS NULL THEN l_obj.put_null('submitted_by'); ELSE l_obj.put('submitted_by', r.submitted_by); END IF;
      l_obj.put('status', r.status);
      l_obj.put('object_uri', r.object_uri);
      l_obj.put('object_name', r.object_name);
      l_obj.put('file_name', r.file_name);
      l_obj.put('retention_days', r.retention_days);
      IF r.error_message IS NULL THEN l_obj.put_null('error_message'); ELSE l_obj.put('error_message', r.error_message); END IF;
      l_obj.put('created_at', TO_CHAR(r.created_at, 'YYYY-MM-DD"T"HH24:MI:SS.FF3'));
      IF r.started_at IS NULL THEN l_obj.put_null('started_at'); ELSE l_obj.put('started_at', TO_CHAR(r.started_at, 'YYYY-MM-DD"T"HH24:MI:SS.FF3')); END IF;
      IF r.completed_at IS NULL THEN l_obj.put_null('completed_at'); ELSE l_obj.put('completed_at', TO_CHAR(r.completed_at, 'YYYY-MM-DD"T"HH24:MI:SS.FF3')); END IF;
      IF r.expires_at IS NULL THEN l_obj.put_null('expires_at'); ELSE l_obj.put('expires_at', TO_CHAR(r.expires_at, 'YYYY-MM-DD"T"HH24:MI:SS.FF3')); END IF;
      IF r.deleted_at IS NULL THEN l_obj.put_null('deleted_at'); ELSE l_obj.put('deleted_at', TO_CHAR(r.deleted_at, 'YYYY-MM-DD"T"HH24:MI:SS.FF3')); END IF;
    END LOOP;

    IF NOT l_found THEN
      RAISE_APPLICATION_ERROR(-20006, 'Export job not found');
    END IF;
    RETURN l_obj.to_clob;
  END job_to_json;

  FUNCTION submit_export_job(
    p_job_id          IN VARCHAR2,
    p_sql_query       IN CLOB,
    p_user_question   IN CLOB,
    p_source_type     IN VARCHAR2,
    p_conversation_id IN NUMBER,
    p_message_id      IN VARCHAR2,
    p_submitted_by    IN VARCHAR2,
    p_object_uri      IN VARCHAR2,
    p_object_name     IN VARCHAR2,
    p_file_name       IN VARCHAR2,
    p_retention_days  IN NUMBER DEFAULT 7,
    p_credential_name IN VARCHAR2 DEFAULT 'OCI$RESOURCE_PRINCIPAL'
  ) RETURN CLOB IS
    l_job_name VARCHAR2(128);
    l_retention_days NUMBER := NVL(p_retention_days, c_default_retention_days);
  BEGIN
    IF p_job_id IS NULL OR NOT REGEXP_LIKE(p_job_id, '^[A-Za-z0-9_-]{8,64}$') THEN
      RAISE_APPLICATION_ERROR(-20007, 'Invalid export job id');
    END IF;
    IF p_object_uri IS NULL OR p_object_name IS NULL OR p_file_name IS NULL THEN
      RAISE_APPLICATION_ERROR(-20008, 'Object URI, object name, and file name are required');
    END IF;
    IF l_retention_days < 1 THEN
      l_retention_days := c_default_retention_days;
    END IF;

    validate_read_only_sql(p_sql_query);

    INSERT INTO nl2sql_export_jobs (
      job_id,
      source_type,
      conversation_id,
      message_id,
      user_question,
      submitted_by,
      sql_query,
      status,
      object_uri,
      object_name,
      file_name,
      credential_name,
      retention_days,
      created_at,
      expires_at
    ) VALUES (
      p_job_id,
      NVL(LOWER(TRIM(p_source_type)), 'nl2sql'),
      p_conversation_id,
      p_message_id,
      p_user_question,
      p_submitted_by,
      p_sql_query,
      'QUEUED',
      p_object_uri,
      p_object_name,
      p_file_name,
      NVL(p_credential_name, 'OCI$RESOURCE_PRINCIPAL'),
      l_retention_days,
      SYSTIMESTAMP,
      SYSTIMESTAMP + NUMTODSINTERVAL(l_retention_days, 'DAY')
    );

    l_job_name := 'NL2SQL_EXPORT_' || SUBSTR(REGEXP_REPLACE(p_job_id, '[^A-Za-z0-9_]', '_'), 1, 48);
    DBMS_SCHEDULER.CREATE_JOB(
      job_name   => l_job_name,
      job_type   => 'PLSQL_BLOCK',
      job_action => 'BEGIN nl2sql_export_pkg.run_export_job(''' || REPLACE(p_job_id, '''', '''''') || '''); END;',
      start_date => SYSTIMESTAMP,
      enabled    => TRUE,
      auto_drop  => TRUE,
      comments   => 'Talk2Everything NL2SQL full CSV export'
    );

    COMMIT;
    RETURN job_to_json(p_job_id);
  EXCEPTION
    WHEN OTHERS THEN
      ROLLBACK;
      RAISE;
  END submit_export_job;

  PROCEDURE run_export_job(p_job_id IN VARCHAR2) IS
    l_sql CLOB;
    l_object_uri VARCHAR2(4000);
    l_credential_name VARCHAR2(255);
    l_error_message VARCHAR2(4000);
  BEGIN
    SELECT sql_query, object_uri, credential_name
      INTO l_sql, l_object_uri, l_credential_name
      FROM nl2sql_export_jobs
     WHERE job_id = p_job_id
       FOR UPDATE;

    UPDATE nl2sql_export_jobs
       SET status = 'RUNNING',
           started_at = SYSTIMESTAMP,
           error_message = NULL
     WHERE job_id = p_job_id;
    COMMIT;

    validate_read_only_sql(l_sql);
    EXECUTE IMMEDIATE 'ALTER SESSION SET CURRENT_SCHEMA = ' || DBMS_ASSERT.ENQUOTE_NAME(owner_name(), FALSE);

    DBMS_CLOUD.EXPORT_DATA(
      credential_name => l_credential_name,
      file_uri_list   => l_object_uri,
      query           => l_sql,
      format          => '{"type":"csv","delimiter":",","header":true,"compression":"gzip"}'
    );

    UPDATE nl2sql_export_jobs
       SET status = 'SUCCEEDED',
           completed_at = SYSTIMESTAMP,
           error_message = NULL
     WHERE job_id = p_job_id;
    COMMIT;
  EXCEPTION
    WHEN OTHERS THEN
      l_error_message := SQLERRM;
      UPDATE nl2sql_export_jobs
         SET status = 'FAILED',
             completed_at = SYSTIMESTAMP,
             error_message = l_error_message
       WHERE job_id = p_job_id;
      COMMIT;
  END run_export_job;

  FUNCTION get_export_job(p_job_id IN VARCHAR2) RETURN CLOB IS
  BEGIN
    RETURN job_to_json(p_job_id);
  END get_export_job;

  FUNCTION list_export_jobs(p_limit IN NUMBER DEFAULT 50) RETURN CLOB IS
    l_arr JSON_ARRAY_T := JSON_ARRAY_T();
    l_obj JSON_OBJECT_T;
    l_limit NUMBER := LEAST(GREATEST(NVL(p_limit, 50), 1), 200);
  BEGIN
    FOR r IN (
      SELECT *
        FROM (
          SELECT job_id,
                 source_type,
                 conversation_id,
                 message_id,
                 user_question,
                 submitted_by,
                 status,
                 object_uri,
                 object_name,
                 file_name,
                 retention_days,
                 error_message,
                 created_at,
                 started_at,
                 completed_at,
                 expires_at,
                 deleted_at
            FROM nl2sql_export_jobs
           ORDER BY created_at DESC
        )
       WHERE ROWNUM <= l_limit
    ) LOOP
      l_obj := JSON_OBJECT_T.parse(job_to_json(r.job_id));
      l_arr.append(l_obj);
    END LOOP;
    RETURN l_arr.to_clob;
  END list_export_jobs;

  FUNCTION mark_export_deleted(p_job_id IN VARCHAR2) RETURN CLOB IS
    l_status VARCHAR2(30);
  BEGIN
    SELECT status INTO l_status FROM nl2sql_export_jobs WHERE job_id = p_job_id FOR UPDATE;
    IF l_status = 'RUNNING' THEN
      RAISE_APPLICATION_ERROR(-20009, 'Cannot delete an export while it is running');
    END IF;
    UPDATE nl2sql_export_jobs
       SET status = 'DELETED',
           deleted_at = SYSTIMESTAMP
     WHERE job_id = p_job_id;
    COMMIT;
    RETURN job_to_json(p_job_id);
  EXCEPTION
    WHEN OTHERS THEN
      ROLLBACK;
      RAISE;
  END mark_export_deleted;

  FUNCTION mark_expired_exports RETURN CLOB IS
    l_count NUMBER := 0;
    l_obj JSON_OBJECT_T := JSON_OBJECT_T();
  BEGIN
    UPDATE nl2sql_export_jobs
       SET status = 'EXPIRED',
           deleted_at = SYSTIMESTAMP
     WHERE status = 'SUCCEEDED'
       AND expires_at < SYSTIMESTAMP;
    l_count := SQL%ROWCOUNT;
    COMMIT;
    l_obj.put('expired_count', l_count);
    RETURN l_obj.to_clob;
  END mark_expired_exports;
END nl2sql_export_pkg;
/

DECLARE
  l_count NUMBER;
BEGIN
  SELECT COUNT(*) INTO l_count FROM all_users WHERE username = 'T2EVERYTHING';
  IF l_count > 0 THEN
    EXECUTE IMMEDIATE 'GRANT EXECUTE ON nl2sql_export_pkg TO T2EVERYTHING';
  END IF;
END;
/
