"""Append-only snapshots of scenario saves. Revision zero denotes an unnumbered legacy row."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    # Hold writers until the baseline copy and save-time constraint are both installed.
    op.execute("LOCK TABLE scenarios, scenario_variables IN SHARE ROW EXCLUSIVE MODE")
    op.create_table(
        "scenario_versions",
        sa.Column("version_id", sa.Uuid(), primary_key=True),
        sa.Column("scenario_id", sa.Uuid(), sa.ForeignKey("scenarios.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("scenario_name", sa.String(200), nullable=False),
        sa.Column("branch_status", sa.String(40), nullable=False),
        sa.Column("conditions_snapshot", JSONB(), nullable=False),
        sa.Column("baseline_snapshot", JSONB()),
        sa.Column("baseline_fingerprint", sa.String(64)),
        sa.Column("result_snapshot", JSONB()),
        sa.Column("evidence_snapshot", JSONB()),
        sa.Column("rules_version", sa.Text()),
        sa.Column("snapshot_origin", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("scenario_id", "revision", name="uq_scenario_version_revision"),
    )
    op.execute("""
        INSERT INTO scenario_versions
          (version_id, scenario_id, revision, scenario_name, branch_status, conditions_snapshot,
           baseline_snapshot, baseline_fingerprint, result_snapshot, evidence_snapshot, rules_version, snapshot_origin)
        SELECT gen_random_uuid(), s.id, COALESCE(s.revision, 0), s.name, s.status,
          COALESCE((SELECT jsonb_agg(jsonb_build_object(
            'change_id', v.event_change_id, 'name', v.name, 'original_value', v.original_value,
            'modified_value', v.modified_value, 'unit', v.unit) ORDER BY v.name, v.id)
            FROM scenario_variables v WHERE v.scenario_id = s.id), '[]'::jsonb),
          s.baseline_snapshot, s.baseline_hash, s.result, s.baseline_snapshot #> '{graph,evidence}',
          s.result ->> 'engine_version', 'migration'
        FROM scenarios s
    """)
    op.execute("""
        CREATE FUNCTION reject_scenario_version_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'Scenario history is append-only'; END $$
    """)
    op.execute("""
        CREATE TRIGGER scenario_versions_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON scenario_versions
        FOR EACH STATEMENT EXECUTE FUNCTION reject_scenario_version_change()
    """)
    op.execute("""
        CREATE FUNCTION require_scenario_version() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.revision IS NOT NULL AND NOT EXISTS
            (SELECT FROM scenario_versions WHERE scenario_id = NEW.id AND revision = NEW.revision)
          THEN RAISE EXCEPTION 'Scenario save requires its version snapshot'; END IF;
          RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER scenario_save_version AFTER INSERT OR UPDATE OF revision ON scenarios
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_scenario_version()
    """)


def downgrade():
    op.execute("LOCK TABLE scenario_versions IN ACCESS EXCLUSIVE MODE")
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM scenario_versions)
        THEN RAISE EXCEPTION 'Downgrade would discard scenario history; keep 0019 or restore a separate 0018 backup';
        END IF;
    END $$""")
    op.execute("DROP TRIGGER scenario_save_version ON scenarios")
    op.execute("DROP FUNCTION require_scenario_version()")
    op.drop_table("scenario_versions")
    op.execute("DROP FUNCTION reject_scenario_version_change()")
