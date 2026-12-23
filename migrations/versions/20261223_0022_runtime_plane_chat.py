"""Runtime plane and AI chat: conversations, messages, model usage and owner-entered prices.

Revision ID: 20261223_0022
Revises: 20261101_0020
Create Date: 2026-12-23

Additive: four new tables, no existing row or column is changed. ``control_messages`` is not reused for chat because it
holds operator notes of at most 8000 characters without a role, a generation state or a model.

* A chat message keeps its true generation state (QUEUED, STREAMING, COMPLETE, TRUNCATED, CANCELLED, FAILED,
  INTERRUPTED), so a partial answer is never shown as a finished one.
* Every number in ``model_usage`` names its basis. A value is present exactly when its basis is not UNKNOWN.
* A cost needs a price row, and a price row is entered by the owner. Prices are never edited in place: a new row replaces
  the old one, so a recorded cost can always be traced to the price it was computed from.

Recovery: the downgrade drops the four tables. Export them first when chat history or usage must be kept.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "20261223_0022"
down_revision: str | None = "20261101_0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _create_chat() -> None:
    op.execute(
        """
        CREATE TABLE chat_conversations (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          title varchar(200) NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_chat_conversations_project ON chat_conversations (project_id, updated_at DESC)")
    op.execute(
        """
        CREATE TABLE chat_messages (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          conversation_id uuid NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
          seq integer NOT NULL CHECK (seq >= 1),
          role varchar(10) NOT NULL CHECK (role IN ('user', 'assistant')),
          state varchar(12) NOT NULL CHECK (state IN ('QUEUED', 'STREAMING', 'COMPLETE', 'TRUNCATED', 'CANCELLED',
                                                      'FAILED', 'INTERRUPTED')),
          content text NOT NULL DEFAULT '',
          client_key varchar(80) NULL,
          reply_to uuid NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
          request jsonb NOT NULL DEFAULT '{}'::jsonb,
          model jsonb NOT NULL DEFAULT '{}'::jsonb,
          context jsonb NOT NULL DEFAULT '{}'::jsonb,
          citations jsonb NOT NULL DEFAULT '[]'::jsonb,
          error_code varchar(120) NULL,
          cancel_requested boolean NOT NULL DEFAULT false,
          owner_pid integer NULL,
          owner_created double precision NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          finished_at timestamptz NULL,
          CONSTRAINT uq_chat_messages_seq UNIQUE (conversation_id, seq),
          CONSTRAINT uq_chat_messages_client_key UNIQUE (conversation_id, client_key),
          CONSTRAINT ck_chat_messages_user_is_complete CHECK (role <> 'user' OR state = 'COMPLETE'),
          CONSTRAINT ck_chat_messages_answer_has_question CHECK (role <> 'assistant' OR reply_to IS NOT NULL)
        )
        """
    )
    # One conversation has at most one answer in progress, whichever process or tab asks.
    op.execute(
        """
        CREATE UNIQUE INDEX uq_chat_messages_one_active ON chat_messages (conversation_id)
        WHERE state IN ('QUEUED', 'STREAMING')
        """
    )


def _create_usage() -> None:
    op.execute(
        """
        CREATE TABLE model_prices (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          provider_id varchar(40) NOT NULL,
          model_name varchar(200) NOT NULL,
          currency char(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
          input_per_million numeric(14, 6) NOT NULL CHECK (input_per_million >= 0),
          output_per_million numeric(14, 6) NOT NULL CHECK (output_per_million >= 0),
          entered_at timestamptz NOT NULL DEFAULT now(),
          replaced_at timestamptz NULL
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_model_prices_current ON model_prices (provider_id, model_name) "
               "WHERE replaced_at IS NULL")
    op.execute(
        """
        CREATE TABLE model_usage (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          recorded_at timestamptz NOT NULL DEFAULT now(),
          provider_id varchar(40) NOT NULL,
          provider_kind varchar(40) NOT NULL,
          model_name varchar(200) NOT NULL,
          model_ref varchar(200) NULL,
          project_id uuid NULL REFERENCES projects(id) ON DELETE CASCADE,
          purpose varchar(40) NOT NULL,
          outcome varchar(12) NOT NULL CHECK (outcome IN ('SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT')),
          error_code varchar(120) NULL,
          input_tokens bigint NULL CHECK (input_tokens >= 0),
          input_basis varchar(9) NOT NULL CHECK (input_basis IN ('MEASURED', 'ESTIMATED', 'UNKNOWN')),
          output_tokens bigint NULL CHECK (output_tokens >= 0),
          output_basis varchar(9) NOT NULL CHECK (output_basis IN ('MEASURED', 'ESTIMATED', 'UNKNOWN')),
          duration_ms bigint NULL CHECK (duration_ms >= 0),
          duration_basis varchar(9) NOT NULL CHECK (duration_basis IN ('MEASURED', 'ESTIMATED', 'UNKNOWN')),
          price_id uuid NULL REFERENCES model_prices(id),
          cost numeric(20, 10) NULL CHECK (cost >= 0),
          currency char(3) NULL,
          cost_basis varchar(9) NOT NULL CHECK (cost_basis IN ('MEASURED', 'ESTIMATED', 'UNKNOWN')),
          chat_message_id uuid NULL REFERENCES chat_messages(id) ON DELETE SET NULL,
          worker_job_id uuid NULL REFERENCES worker_jobs(id) ON DELETE SET NULL,
          CONSTRAINT ck_model_usage_input CHECK ((input_tokens IS NULL) = (input_basis = 'UNKNOWN')),
          CONSTRAINT ck_model_usage_output CHECK ((output_tokens IS NULL) = (output_basis = 'UNKNOWN')),
          CONSTRAINT ck_model_usage_duration CHECK ((duration_ms IS NULL) = (duration_basis = 'UNKNOWN')),
          CONSTRAINT ck_model_usage_cost CHECK ((cost IS NULL) = (cost_basis = 'UNKNOWN')),
          CONSTRAINT ck_model_usage_cost_has_price CHECK (cost IS NULL OR (price_id IS NOT NULL AND currency IS NOT NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_model_usage_project ON model_usage (project_id, recorded_at DESC)")
    op.execute("CREATE INDEX ix_model_usage_model ON model_usage (provider_id, model_name, recorded_at DESC)")
    op.execute("CREATE UNIQUE INDEX uq_model_usage_worker_job ON model_usage (worker_job_id) "
               "WHERE worker_job_id IS NOT NULL")


def upgrade() -> None:
    _create_chat()
    _create_usage()


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS model_usage")
    op.execute("DROP TABLE IF EXISTS model_prices")
    op.execute("DROP TABLE IF EXISTS chat_messages")
    op.execute("DROP TABLE IF EXISTS chat_conversations")
