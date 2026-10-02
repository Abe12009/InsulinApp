"""Consent ordering: a withdrawal wins on either clock, a grant must win on both.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-03

Migration 0002 resolved `current_consents` with `ORDER BY decided_at DESC, received_at DESC,
granted ASC`. That lets a grant whose DEVICE clock is ahead beat a withdrawal the server received
first - which is exactly the shape of a phone with a wrong clock, or one that uploaded two offline
decisions in the wrong order.

The rule here is asymmetric on purpose:

  * a WITHDRAWAL wins if it is later on EITHER axis (decided_at or received_at)
  * a GRANT counts only if it is later on BOTH

and the grant must be a SINGLE row that beats every withdrawal on both axes. Taking maxima across
different grant rows would let two grants combine to beat a withdrawal that neither beats alone.

PROTOTYPE - synthetic data only.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


# Required for the rule above to be usable at all.
#
# `now()` is TRANSACTION time in PostgreSQL, so every row inserted in one transaction shares an
# identical `received_at`. Under "a grant must be later on BOTH axes", that makes a withdrawal and a
# re-grant uploaded in the SAME sync batch indistinguishable on the server axis, and the re-grant
# could never take effect - a user who withdrew and re-granted while offline would stay withdrawn.
#
# `clock_timestamp()` is the real wall clock, so rows in one batch get strictly increasing arrival
# instants. That preserves the information the rule needs (arrival order) without weakening it.
#
# Caveat: two inserts landing in the same microsecond would tie again. Unlikely, and the tie then
# resolves to withdrawn, which is the safe direction.
RECEIVED_AT_DEFAULT = """
ALTER TABLE consents ALTER COLUMN received_at SET DEFAULT clock_timestamp();
"""

RECEIVED_AT_DEFAULT_V1 = """
ALTER TABLE consents ALTER COLUMN received_at SET DEFAULT now();
"""


CURRENT_CONSENTS_V2 = """
DROP VIEW IF EXISTS current_consents;

CREATE VIEW current_consents AS
WITH live AS (
    -- Corrected rows are excluded, exactly as before.
    SELECT c.*
      FROM consents c
     WHERE NOT EXISTS (SELECT 1 FROM consents s WHERE s.correction_of_id = c.id)
),
withdrawal_bounds AS (
    -- The high-water mark of withdrawal on each axis independently.
    SELECT user_id,
           purpose,
           max(decided_at)  AS latest_withdrawal_decided,
           max(received_at) AS latest_withdrawal_received
      FROM live
     WHERE NOT granted
     GROUP BY user_id, purpose
),
winning_grant AS (
    -- A grant counts only if THIS row is strictly later than every withdrawal on BOTH axes.
    SELECT DISTINCT ON (l.user_id, l.purpose) l.*
      FROM live l
      LEFT JOIN withdrawal_bounds w
             ON w.user_id = l.user_id AND w.purpose = l.purpose
     WHERE l.granted
       AND (w.latest_withdrawal_decided IS NULL
            OR l.decided_at > w.latest_withdrawal_decided)
       AND (w.latest_withdrawal_received IS NULL
            OR l.received_at > w.latest_withdrawal_received)
     ORDER BY l.user_id, l.purpose, l.decided_at DESC, l.received_at DESC
),
latest_withdrawal AS (
    SELECT DISTINCT ON (user_id, purpose) *
      FROM live
     WHERE NOT granted
     ORDER BY user_id, purpose, decided_at DESC, received_at DESC
)
SELECT * FROM winning_grant
UNION ALL
SELECT lw.*
  FROM latest_withdrawal lw
 WHERE NOT EXISTS (
     SELECT 1 FROM winning_grant wg
      WHERE wg.user_id = lw.user_id AND wg.purpose = lw.purpose
 );

COMMENT ON VIEW current_consents IS
    'Latest consent decision per (user_id, purpose), excluding corrected rows. A withdrawal wins '
    'if it is later on EITHER decided_at or received_at; a grant counts only if a single grant row '
    'is later on BOTH. Equal timestamps therefore resolve to withdrawn - fail closed.';

GRANT SELECT ON current_consents TO insuliscan_app;
"""


# Exactly what migration 0002 created, so downgrade is a true inverse of this step.
CURRENT_CONSENTS_V1 = """
DROP VIEW IF EXISTS current_consents;

CREATE VIEW current_consents AS
SELECT DISTINCT ON (c.user_id, c.purpose) c.*
  FROM consents c
 WHERE NOT EXISTS (
     SELECT 1 FROM consents s WHERE s.correction_of_id = c.id
 )
 ORDER BY c.user_id, c.purpose, c.decided_at DESC, c.received_at DESC, c.granted ASC;

COMMENT ON VIEW current_consents IS
    'Latest consent decision per (user_id, purpose), excluding corrected rows. On an exact '
    'timestamp tie, withdrawal wins (fail closed).';

GRANT SELECT ON current_consents TO insuliscan_app;
"""


def _run(sql: str) -> None:
    """Send DDL straight to the driver via a parameter-less cursor (see migration 0001)."""
    if op.get_context().as_sql:
        op.execute(sa.text(sql))
        return
    with op.get_bind().connection.cursor() as cursor:
        cursor.execute(sql)


def upgrade() -> None:
    _run(RECEIVED_AT_DEFAULT)
    _run(CURRENT_CONSENTS_V2)


def downgrade() -> None:
    _run(CURRENT_CONSENTS_V1)
    _run(RECEIVED_AT_DEFAULT_V1)
