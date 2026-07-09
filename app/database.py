from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, relationship
from sqlalchemy import Column, Integer, String, Boolean, DateTime, Text, ForeignKey, text, LargeBinary, Identity, UniqueConstraint
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from datetime import datetime
import os

from app.config import settings

# Create async engine
if settings.oracle_db_dsn and settings.oracle_db_user:
    import oracledb
    
    # Enable thin mode (default in python-oracledb 2.0+, but strict here)
    # For ADB mTLS, we need wallet_location in connect_args or init_oracle_client(lib_dir=...) if using thick mode.
    # Thin mode supports wallets too.
    
    print(f"[DATABASE] Using Oracle Autonomous Database: {settings.oracle_db_dsn}")
    
    # Construct SQLAlchemy URL for async oracledb
    # format: oracle+oracledb_async://user:password@dsn
    db_url = f"oracle+oracledb_async://{settings.oracle_db_user}:{settings.oracle_db_password}@{settings.oracle_db_dsn}"
    
    # Connection arguments
    connect_args = {}
    if settings.oracle_wallet_path:
        connect_args["wallet_location"] = settings.oracle_wallet_path
        connect_args["config_dir"] = settings.oracle_wallet_path
    if settings.oracle_wallet_password:
        connect_args["wallet_password"] = settings.oracle_wallet_password
        
    engine = create_async_engine(
        db_url,
        echo=False,
        connect_args=connect_args,
        pool_pre_ping=True,     # Test connections before use (detects stale ones)
        pool_recycle=1800,      # Recycle connections every 30 min (pool_pre_ping handles stale)
        pool_size=10,           # Keep 10 connections in the pool (up from default 5)
        max_overflow=10,        # Allow 10 extra connections during burst
        pool_timeout=10,        # Fail fast (10s) if pool is exhausted
    )
else:
    print(f"[DATABASE] Using SQLite: {settings.database_url}")
    engine = create_async_engine(
        settings.database_url,
        echo=False,
    )

# Create async session factory
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# Base class for declarative models
class Base(DeclarativeBase):
    pass


# MCPServer model
class MCPServer(Base):
    __tablename__ = "mcp_servers"
    
    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    name = Column(String(255), nullable=False)
    transport_type = Column(String(50), nullable=False, default='sse')  # 'sse', 'stdio', or 'streamable_http'
    url = Column(String(1024), nullable=True)  # For SSE and streamable_http
    api_key = Column(String(1024), nullable=True)  # Only needed for SSE
    command = Column(Text, nullable=True)  # Only needed for Stdio
    args = Column(Text, nullable=True)  # JSON string for Stdio arguments array
    env = Column(Text, nullable=True)  # JSON string for environment variables dict
    cwd = Column(String(1024), nullable=True)  # Working directory for Stdio
    is_active = Column(Boolean, default=True, nullable=False)
    exclude_optional_params = Column(Boolean, default=False, nullable=False)
    include_in_llm = Column(Boolean, default=True, nullable=False)
    system_instruction = Column(Text, nullable=True)
    # MCP HTTP auth. auth_type values: none, bearer, oauth_client_credentials, password_grant.
    auth_type = Column(String(50), nullable=True)
    token_url = Column(String(1024), nullable=True)
    token_username = Column(String(255), nullable=True)
    token_password = Column(String(1024), nullable=True)
    token_grant_type = Column(String(100), nullable=True)
    token_request_format = Column(String(20), nullable=True)
    # OAuth 2.0 Client Credentials (optional; used instead of api_key when set)
    oauth2_access_token_url = Column(String(1024), nullable=True)
    oauth2_client_id = Column(String(255), nullable=True)
    oauth2_client_secret = Column(String(1024), nullable=True)
    oauth2_scope = Column(String(1024), nullable=True)


# Conversation model
class Conversation(Base):
    __tablename__ = "conversations"
    
    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    title = Column(String(255), nullable=False, default="New Conversation")
    user_name = Column(String(255), nullable=False, default="User")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    # Standard chat remains governed by the application-wide runtime. Agent chats are
    # permanently pinned to the published Agents Center revision used at creation.
    conversation_kind = Column(String(30), nullable=False, default="standard", index=True)
    agent_id = Column(Integer, ForeignKey("agent_center_agents.id"), nullable=True, index=True)
    agent_revision_id = Column(Integer, ForeignKey("agent_center_revisions.id"), nullable=True, index=True)
    
    # Relationship to messages
    messages = relationship("ChatMessage", back_populates="conversation", cascade="all, delete-orphan")


# ChatMessage model
class ChatMessage(Base):
    __tablename__ = "chat_messages"
    
    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    role = Column(String(50), nullable=False)  # 'user' or 'assistant'
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), nullable=False, index=True)
    execution_metadata = Column(Text, nullable=True)  # JSON: prompt_messages, tool_calls
    
    # Relationship to conversation
    conversation = relationship("Conversation", back_populates="messages")
    attachments = relationship(
        "ChatMessageAttachment",
        back_populates="message",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ChatMessageAttachment(Base):
    __tablename__ = "chat_message_attachments"

    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    message_id = Column(
        Integer,
        ForeignKey("chat_messages.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    mime_type = Column(Text, nullable=False)
    data_bytes = Column(LargeBinary, nullable=False)
    thumbnail_bytes = Column(LargeBinary, nullable=True)
    file_name = Column(Text, nullable=True)  # Optional display name (e.g. for PDFs)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    message = relationship("ChatMessage", back_populates="attachments")


# SQL Sandbox: persisted versions (original + user edits) per message code block
class SqlSandboxVersion(Base):
    __tablename__ = "sql_sandbox_versions"

    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    message_id = Column(
        Integer,
        ForeignKey("chat_messages.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_number = Column(Integer, nullable=False, default=0)  # 0 = original
    sql_query = Column(Text, nullable=False)
    results_json = Column(Text, nullable=True)   # JSON string
    analysis = Column(Text, nullable=True)        # LLM markdown
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


# MCP tool visibility: which tools are sent to the LLM (sanitized full name -> enabled)
class MCPToolVisibility(Base):
    __tablename__ = "mcp_tool_visibility"
    
    tool_name = Column(String(255), primary_key=True)  # sanitized full name e.g. SalesDB_connect
    enabled = Column(Boolean, default=True, nullable=False)


# MCP tool description override: custom description per tool (sanitized full name -> description)
class MCPToolDescriptionOverride(Base):
    __tablename__ = "mcp_tool_description_override"
    
    tool_name = Column(String(255), primary_key=True)  # sanitized full name e.g. SalesDB_connect
    description = Column(Text, nullable=False)


# MCP tool approval (human-in-the-loop): require approval before execution, with dynamic button labels
class MCPToolApprovalConfig(Base):
    __tablename__ = "mcp_tool_approval_config"
    
    tool_name = Column(String(255), primary_key=True)  # sanitized full name e.g. OICEmailMCPServer_ORCL_R_SAMPLE_HELLO_WORLD
    require_approval = Column(Boolean, default=True, nullable=False)
    primary_action_label = Column(String(50), nullable=False, default="Approve")   # e.g. Send, Approve, Yes
    secondary_action_label = Column(String(50), nullable=False, default="Reject")   # e.g. Cancel, Reject, No


# App settings: key-value store for configurable app settings (system_prompt, agent_mode, etc.)
class AppSetting(Base):
    __tablename__ = "app_settings"
    
    key = Column(String(255), primary_key=True)
    value = Column(Text, nullable=True)


# Admin: model configs for dropdown selection (model_id, enabled, text_input, image_input, pdf_input, web_search)
class ModelConfig(Base):
    __tablename__ = "model_configs"
    
    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    model_id = Column(String(255), nullable=False, unique=True)
    enabled = Column(Boolean, default=True, nullable=False)
    text_input = Column(Boolean, default=True, nullable=False)
    image_input = Column(Boolean, default=False, nullable=False)
    pdf_input = Column(Boolean, default=False, nullable=False)
    web_search = Column(Boolean, default=False, nullable=False)


class AgentCenterAgent(Base):
    """User-facing Agents Center catalog identity and mutable draft."""

    __tablename__ = "agent_center_agents"

    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    slug = Column(String(255), nullable=False, unique=True, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    icon_key = Column(String(100), nullable=True)
    category = Column(String(100), nullable=True)
    display_order = Column(Integer, nullable=False, default=0)
    status = Column(String(20), nullable=False, default="draft", index=True)
    # Drafts are deliberately separate from immutable published revisions.
    draft_config_json = Column(Text, nullable=False, default="{}")
    current_revision_id = Column(Integer, nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    revisions = relationship(
        "AgentCenterRevision",
        back_populates="agent",
        cascade="all, delete-orphan",
        foreign_keys="AgentCenterRevision.agent_id",
    )


class AgentCenterRevision(Base):
    """Immutable executable configuration created by publishing an agent draft."""

    __tablename__ = "agent_center_revisions"
    __table_args__ = (UniqueConstraint("agent_id", "revision_number", name="uq_agent_center_revision"),)

    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    agent_id = Column(Integer, ForeignKey("agent_center_agents.id", ondelete="CASCADE"), nullable=False, index=True)
    revision_number = Column(Integer, nullable=False)
    runtime_type = Column(String(20), nullable=False)  # mcp | a2a
    system_prompt = Column(Text, nullable=True)
    scope_instructions = Column(Text, nullable=False)
    allowed_examples_json = Column(Text, nullable=False, default="[]")
    denied_examples_json = Column(Text, nullable=False, default="[]")
    refusal_message = Column(Text, nullable=False)
    model_id = Column(String(255), nullable=True)
    require_capability_evidence = Column(Boolean, nullable=False, default=True)
    a2a_config_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    agent = relationship("AgentCenterAgent", back_populates="revisions", foreign_keys=[agent_id])
    tools = relationship(
        "AgentCenterRevisionTool",
        back_populates="revision",
        cascade="all, delete-orphan",
    )


class AgentCenterRevisionTool(Base):
    __tablename__ = "agent_center_revision_tools"
    __table_args__ = (
        UniqueConstraint("agent_revision_id", "runtime_tool_name", name="uq_agent_center_revision_tool"),
    )

    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    agent_revision_id = Column(Integer, ForeignKey("agent_center_revisions.id", ondelete="CASCADE"), nullable=False, index=True)
    mcp_server_id = Column(Integer, ForeignKey("mcp_servers.id"), nullable=False, index=True)
    original_tool_name = Column(String(255), nullable=False)
    runtime_tool_name = Column(String(255), nullable=False)
    schema_hash = Column(String(64), nullable=True)
    approval_required = Column(Boolean, nullable=False, default=False)
    primary_action_label = Column(String(50), nullable=False, default="Approve")
    secondary_action_label = Column(String(50), nullable=False, default="Reject")

    revision = relationship("AgentCenterRevision", back_populates="tools")
    bindings = relationship(
        "AgentCenterToolBinding",
        back_populates="revision_tool",
        cascade="all, delete-orphan",
    )


class AgentCenterToolBinding(Base):
    __tablename__ = "agent_center_tool_bindings"
    __table_args__ = (
        UniqueConstraint("agent_revision_tool_id", "parameter_path", name="uq_agent_center_tool_binding"),
    )

    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    agent_revision_tool_id = Column(Integer, ForeignKey("agent_center_revision_tools.id", ondelete="CASCADE"), nullable=False, index=True)
    parameter_path = Column(String(512), nullable=False)
    source_type = Column(String(30), nullable=False)  # fixed_json | environment | conversation_attribute
    value_json = Column(Text, nullable=True)
    source_key = Column(String(255), nullable=True)

    revision_tool = relationship("AgentCenterRevisionTool", back_populates="bindings")


class AgentCenterA2AContext(Base):
    __tablename__ = "agent_center_a2a_contexts"
    __table_args__ = (
        UniqueConstraint("conversation_id", "agent_revision_id", name="uq_agent_center_a2a_context"),
    )

    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_revision_id = Column(Integer, ForeignKey("agent_center_revisions.id"), nullable=False, index=True)
    remote_agent_key = Column(String(255), nullable=False)
    remote_context_id = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


# Worker Agent for Supervisor-Worker pattern: named agents with dedicated tools
class WorkerAgent(Base):
    __tablename__ = "worker_agents"

    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    name = Column(String(255), nullable=False, unique=True)
    description = Column(Text, nullable=True)           # Shown to supervisor LLM when deciding which worker to delegate to
    system_prompt = Column(Text, nullable=True)          # Worker-specific system instructions
    model_id = Column(String(255), nullable=True)        # Override model (null = use default)
    # A2A external agent fields
    a2a_discovery_url = Column(String(1024), nullable=True) # e.g. https://.../.well-known/agent.json
    a2a_catalog_url = Column(String(1024), nullable=True)   # e.g. https://.../agents/search
    a2a_search_query = Column(String(255), nullable=True)   # Search term sent to the Fusion agent catalog
    a2a_auth_type = Column(String(50), nullable=True)       # e.g. None, "Api-Key", "Bearer"
    a2a_auth_token = Column(Text, nullable=True)            # The token/key value
    a2a_token_url = Column(String(1024), nullable=True)     # For dynamic Bearer token auth via OAuth/Basic
    a2a_user = Column(String(255), nullable=True)
    a2a_password = Column(String(1024), nullable=True)
    a2a_scope = Column(String(1024), nullable=True)
    # A2A continuation settings (platform-specific session carry-over)
    a2a_continuation_enabled = Column(Boolean, default=True, nullable=False)
    # JSON array of response paths to extract continuation token from (e.g. ["$.result.contextId", "$.contextId"])
    a2a_continuation_extract_paths = Column(Text, nullable=True)
    # Request path to inject continuation token into (e.g. "$.params.message.contextId")
    a2a_continuation_inject_path = Column(String(255), nullable=True)
    # What is sent to worker when supervisor delegates:
    # - supervisor_task: use supervisor-generated task text (default)
    # - latest_user_message: pass latest user utterance verbatim
    delegation_input_mode = Column(String(40), default="supervisor_task", nullable=False)
    # How worker output is delivered to user: supervised (default) or passthrough
    response_mode = Column(String(20), default="supervised", nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    tool_mappings = relationship("WorkerAgentToolMapping", back_populates="worker_agent", cascade="all, delete-orphan")


# Join table: which MCP tools are assigned to which worker agent
class WorkerAgentToolMapping(Base):
    __tablename__ = "worker_agent_tool_mappings"

    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    worker_agent_id = Column(Integer, ForeignKey("worker_agents.id", ondelete="CASCADE"), nullable=False, index=True)
    tool_name = Column(String(255), nullable=False)  # sanitized full name e.g. SalesDB_connect

    worker_agent = relationship("WorkerAgent", back_populates="tool_mappings")


# Persist A2A Conversational Thread (Talk2Everything thread_id <-> External A2A contextId)
class A2AThreadMapping(Base):
    __tablename__ = "a2a_thread_mappings"
    
    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    thread_id = Column(String(255), nullable=False, index=True)      # Talk2Everything langgraph thread ID
    worker_name = Column(String(255), nullable=False)                # Which A2A worker this context applies to
    a2a_context_id = Column(String(255), nullable=False)             # e.g Oracle Fusion contextId
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


# User-scoped dashboard containers (user-specific for now; no sharing)
class Dashboard(Base):
    __tablename__ = "dashboards"

    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    user_name = Column(String(255), nullable=False, default="John Doe", index=True)
    name = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    visualizations = relationship(
        "DashboardVisualization",
        back_populates="dashboard",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DashboardVisualization(Base):
    __tablename__ = "dashboard_visualizations"

    id = Column(Integer, Identity(start=1, increment=1), primary_key=True)
    dashboard_id = Column(
        Integer,
        ForeignKey("dashboards.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = Column(String(255), nullable=False)
    sql_query = Column(Text, nullable=False)
    vega_spec = Column(Text, nullable=False)  # JSON string
    viz_type = Column(String(50), nullable=False, default="bar")
    x_field = Column(String(255), nullable=True)
    y_field = Column(String(255), nullable=True)
    z_field = Column(String(255), nullable=True)
    size = Column(String(20), nullable=False, default="medium")  # small|medium|large
    order_index = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    dashboard = relationship("Dashboard", back_populates="visualizations")


ORACLE_SEQUENCE_ID_TABLES = [
    ("mcp_servers", "T2E_MCP_SERVERS_ID_SEQ", "T2E_MCP_SERVERS_BI"),
    ("conversations", "T2E_CONVERSATIONS_ID_SEQ", "T2E_CONVERSATIONS_BI"),
    ("chat_messages", "T2E_CHAT_MSG_ID_SEQ", "T2E_CHAT_MESSAGES_BI"),
    ("chat_message_attachments", "T2E_MSG_ATTACH_ID_SEQ", "T2E_MSG_ATTACH_BI"),
    ("sql_sandbox_versions", "T2E_SQL_SB_VER_ID_SEQ", "T2E_SQL_SB_VER_BI"),
    ("model_configs", "T2E_MODEL_CONFIGS_ID_SEQ", "T2E_MODEL_CONFIGS_BI"),
]


async def migrate_oracle_id_generation(conn):
    """Backfill ID generation for Oracle tables created before Identity was added."""
    if not (settings.oracle_db_dsn and settings.oracle_db_user):
        return

    for table_name, sequence_name, trigger_name in ORACLE_SEQUENCE_ID_TABLES:
        try:
            id_row = (
                await conn.execute(
                    text(
                        """
                        select identity_column
                        from user_tab_columns
                        where table_name = :table_name
                          and column_name = 'ID'
                        """
                    ),
                    {"table_name": table_name.upper()},
                )
            ).first()
            if id_row is None:
                continue
            if str(id_row[0]).upper() == "YES":
                continue

            max_id = (
                await conn.execute(text(f"select coalesce(max(id), 0) from {table_name}"))
            ).scalar()
            next_id = int(max_id or 0) + 1

            sequence_exists = (
                await conn.execute(
                    text(
                        """
                        select count(*)
                        from user_sequences
                        where sequence_name = :sequence_name
                        """
                    ),
                    {"sequence_name": sequence_name.upper()},
                )
            ).scalar()

            if not int(sequence_exists or 0):
                await conn.exec_driver_sql(
                    f"create sequence {sequence_name} start with {next_id} increment by 1 nocache"
                )
            else:
                last_number = (
                    await conn.execute(
                        text(
                            """
                            select last_number
                            from user_sequences
                            where sequence_name = :sequence_name
                            """
                        ),
                        {"sequence_name": sequence_name.upper()},
                    )
                ).scalar()
                if int(last_number or 1) < next_id:
                    increment_by = next_id - int(last_number or 1)
                    await conn.exec_driver_sql(
                        f"alter sequence {sequence_name} increment by {increment_by}"
                    )
                    await conn.execute(text(f"select {sequence_name}.nextval from dual"))
                    await conn.exec_driver_sql(
                        f"alter sequence {sequence_name} increment by 1"
                    )

            await conn.exec_driver_sql(
                f"""
                create or replace trigger {trigger_name}
                before insert on {table_name}
                for each row
                when (new.id is null)
                begin
                    select {sequence_name}.nextval into :new.id from dual;
                end;
                """
            )
            print(f"[MIGRATION] Ensured Oracle ID generation for {table_name}")
        except Exception as e:
            print(f"[MIGRATION] migrate_oracle_id_generation {table_name}: {e}")
            import traceback
            traceback.print_exc()


# Initialize database - create tables if they don't exist
async def init_db():
    """Create all tables if they don't exist and migrate schema if needed."""
    try:
        async with engine.begin() as conn:
            # Create tables if they don't exist
            await conn.run_sync(Base.metadata.create_all)

            # Legacy Oracle tables may predate identity columns. Ensure inserts
            # can still omit the integer primary key after schema migration.
            await migrate_oracle_id_generation(conn)
            
            # Migrate existing mcp_servers table to add new columns
            await migrate_mcp_servers_table(conn)
            # Migrate chat_messages table to add execution_metadata if needed
            await migrate_chat_messages_table(conn)
            # Create chat_message_attachments table if it doesn't exist
            await migrate_chat_message_attachments_table(conn)
            # Add file_name column to chat_message_attachments if missing
            await migrate_chat_message_attachments_file_name(conn)
            # Create mcp_tool_visibility table if it doesn't exist
            await migrate_mcp_tool_visibility_table(conn)
            # Create mcp_tool_description_override table if it doesn't exist
            await migrate_mcp_tool_description_override_table(conn)
            # Create mcp_tool_approval_config table if it doesn't exist
            await migrate_mcp_tool_approval_config_table(conn)
            # Create app_settings table if it doesn't exist
            await migrate_app_settings_table(conn)
            # Create model_configs table if it doesn't exist
            await migrate_model_config_table(conn)
            # Create Agents Center tables and extend conversations with agent identity.
            await migrate_agent_center_tables(conn)
            # Create worker_agents and worker_agent_tool_mappings tables if they don't exist
            await migrate_worker_agents_tables(conn)
            # Create a2a_thread_mappings table if it doesn't exist
            await migrate_a2a_thread_mapping_table(conn)
            # Create dashboard tables and align layout columns if needed
            await migrate_dashboard_tables(conn)
        # Seed app_settings defaults (outside conn so we can use async session)
        await seed_app_settings_defaults_v2()
        # Seed agent_mode default
        await seed_agent_mode_default()
        print("[INIT_DB] Database initialization and migration completed")
    except Exception as e:
        print(f"[INIT_DB] Error during database initialization: {e}")
        import traceback
        traceback.print_exc()
        raise


async def migrate_mcp_servers_table(conn):
    """Add new columns to mcp_servers table if they don't exist, and fix url column nullability."""
    try:
        # Get table info using run_sync
        def get_table_info(sync_conn):
            inspector = inspect(sync_conn)
            if 'mcp_servers' not in inspector.get_table_names():
                return None
            columns = inspector.get_columns('mcp_servers')
            return {col['name']: col for col in columns}
        
        # Check if table exists and get existing columns
        existing_columns_dict = await conn.run_sync(get_table_info)
        
        if existing_columns_dict is None:
            print("[MIGRATION] mcp_servers table does not exist yet, will be created by create_all")
            return  # Table doesn't exist yet, create_all will handle it
        
        existing_columns = list(existing_columns_dict.keys())
        print(f"[MIGRATION] Existing columns in mcp_servers: {existing_columns}")
        
        is_oracle = conn.dialect.name.lower().startswith("oracle")

        # List of new columns to add. Keep raw migration DDL dialect-aware because
        # Oracle does not support SQLite's "ADD COLUMN ... TEXT" syntax.
        if is_oracle:
            new_columns = [
                ('transport_type', "VARCHAR2(50) DEFAULT 'sse' NOT NULL"),
                ('command', 'CLOB'),
                ('args', 'CLOB'),
                ('env', 'CLOB'),
                ('cwd', 'VARCHAR2(1024)'),
                ('exclude_optional_params', 'NUMBER(1) DEFAULT 0 NOT NULL'),
                ('include_in_llm', 'NUMBER(1) DEFAULT 1 NOT NULL'),
                ('system_instruction', 'CLOB'),
                ('auth_type', 'VARCHAR2(50)'),
                ('token_url', 'VARCHAR2(1024)'),
                ('token_username', 'VARCHAR2(255)'),
                ('token_password', 'VARCHAR2(1024)'),
                ('token_grant_type', 'VARCHAR2(100)'),
                ('token_request_format', 'VARCHAR2(20)'),
                ('oauth2_access_token_url', 'VARCHAR2(1024)'),
                ('oauth2_client_id', 'VARCHAR2(255)'),
                ('oauth2_client_secret', 'VARCHAR2(1024)'),
                ('oauth2_scope', 'VARCHAR2(1024)'),
            ]
        else:
            new_columns = [
                ('transport_type', 'TEXT NOT NULL DEFAULT \'sse\''),
                ('command', 'TEXT'),
                ('args', 'TEXT'),
                ('env', 'TEXT'),
                ('cwd', 'TEXT'),
                ('exclude_optional_params', 'BOOLEAN NOT NULL DEFAULT 0'),
                ('include_in_llm', 'BOOLEAN NOT NULL DEFAULT 1'),
                ('system_instruction', 'TEXT'),
                ('auth_type', 'TEXT'),
                ('token_url', 'TEXT'),
                ('token_username', 'TEXT'),
                ('token_password', 'TEXT'),
                ('token_grant_type', 'TEXT'),
                ('token_request_format', 'TEXT'),
                ('oauth2_access_token_url', 'TEXT'),
                ('oauth2_client_id', 'TEXT'),
                ('oauth2_client_secret', 'TEXT'),
                ('oauth2_scope', 'TEXT'),
            ]
        
        # If transport_type is missing, this is the old schema - recreate the table
        # This will also fix the url NOT NULL constraint issue
        needs_recreate = 'transport_type' not in existing_columns and not is_oracle
        
        if needs_recreate:
            print("[MIGRATION] Recreating mcp_servers table to fix schema...")
            
            # Step 1: Create new table with correct schema
            await conn.execute(text("""
                CREATE TABLE mcp_servers_new (
                    id INTEGER PRIMARY KEY,
                    name VARCHAR NOT NULL,
                    transport_type TEXT NOT NULL DEFAULT 'sse',
                    url VARCHAR,
                    api_key VARCHAR,
                    command TEXT,
                    args TEXT,
                    env TEXT,
                    cwd TEXT,
                    is_active BOOLEAN NOT NULL,
                    exclude_optional_params BOOLEAN NOT NULL DEFAULT 0,
                    include_in_llm BOOLEAN NOT NULL DEFAULT 1,
                    system_instruction TEXT,
                    auth_type TEXT,
                    token_url TEXT,
                    token_username TEXT,
                    token_password TEXT,
                    token_grant_type TEXT,
                    token_request_format TEXT,
                    oauth2_access_token_url TEXT,
                    oauth2_client_id TEXT,
                    oauth2_client_secret TEXT,
                    oauth2_scope TEXT
                )
            """))
            
            # Step 2: Copy data from old table to new table
            # Only copy columns that exist in both tables
            old_cols = [col for col in existing_columns if col != 'id']
            new_cols = [
                'name', 'transport_type', 'url', 'api_key', 'command', 'args', 'env', 'cwd',
                'is_active', 'exclude_optional_params', 'include_in_llm', 'system_instruction',
                'auth_type', 'token_url', 'token_username', 'token_password', 'token_grant_type',
                'token_request_format', 'oauth2_access_token_url', 'oauth2_client_id',
                'oauth2_client_secret', 'oauth2_scope',
            ]
            cols_to_copy = [col for col in old_cols if col in new_cols]
            
            if cols_to_copy:
                cols_str = ', '.join(cols_to_copy)
                await conn.execute(text(f"""
                    INSERT INTO mcp_servers_new (id, {cols_str})
                    SELECT id, {cols_str}
                    FROM mcp_servers
                """))
            else:
                # If no matching columns, just insert with defaults
                await conn.execute(text("""
                    INSERT INTO mcp_servers_new (id, name, transport_type, is_active, include_in_llm)
                    SELECT id, name, 'sse', is_active, 1
                    FROM mcp_servers
                """))
            
            # Step 3: Drop old table
            await conn.execute(text("DROP TABLE mcp_servers"))
            
            # Step 4: Rename new table
            await conn.execute(text("ALTER TABLE mcp_servers_new RENAME TO mcp_servers"))
            
            print("[MIGRATION] Successfully recreated mcp_servers table with correct schema")
        else:
            # Just add missing columns
            added_count = 0
            for col_name, col_def in new_columns:
                if col_name not in existing_columns:
                    try:
                        if is_oracle:
                            await conn.execute(text(f'ALTER TABLE mcp_servers ADD ({col_name} {col_def})'))
                        else:
                            await conn.execute(text(f'ALTER TABLE mcp_servers ADD COLUMN {col_name} {col_def}'))
                        print(f"[MIGRATION] Added column {col_name} to mcp_servers table")
                        added_count += 1
                    except Exception as e:
                        print(f"[MIGRATION] Warning: Could not add column {col_name}: {e}")
                        import traceback
                        traceback.print_exc()
            
            if added_count == 0:
                print("[MIGRATION] All required columns already exist in mcp_servers table")
            else:
                print(f"[MIGRATION] Migration complete: added {added_count} column(s)")
    except Exception as e:
        print(f"[MIGRATION] Error during migration: {e}")
        import traceback
        traceback.print_exc()
        # Don't raise - allow the app to start even if migration fails
        # The error will be caught when trying to use the columns


async def migrate_chat_messages_table(conn):
    """Add execution_metadata column to chat_messages if it doesn't exist."""
    try:
        def get_chat_messages_columns(sync_conn):
            inspector = inspect(sync_conn)
            if "chat_messages" not in inspector.get_table_names():
                return None
            columns = inspector.get_columns("chat_messages")
            return {col["name"]: col for col in columns}

        existing = await conn.run_sync(get_chat_messages_columns)
        if existing is None:
            return
        if "execution_metadata" not in existing:
            await conn.execute(text("ALTER TABLE chat_messages ADD COLUMN execution_metadata TEXT"))
            print("[MIGRATION] Added column execution_metadata to chat_messages table")
        else:
            print("[MIGRATION] chat_messages.execution_metadata already exists")
    except Exception as e:
        print(f"[MIGRATION] migrate_chat_messages_table: {e}")
        import traceback
        traceback.print_exc()


async def migrate_chat_message_attachments_table(conn):
    """Create chat_message_attachments table if it doesn't exist."""
    try:
        def table_exists(sync_conn):
            inspector = inspect(sync_conn)
            return "chat_message_attachments" in inspector.get_table_names()

        if not await conn.run_sync(table_exists):
            await conn.run_sync(
                lambda sync_conn: ChatMessageAttachment.__table__.create(sync_conn, checkfirst=True)
            )
            print("[MIGRATION] Created chat_message_attachments table")
        else:
            print("[MIGRATION] chat_message_attachments table already exists")
    except Exception as e:
        print(f"[MIGRATION] migrate_chat_message_attachments_table: {e}")
        import traceback
        traceback.print_exc()


async def migrate_chat_message_attachments_file_name(conn):
    """Add file_name column to chat_message_attachments if it doesn't exist."""
    try:
        def get_columns(sync_conn):
            inspector = inspect(sync_conn)
            if "chat_message_attachments" not in inspector.get_table_names():
                return []
            return [c["name"] for c in inspector.get_columns("chat_message_attachments")]

        existing = await conn.run_sync(get_columns)
        if "file_name" not in existing and existing:
            await conn.execute(text("ALTER TABLE chat_message_attachments ADD COLUMN file_name TEXT"))
            print("[MIGRATION] Added file_name to chat_message_attachments")
        elif existing:
            print("[MIGRATION] chat_message_attachments.file_name already exists")
    except Exception as e:
        print(f"[MIGRATION] migrate_chat_message_attachments_file_name: {e}")
        import traceback
        traceback.print_exc()


async def migrate_mcp_tool_visibility_table(conn):
    """Create mcp_tool_visibility table if it doesn't exist."""
    try:
        def table_exists(sync_conn):
            inspector = inspect(sync_conn)
            return "mcp_tool_visibility" in inspector.get_table_names()

        if not await conn.run_sync(table_exists):
            await conn.run_sync(lambda sync_conn: MCPToolVisibility.__table__.create(sync_conn, checkfirst=True))
            print("[MIGRATION] Created mcp_tool_visibility table")
        else:
            print("[MIGRATION] mcp_tool_visibility table already exists")
    except Exception as e:
        print(f"[MIGRATION] migrate_mcp_tool_visibility_table: {e}")
        import traceback
        traceback.print_exc()


async def migrate_mcp_tool_description_override_table(conn):
    """Create mcp_tool_description_override table if it doesn't exist."""
    try:
        def table_exists(sync_conn):
            inspector = inspect(sync_conn)
            return "mcp_tool_description_override" in inspector.get_table_names()

        if not await conn.run_sync(table_exists):
            await conn.run_sync(lambda sync_conn: MCPToolDescriptionOverride.__table__.create(sync_conn, checkfirst=True))
            print("[MIGRATION] Created mcp_tool_description_override table")
        else:
            print("[MIGRATION] mcp_tool_description_override table already exists")
    except Exception as e:
        print(f"[MIGRATION] migrate_mcp_tool_description_override_table: {e}")
        import traceback
        traceback.print_exc()


async def migrate_mcp_tool_approval_config_table(conn):
    """Create mcp_tool_approval_config table if it doesn't exist."""
    try:
        def table_exists(sync_conn):
            inspector = inspect(sync_conn)
            return "mcp_tool_approval_config" in inspector.get_table_names()

        if not await conn.run_sync(table_exists):
            await conn.run_sync(lambda sync_conn: MCPToolApprovalConfig.__table__.create(sync_conn, checkfirst=True))
            print("[MIGRATION] Created mcp_tool_approval_config table")
        else:
            print("[MIGRATION] mcp_tool_approval_config table already exists")
    except Exception as e:
        print(f"[MIGRATION] migrate_mcp_tool_approval_config_table: {e}")
        import traceback
        traceback.print_exc()


async def migrate_app_settings_table(conn):
    """Create app_settings table if it doesn't exist."""
    try:
        def table_exists(sync_conn):
            inspector = inspect(sync_conn)
            return "app_settings" in inspector.get_table_names()

        if not await conn.run_sync(table_exists):
            await conn.run_sync(lambda sync_conn: AppSetting.__table__.create(sync_conn, checkfirst=True))
            print("[MIGRATION] Created app_settings table")
        else:
            print("[MIGRATION] app_settings table already exists")
    except Exception as e:
        print(f"[MIGRATION] migrate_app_settings_table: {e}")
        import traceback
        traceback.print_exc()


async def migrate_model_config_table(conn):
    """Create model_configs table if it doesn't exist."""
    try:
        def table_exists(sync_conn):
            inspector = inspect(sync_conn)
            return "model_configs" in inspector.get_table_names()

        if not await conn.run_sync(table_exists):
            await conn.run_sync(lambda sync_conn: ModelConfig.__table__.create(sync_conn, checkfirst=True))
            print("[MIGRATION] Created model_configs table")
        else:
            print("[MIGRATION] model_configs table already exists")
    except Exception as e:
        print(f"[MIGRATION] migrate_model_config_table: {e}")


async def migrate_agent_center_tables(conn):
    """Create Agents Center tables and add the conversation discriminator columns."""
    try:
        def migrate(sync_conn):
            inspector = inspect(sync_conn)
            names = {n.lower() for n in inspector.get_table_names()}

            # create_all normally creates these. Keeping explicit check-first creation
            # makes the migration safe for databases initialized by older releases.
            for table in (
                AgentCenterAgent.__table__,
                AgentCenterRevision.__table__,
                AgentCenterRevisionTool.__table__,
                AgentCenterToolBinding.__table__,
                AgentCenterA2AContext.__table__,
            ):
                if table.name.lower() not in names:
                    table.create(sync_conn, checkfirst=True)
                    names.add(table.name.lower())
                    print(f"[MIGRATION] Created {table.name}")

            columns = {c["name"].lower() for c in inspector.get_columns("conversations")}
            is_oracle = sync_conn.dialect.name.lower().startswith("oracle")
            if "conversation_kind" not in columns:
                ddl = (
                    "ALTER TABLE conversations ADD conversation_kind VARCHAR2(30) DEFAULT 'standard' NOT NULL"
                    if is_oracle
                    else "ALTER TABLE conversations ADD COLUMN conversation_kind VARCHAR(30) DEFAULT 'standard' NOT NULL"
                )
                sync_conn.execute(text(ddl))
                print("[MIGRATION] Added conversations.conversation_kind")
            if "agent_id" not in columns:
                ddl = (
                    "ALTER TABLE conversations ADD agent_id NUMBER"
                    if is_oracle
                    else "ALTER TABLE conversations ADD COLUMN agent_id INTEGER REFERENCES agent_center_agents(id)"
                )
                sync_conn.execute(text(ddl))
                print("[MIGRATION] Added conversations.agent_id")
            if "agent_revision_id" not in columns:
                ddl = (
                    "ALTER TABLE conversations ADD agent_revision_id NUMBER"
                    if is_oracle
                    else "ALTER TABLE conversations ADD COLUMN agent_revision_id INTEGER REFERENCES agent_center_revisions(id)"
                )
                sync_conn.execute(text(ddl))
                print("[MIGRATION] Added conversations.agent_revision_id")

            sync_conn.execute(text(
                "UPDATE conversations SET conversation_kind = 'standard' WHERE conversation_kind IS NULL"
            ))

        await conn.run_sync(migrate)
    except Exception as e:
        print(f"[MIGRATION] migrate_agent_center_tables: {e}")
        import traceback
        traceback.print_exc()
        import traceback
        traceback.print_exc()


async def migrate_worker_agents_tables(conn):
    """Create worker_agents and worker_agent_tool_mappings tables if they don't exist."""
    try:
        def create_if_missing(sync_conn):
            inspector = inspect(sync_conn)
            names = [n.lower() for n in inspector.get_table_names()]
            
            if "worker_agents" not in names:
                WorkerAgent.__table__.create(sync_conn, checkfirst=True)
                print("[MIGRATION] Created worker_agents table")
            else:
                print("[MIGRATION] worker_agents table already exists. Checking for A2A columns...")
                # Add A2A columns if they don't exist
                columns = inspector.get_columns("worker_agents")
                col_names = [c["name"].lower() for c in columns]
                
                if "a2a_discovery_url" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_discovery_url VARCHAR(1024)"))
                    print("[MIGRATION] Added a2a_discovery_url to worker_agents")
                if "a2a_catalog_url" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_catalog_url VARCHAR(1024)"))
                    print("[MIGRATION] Added a2a_catalog_url to worker_agents")
                if "a2a_search_query" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_search_query VARCHAR(255)"))
                    print("[MIGRATION] Added a2a_search_query to worker_agents")
                if "a2a_auth_type" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_auth_type VARCHAR(50)"))
                    print("[MIGRATION] Added a2a_auth_type to worker_agents")
                if "a2a_auth_token" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_auth_token CLOB"))
                    print("[MIGRATION] Added a2a_auth_token to worker_agents")
                if "a2a_token_url" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_token_url VARCHAR(1024)"))
                    print("[MIGRATION] Added a2a_token_url to worker_agents")
                if "a2a_user" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_user VARCHAR(255)"))
                    print("[MIGRATION] Added a2a_user to worker_agents")
                if "a2a_password" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_password VARCHAR(1024)"))
                    print("[MIGRATION] Added a2a_password to worker_agents")
                if "a2a_scope" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_scope VARCHAR(1024)"))
                    print("[MIGRATION] Added a2a_scope to worker_agents")
                if "a2a_continuation_enabled" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_continuation_enabled BOOLEAN DEFAULT 1"))
                    print("[MIGRATION] Added a2a_continuation_enabled to worker_agents")
                if "a2a_continuation_extract_paths" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_continuation_extract_paths CLOB"))
                    print("[MIGRATION] Added a2a_continuation_extract_paths to worker_agents")
                if "a2a_continuation_inject_path" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD a2a_continuation_inject_path VARCHAR(255)"))
                    print("[MIGRATION] Added a2a_continuation_inject_path to worker_agents")
                if "delegation_input_mode" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD delegation_input_mode VARCHAR(40) DEFAULT 'supervisor_task'"))
                    print("[MIGRATION] Added delegation_input_mode to worker_agents")
                if "response_mode" not in col_names:
                    sync_conn.execute(text("ALTER TABLE worker_agents ADD response_mode VARCHAR(20) DEFAULT 'supervised'"))
                    print("[MIGRATION] Added response_mode to worker_agents")
                # Backfill in case legacy rows have nulls
                sync_conn.execute(text("UPDATE worker_agents SET response_mode = 'supervised' WHERE response_mode IS NULL"))
                sync_conn.execute(text("UPDATE worker_agents SET a2a_continuation_enabled = 1 WHERE a2a_continuation_enabled IS NULL"))
                sync_conn.execute(text("UPDATE worker_agents SET delegation_input_mode = 'supervisor_task' WHERE delegation_input_mode IS NULL"))
                sync_conn.execute(text("""
                    UPDATE worker_agents
                    SET
                        a2a_catalog_url = COALESCE(
                            a2a_catalog_url,
                            'https://fa-esec-dev23-saasfademo1.ds-fa.oraclepdemos.com/api/fusion-ai/orchestrator/a2a/v1/agents/search'
                        ),
                        a2a_search_query = COALESCE(a2a_search_query, 'Helpdesk'),
                        a2a_discovery_url = NULL
                    WHERE a2a_discovery_url = 'https://fa-esec-dev23-saasfademo1.ds-fa.oraclepdemos.com/api/fusion-ai/orchestrator/a2a/v1/L1_HELPDESK_TC_V1/.well-known/agent.json'
                """))
            
            if "worker_agent_tool_mappings" not in names:
                WorkerAgentToolMapping.__table__.create(sync_conn, checkfirst=True)
                print("[MIGRATION] Created worker_agent_tool_mappings table")
            else:
                print("[MIGRATION] worker_agent_tool_mappings table already exists")
        
        await conn.run_sync(create_if_missing)
    except Exception as e:
        print(f"[MIGRATION] migrate_worker_agents_tables: {e}")
        import traceback
        traceback.print_exc()


async def migrate_a2a_thread_mapping_table(conn):
    """Create a2a_thread_mappings table if it doesn't exist."""
    try:
        def create_if_missing(sync_conn):
            inspector = inspect(sync_conn)
            names = [n.lower() for n in inspector.get_table_names()]
            if "a2a_thread_mappings" not in names:
                A2AThreadMapping.__table__.create(sync_conn, checkfirst=True)
                print("[MIGRATION] Created a2a_thread_mappings table")
            else:
                print("[MIGRATION] a2a_thread_mappings table already exists")
        await conn.run_sync(create_if_missing)
    except Exception as e:
        print(f"[MIGRATION] migrate_a2a_thread_mapping_table: {e}")
        import traceback
        traceback.print_exc()


async def migrate_dashboard_tables(conn):
    """Create dashboards and dashboard_visualizations tables and add new columns when missing."""
    try:
        def create_if_missing(sync_conn):
            inspector = inspect(sync_conn)
            names = [n.lower() for n in inspector.get_table_names()]

            if "dashboards" not in names:
                Dashboard.__table__.create(sync_conn, checkfirst=True)
                print("[MIGRATION] Created dashboards table")
            else:
                print("[MIGRATION] dashboards table already exists")

            if "dashboard_visualizations" not in names:
                DashboardVisualization.__table__.create(sync_conn, checkfirst=True)
                print("[MIGRATION] Created dashboard_visualizations table")
            else:
                print("[MIGRATION] dashboard_visualizations table already exists; checking columns...")
                columns = inspector.get_columns("dashboard_visualizations")
                col_names = [c["name"].lower() for c in columns]
                if "viz_type" not in col_names:
                    sync_conn.execute(text("ALTER TABLE dashboard_visualizations ADD viz_type VARCHAR(50) DEFAULT 'bar'"))
                    print("[MIGRATION] Added viz_type to dashboard_visualizations")
                if "x_field" not in col_names:
                    sync_conn.execute(text("ALTER TABLE dashboard_visualizations ADD x_field VARCHAR(255)"))
                    print("[MIGRATION] Added x_field to dashboard_visualizations")
                if "y_field" not in col_names:
                    sync_conn.execute(text("ALTER TABLE dashboard_visualizations ADD y_field VARCHAR(255)"))
                    print("[MIGRATION] Added y_field to dashboard_visualizations")
                if "z_field" not in col_names:
                    sync_conn.execute(text("ALTER TABLE dashboard_visualizations ADD z_field VARCHAR(255)"))
                    print("[MIGRATION] Added z_field to dashboard_visualizations")
                if "size" not in col_names:
                    sync_conn.execute(text("ALTER TABLE dashboard_visualizations ADD size VARCHAR(20) DEFAULT 'medium'"))
                    print("[MIGRATION] Added size to dashboard_visualizations")
                if "order_index" not in col_names:
                    sync_conn.execute(text("ALTER TABLE dashboard_visualizations ADD order_index INTEGER DEFAULT 0"))
                    print("[MIGRATION] Added order_index to dashboard_visualizations")
                if "created_at" not in col_names:
                    sync_conn.execute(text("ALTER TABLE dashboard_visualizations ADD created_at TIMESTAMP"))
                    print("[MIGRATION] Added created_at to dashboard_visualizations")
                if "updated_at" not in col_names:
                    sync_conn.execute(text("ALTER TABLE dashboard_visualizations ADD updated_at TIMESTAMP"))
                    print("[MIGRATION] Added updated_at to dashboard_visualizations")
        await conn.run_sync(create_if_missing)
    except Exception as e:
        print(f"[MIGRATION] migrate_dashboard_tables: {e}")
        import traceback
        traceback.print_exc()


async def seed_agent_mode_default():
    """Seed agent_mode=react in app_settings if not present."""
    from sqlalchemy import select as sa_select, text
    async with AsyncSessionLocal() as session:
        try:
            result = await session.execute(
                sa_select(AppSetting).where(AppSetting.key == "agent_mode")
            )
            if result.scalar_one_or_none() is None:
                session.add(AppSetting(key="agent_mode", value="react"))
                await session.commit()
                print("[INIT_DB] Seeded agent_mode=react")
        except Exception as e:
            await session.rollback()
            print(f"[INIT_DB] Warning: could not seed agent_mode: {e}")


async def seed_app_settings_defaults_v2():
    """Seed default app_settings if rows are missing (system_prompt, supervisor_prompt)."""
    from sqlalchemy import select, text
    async with AsyncSessionLocal() as session:
        try:
            # Seed system_prompt if missing
            result = await session.execute(
                text("SELECT 1 FROM app_settings WHERE key = 'system_prompt'")
            )
            if result.scalar() is not None:
                print("[INIT_DB] app_settings: system_prompt already exists.")
            else:
                print("[INIT_DB] app_settings: seeding default system_prompt...")
                await session.execute(
                    text("INSERT INTO app_settings (key, value) VALUES (:key, :value)"),
                    {"key": "system_prompt", "value": ""}
                )
                print("[INIT_DB] Seeded system_prompt")

            # Seed supervisor_prompt if missing
            result2 = await session.execute(
                text("SELECT 1 FROM app_settings WHERE key = 'supervisor_prompt'")
            )
            if result2.scalar() is not None:
                print("[INIT_DB] app_settings: supervisor_prompt already exists.")
            else:
                print("[INIT_DB] app_settings: seeding default supervisor_prompt...")
                await session.execute(
                    text("INSERT INTO app_settings (key, value) VALUES (:key, :value)"),
                    {"key": "supervisor_prompt", "value": ""}
                )
                print("[INIT_DB] Seeded supervisor_prompt")

            # Seed dashboard SQL execution tool preference (blank = auto-resolve by suffix)
            result3 = await session.execute(
                text("SELECT 1 FROM app_settings WHERE key = 'dashboard_sql_tool_name'")
            )
            if result3.scalar() is not None:
                print("[INIT_DB] app_settings: dashboard_sql_tool_name already exists.")
            else:
                await session.execute(
                    text("INSERT INTO app_settings (key, value) VALUES (:key, :value)"),
                    {"key": "dashboard_sql_tool_name", "value": ""}
                )
                print("[INIT_DB] Seeded dashboard_sql_tool_name")

            await session.commit()
            
        except Exception as e:
            await session.rollback()
# Dependency to get database session
async def get_db():
    """Dependency function to get database session."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
