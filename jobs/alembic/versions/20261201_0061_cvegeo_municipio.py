"""nombres del contrato del ETL: cvegeo_municipio, cve_ent y fecha_periodo_seleccion

Entre el 2026-09-25 y el 2026-11-20 produccion renombro a mano, sin migracion, la clave
de municipio y la fecha de periodo a los nombres del contrato del ETL-SIEEJ. Comparado
el esquema de los dumps `iieg_gis_20260925_155706` y `iieg_gis_20261120_132226`:

- Tablas: `clave_geo`, `clave_municipio`, `cvegeo` y `cve_region` pasan a
  `cvegeo_municipio` / `cvegeo_region`. En `cabeceras_municipales` y
  `espacios_publicos_y_lugares_recreativos` la columna generada de la `0040`/`0041` se
  vuelve plana, se renombra y se pierde la que la originaba. `limite_municipal` gana
  `cuadernillos`.
- Las 82 vistas materializadas tematicas publican `fecha_periodo_seleccion`, `cve_ent` y
  `cvegeo_municipio`. 55 solo renombraron; las que no traian la clave la ganaron con un
  join a `limite_municipal`: por `nombre`, o por `municipio` con respaldo espacial en
  los delitos de Fiscalia. `cve_ent` falta se fija en `'14'`.

Las tablas fuente del ETL conservan `fecha`, `clave_entidad` y `clave_municipio`.
`mapalab.municipios` sigue exponiendo `clave_geo`: Postgres reescribe su definicion al
renombrar la columna de `limite_municipal`.

Idempotente: cada paso comprueba el catalogo, asi que en produccion y en el espejo, que
ya traen los nombres nuevos, no hace nada. Las vistas se descubren como en la `0045`,
porque este repo no las declara. Reconstruir las que no traian la clave es pesado (los
delitos de Fiscalia); en una base vieja va en ventana de mantenimiento.

Revision ID: 0061_cvegeo_municipio
Revises: 0060_periodicidad_para_mariachi
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa


revision = "0061_cvegeo_municipio"
down_revision = "0060_periodicidad_para_mariachi"
branch_labels = None
depends_on = None


_RENOMBRES_TABLA: tuple[tuple[str, str, str, str], ...] = (
    ("mapa_base", "limite_municipal", "clave_geo", "cvegeo_municipio"),
    ("mapa_base", "limite_municipal_inegi", "clave_geo", "cvegeo_municipio"),
    ("mapa_base", "aeropuertos", "clave_municipio", "cvegeo_municipio"),
    ("mapa_base", "regiones", "cve_region", "cvegeo_region"),
    ("economia", "cultivos", "clave_municipio", "cvegeo_municipio"),
    ("recursos_y_calidad_de_vida", "edafologia", "clave_geo", "cvegeo_municipio"),
    ("recursos_y_calidad_de_vida", "geologia", "clave_geo", "cvegeo_municipio"),
    ("recursos_y_calidad_de_vida", "uso_de_suelo_serie_7", "cvegeo", "cvegeo_municipio"),
    ("recursos_y_calidad_de_vida", "vegetacion", "cvegeo", "cvegeo_municipio"),
    ("salud", "regiones_sanitarias", "clave_geo", "cvegeo_municipio"),
    ("seguridad_y_proteccion_ciudadana", "agencias_mp", "clave_geo", "cvegeo_municipio"),
    ("seguridad_y_proteccion_ciudadana", "distrito_judicial", "clave_geo", "cvegeo_municipio"),
)

_GENERADAS: tuple[tuple[str, str, str, str], ...] = (
    ("mapa_base", "cabeceras_municipales", "clave_geo", "clave_municipio"),
    ("recursos_y_calidad_de_vida", "espacios_publicos_y_lugares_recreativos", "clave_municipio", "cvegeo"),
)

_RENOMBRES_VISTA: tuple[tuple[str, str], ...] = (
    ("fecha", "fecha_periodo_seleccion"),
    ("clave_entidad", "cve_ent"),
    ("clave_municipio", "cvegeo_municipio"),
)

_CVE_ENT = "'14'::character(2) AS cve_ent"

_JOIN_POR_MUNICIPIO = (
    " LEFT JOIN mapa_base.limite_municipal m1 ON m1.nombre::text = sub.municipio::text"
    " LEFT JOIN LATERAL (SELECT m.cvegeo_municipio FROM mapa_base.limite_municipal m"
    " WHERE sub.municipio IS NULL AND st_intersects(m.geom, sub.geom) LIMIT 1) m2 ON true"
)

_JOIN_POR_NOMBRE = " LEFT JOIN mapa_base.limite_municipal m ON m.nombre::text = sub.nombre::text"

_MATVIEWS = """
SELECT n.nspname, c.relname
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'm' AND n.nspname <> 'mapalab'
ORDER BY n.nspname, c.relname
"""


def _columnas(bind: sa.engine.Connection, esquema: str, relacion: str) -> list[str]:
    filas = bind.execute(sa.text(
        "SELECT a.attname FROM pg_attribute a "
        "JOIN pg_class c ON c.oid = a.attrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = :e AND c.relname = :r AND a.attnum > 0 AND NOT a.attisdropped "
        "ORDER BY a.attnum"
    ), {"e": esquema, "r": relacion}).fetchall()
    return [f[0] for f in filas]


def _indices(bind: sa.engine.Connection, esquema: str, vista: str) -> list[str]:
    filas = bind.execute(sa.text(
        "SELECT indexdef FROM pg_indexes WHERE schemaname = :e AND tablename = :v"
    ), {"e": esquema, "v": vista}).fetchall()
    return [f[0] for f in filas]


def _grants(bind: sa.engine.Connection, esquema: str, vista: str) -> list[str]:
    filas = bind.execute(sa.text(
        "SELECT pg_get_userbyid(g.grantee) AS rol, g.privilege_type "
        "FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace, "
        "LATERAL aclexplode(c.relacl) AS g "
        "WHERE n.nspname = :e AND c.relname = :v "
        "  AND g.grantee <> 0 AND pg_get_userbyid(g.grantee) <> current_user"
    ), {"e": esquema, "v": vista}).fetchall()
    return [f'GRANT {p} ON "{esquema}"."{vista}" TO "{rol}"' for rol, p in filas]


def _renombra(tipo: str, esquema: str, relacion: str, columnas: list[str], vieja: str, nueva: str) -> None:
    if vieja in columnas and nueva not in columnas:
        op.execute(f'ALTER {tipo} "{esquema}"."{relacion}" RENAME COLUMN "{vieja}" TO "{nueva}"')
        columnas[columnas.index(vieja)] = nueva


def _faltantes(columnas: list[str]) -> tuple[list[str], str]:
    extras: list[str] = []
    joins = ""
    if "cvegeo_municipio" not in columnas:
        if "municipio" in columnas and "geom" in columnas:
            joins = _JOIN_POR_MUNICIPIO
            clave = "COALESCE(m1.cvegeo_municipio, m2.cvegeo_municipio) AS cvegeo_municipio"
        elif "nombre" in columnas:
            joins = _JOIN_POR_NOMBRE
            clave = "m.cvegeo_municipio"
        else:
            return [], ""
        if "cve_ent" not in columnas:
            extras.append(_CVE_ENT)
        extras.append(clave)
    elif "cve_ent" not in columnas:
        extras.append(_CVE_ENT)
    return extras, joins


def _reconstruye(bind: sa.engine.Connection, esquema: str, vista: str, columnas: list[str], extras: list[str], joins: str) -> None:
    definicion = bind.execute(sa.text(
        "SELECT definition FROM pg_matviews WHERE schemaname = :e AND matviewname = :v"
    ), {"e": esquema, "v": vista}).scalar()
    if not definicion:
        return
    indices = _indices(bind, esquema, vista)
    grants = _grants(bind, esquema, vista)
    cuerpo = definicion.strip().rstrip(";")
    orden = " ORDER BY sub.fid" if "fid" in columnas else ""
    temporal = f"{vista}__cvegeo"

    op.execute(
        f'CREATE MATERIALIZED VIEW "{esquema}"."{temporal}" AS '
        f"SELECT sub.*, {', '.join(extras)} FROM ({cuerpo}) AS sub{joins}{orden}"
    )
    op.execute(f'DROP MATERIALIZED VIEW "{esquema}"."{vista}"')
    op.execute(f'ALTER MATERIALIZED VIEW "{esquema}"."{temporal}" RENAME TO "{vista}"')
    for indexdef in indices:
        op.execute(indexdef)
    for grant in grants:
        op.execute(grant)
    op.execute(f'ANALYZE "{esquema}"."{vista}"')


def _tablas(bind: sa.engine.Connection) -> None:
    for esquema, tabla, vieja, nueva in _RENOMBRES_TABLA:
        _renombra("TABLE", esquema, tabla, _columnas(bind, esquema, tabla), vieja, nueva)

    for esquema, tabla, generada, origen in _GENERADAS:
        columnas = _columnas(bind, esquema, tabla)
        if generada not in columnas or "cvegeo_municipio" in columnas:
            continue
        op.execute(f'ALTER TABLE "{esquema}"."{tabla}" ALTER COLUMN "{generada}" DROP EXPRESSION IF EXISTS')
        op.execute(f'ALTER TABLE "{esquema}"."{tabla}" DROP COLUMN IF EXISTS "{origen}"')
        op.execute(f'ALTER TABLE "{esquema}"."{tabla}" RENAME COLUMN "{generada}" TO cvegeo_municipio')

    limite = _columnas(bind, "mapa_base", "limite_municipal")
    if limite and "cuadernillos" not in limite:
        op.execute("ALTER TABLE mapa_base.limite_municipal ADD COLUMN cuadernillos varchar")


def upgrade() -> None:
    bind = op.get_bind()
    _tablas(bind)

    for esquema, vista in bind.execute(sa.text(_MATVIEWS)).fetchall():
        columnas = _columnas(bind, esquema, vista)
        if "fecha" not in columnas and "fecha_periodo_seleccion" not in columnas:
            continue
        for vieja, nueva in _RENOMBRES_VISTA:
            _renombra("MATERIALIZED VIEW", esquema, vista, columnas, vieja, nueva)
        extras, joins = _faltantes(columnas)
        if extras:
            _reconstruye(bind, esquema, vista, columnas, extras, joins)


def downgrade() -> None:
    bind = op.get_bind()

    for esquema, vista in bind.execute(sa.text(_MATVIEWS)).fetchall():
        columnas = _columnas(bind, esquema, vista)
        for vieja, nueva in _RENOMBRES_VISTA:
            _renombra("MATERIALIZED VIEW", esquema, vista, columnas, nueva, vieja)

    for esquema, tabla, generada, _origen in _GENERADAS:
        _renombra("TABLE", esquema, tabla, _columnas(bind, esquema, tabla), "cvegeo_municipio", generada)

    for esquema, tabla, vieja, nueva in _RENOMBRES_TABLA:
        _renombra("TABLE", esquema, tabla, _columnas(bind, esquema, tabla), nueva, vieja)
