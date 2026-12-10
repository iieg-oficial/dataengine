"""map_shares.origen: quien creo el mapa (visor, mcp, asistente, evaluacion)

El job de limpieza usa el origen para la ventana sin acceso: los del asistente viven
menos que los del visor y los de la evaluacion casi nada. Las filas existentes quedan
como `visor`, que conserva la ventana de 30 dias de antes.

Revision ID: 0062_map_shares_origen
Revises: 0061_cvegeo_municipio
Create Date: 2026-12-10
"""
from alembic import op


revision = "0062_map_shares_origen"
down_revision = "0061_cvegeo_municipio"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE mapalab.map_shares ADD COLUMN IF NOT EXISTS origen VARCHAR(12) NOT NULL DEFAULT 'visor'")
    op.execute("ALTER TABLE mapalab.map_shares DROP CONSTRAINT IF EXISTS ck_map_shares_origen")
    op.execute(
        "ALTER TABLE mapalab.map_shares "
        "ADD CONSTRAINT ck_map_shares_origen CHECK (origen IN ('visor','mcp','asistente','evaluacion'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE mapalab.map_shares DROP CONSTRAINT IF EXISTS ck_map_shares_origen")
    op.execute("ALTER TABLE mapalab.map_shares DROP COLUMN IF EXISTS origen")
