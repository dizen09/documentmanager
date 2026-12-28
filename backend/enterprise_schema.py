"""Enterprise schema migrations for DocumentManager.

Every statement is additive and idempotent: existing tables and rows are
preserved, new columns are added with ``ALTER TABLE`` only when missing.
"""

from pathlib import Path

from .db import connect

DOCUMENT_EXTRA_COLUMNS = (
    ("document_type", "TEXT DEFAULT 'Общее'"),
    ("branch_id", "INTEGER"),
    ("department_id", "INTEGER"),
    ("archived_at", "TEXT"),
    ("archived_by", "TEXT"),
)

USER_EXTRA_COLUMNS = (
    ("full_name", "TEXT"),
    ("position", "TEXT"),
    ("branch_id", "INTEGER"),
    ("department_id", "INTEGER"),
)


def _columns(connection, table: str) -> set[str]:
    return yaml_safe_columns(connection, table)


def yaml_safe_columns(connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def initialize_enterprise_schema(db_path: Path) -> None:
    """Create enterprise tables/indexes and migrate legacy columns."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS branches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                code TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT '',
                address TEXT NOT NULL DEFAULT '',
                head_user_id INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS departments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                branch_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                head_user_id INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (branch_id, name),
                FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE RESTRICT
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS document_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                actor TEXT,
                details TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS registration_counters (
                kind TEXT NOT NULL,
                year INTEGER NOT NULL,
                last_number INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (kind, year)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS correspondence (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL CHECK (kind IN ('incoming', 'outgoing')),
                reg_number TEXT NOT NULL UNIQUE,
                sender TEXT NOT NULL DEFAULT '',
                recipient TEXT NOT NULL DEFAULT '',
                subject TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                received_date TEXT,
                sent_date TEXT,
                assignee TEXT NOT NULL DEFAULT '',
                due_date TEXT,
                status TEXT NOT NULL DEFAULT 'Зарегистрировано',
                created_by TEXT,
                created_at TEXT NOT NULL,
                updated_by TEXT,
                updated_at TEXT NOT NULL,
                branch_id INTEGER,
                department_id INTEGER
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS correspondence_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                correspondence_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT '',
                actor TEXT,
                comment TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (correspondence_id) REFERENCES correspondence(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS contracts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                number TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                counterparty TEXT NOT NULL,
                signed_date TEXT,
                end_date TEXT,
                amount REAL,
                currency TEXT NOT NULL DEFAULT 'KZT',
                responsible TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Действует',
                description TEXT NOT NULL DEFAULT '',
                created_by TEXT,
                created_at TEXT NOT NULL,
                updated_by TEXT,
                updated_at TEXT NOT NULL,
                branch_id INTEGER,
                department_id INTEGER
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS entity_attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entity_type TEXT NOT NULL CHECK (entity_type IN ('correspondence', 'contract')),
                entity_id INTEGER NOT NULL,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL UNIQUE,
                content_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
                sha256 TEXT NOT NULL,
                uploaded_by TEXT,
                uploaded_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS approvals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                mode TEXT NOT NULL CHECK (mode IN ('sequential', 'parallel')),
                status TEXT NOT NULL DEFAULT 'in_progress'
                    CHECK (status IN ('in_progress', 'approved', 'rejected', 'returned', 'cancelled')),
                current_step INTEGER NOT NULL DEFAULT 1,
                initiator TEXT NOT NULL,
                comment TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                completed_at TEXT,
                branch_id INTEGER,
                department_id INTEGER,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS approval_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                approval_id INTEGER NOT NULL,
                step_order INTEGER NOT NULL,
                approver_id INTEGER NOT NULL,
                approver_username TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'waiting'
                    CHECK (status IN ('waiting', 'active', 'approved', 'rejected', 'returned', 'skipped')),
                comment TEXT NOT NULL DEFAULT '',
                decided_at TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (approval_id) REFERENCES approvals(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                kind TEXT NOT NULL DEFAULT 'info',
                title TEXT NOT NULL,
                message TEXT NOT NULL DEFAULT '',
                link TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                read_at TEXT,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )

        # --- Column migrations for legacy databases ---
        existing_doc = _columns(connection, "documents")
        for column, definition in DOCUMENT_EXTRA_COLUMNS:
            if column not in existing_doc:
                connection.execute(
                    f"ALTER TABLE documents ADD COLUMN {column} {definition}"
                )

        existing_users = _columns(connection, "users")
        if existing_users:
            for column, definition in USER_EXTRA_COLUMNS:
                if column not in existing_users:
                    connection.execute(
                        f"ALTER TABLE users ADD COLUMN {column} {definition}"
                    )

        # --- Indexes for filters, sorting and scoping ---
        statements = (
            "CREATE INDEX IF NOT EXISTS idx_documents_branch ON documents(branch_id)",
            "CREATE INDEX IF NOT EXISTS idx_documents_department ON documents(department_id)",
            "CREATE INDEX IF NOT EXISTS idx_documents_type ON documents(document_type)",
            "CREATE INDEX IF NOT EXISTS idx_documents_created_at ON documents(created_at)",
            "CREATE INDEX IF NOT EXISTS idx_documents_updated_at ON documents(updated_at)",
            "CREATE INDEX IF NOT EXISTS idx_documents_archived ON documents(archived_at)",
            "CREATE INDEX IF NOT EXISTS idx_document_events_doc ON document_events(document_id)",
            "CREATE INDEX IF NOT EXISTS idx_document_events_created ON document_events(created_at)",
            "CREATE INDEX IF NOT EXISTS idx_departments_branch ON departments(branch_id)",
            "CREATE INDEX IF NOT EXISTS idx_correspondence_kind ON correspondence(kind)",
            "CREATE INDEX IF NOT EXISTS idx_correspondence_status ON correspondence(status)",
            "CREATE INDEX IF NOT EXISTS idx_correspondence_branch ON correspondence(branch_id)",
            "CREATE INDEX IF NOT EXISTS idx_correspondence_created ON correspondence(created_at)",
            "CREATE INDEX IF NOT EXISTS idx_corr_events_corr ON correspondence_events(correspondence_id)",
            "CREATE INDEX IF NOT EXISTS idx_contracts_status ON contracts(status)",
            "CREATE INDEX IF NOT EXISTS idx_contracts_end_date ON contracts(end_date)",
            "CREATE INDEX IF NOT EXISTS idx_contracts_branch ON contracts(branch_id)",
            "CREATE INDEX IF NOT EXISTS idx_entity_attachments_entity ON entity_attachments(entity_type, entity_id)",
            "CREATE INDEX IF NOT EXISTS idx_approvals_document ON approvals(document_id)",
            "CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status)",
            "CREATE INDEX IF NOT EXISTS idx_approvals_branch ON approvals(branch_id)",
            "CREATE INDEX IF NOT EXISTS idx_approval_steps_approval ON approval_steps(approval_id)",
            "CREATE INDEX IF NOT EXISTS idx_approval_steps_approver ON approval_steps(approver_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, read_at)",
        )
        for statement in statements:
            connection.execute(statement)
        if existing_users:
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_users_branch ON users(branch_id)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_users_department ON users(department_id)"
            )
