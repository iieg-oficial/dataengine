import json

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine

from core.utils.logger import Logger

ESQUEMAS_EXCLUIDOS = [
    'information_schema', 'pg_catalog', 'pg_toast',
    'tiger', 'tiger_data', 'topology', 'ogr_system_tables',
    'prueba', 'public', 'raster',
]

TIPOS_FECHA = ('date', 'timestamp', 'timestamptz')

SQL_ESQUEMAS_LOCALES = 'SELECT nspname FROM pg_namespace'

SQL_HAY_DATE_COLUMN = """
SELECT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'mapalab' AND table_name = 'layers' AND column_name = 'date_column'
)
"""

SQL_COLUMNAS_CONFIGURADAS = """
SELECT DISTINCT w.db_schema || '.' || l.geoserver_layer || '.' || l.date_column
FROM mapalab.layers l
JOIN mapalab.workspaces w ON w.alias = l.workspace_alias
WHERE l.deleted_at IS NULL
  AND l.geoserver_layer IS NOT NULL
  AND nullif(btrim(l.date_column), '') IS NOT NULL
"""

SQL_CANDIDATAS = """
WITH candidates AS (
    SELECT n.nspname AS schema_name, c.relname AS table_name,
           a.attname AS column_name, t.typname AS col_type,
           (n.nspname || '.' || c.relname || '.' || a.attname) = ANY(:configuradas) AS by_config,
           coalesce(col_description(c.oid, a.attnum), '') ILIKE '%mapalab\\:fecha%' AS by_comment,
           a.attname = 'fecha_periodo_seleccion'
               AND t.typname IN ('date', 'timestamp', 'timestamptz') AS by_contract,
           a.attname = 'fecha'
               AND t.typname NOT IN ('int2', 'int4', 'int8', 'numeric', 'float4', 'float8') AS by_name
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_type t ON t.oid = a.atttypid
    WHERE a.attnum > 0
      AND NOT a.attisdropped
      AND c.relkind IN ('r', 'm', 'v')
      AND n.nspname != ALL(:excluidos)
)
SELECT DISTINCT ON (schema_name, table_name) schema_name, table_name, column_name, col_type
FROM candidates
WHERE by_config OR by_comment OR by_contract OR by_name
ORDER BY schema_name, table_name, by_config DESC, by_comment DESC, by_contract DESC, column_name
"""

SQL_PERIODICIDAD = """
WITH dates AS (
    SELECT DISTINCT
        EXTRACT(YEAR FROM {fecha})::int AS y,
        EXTRACT(MONTH FROM {fecha})::int AS m,
        EXTRACT(DAY FROM {fecha})::int AS d
    FROM {esquema}.{tabla}
    WHERE {columna} IS NOT NULL
),
by_month AS (
    SELECT y, m, jsonb_agg(d ORDER BY d) AS days
    FROM dates GROUP BY y, m
),
by_year AS (
    SELECT y, jsonb_object_agg(m::text, days ORDER BY m) AS months
    FROM by_month GROUP BY y
)
SELECT jsonb_object_agg(y::text, months ORDER BY y) FROM by_year
"""

SQL_BORRAR_AJENAS = """
DELETE FROM public.layer_periodicity lp
WHERE NOT EXISTS (
    SELECT 1 FROM pg_namespace ns WHERE ns.nspname = split_part(lp.layer_key, ':', 1)
)
"""

SQL_INSERTAR = """
INSERT INTO public.layer_periodicity (layer_key, periodicity, date_column, updated_at)
VALUES (:layer_key, CAST(:periodicity AS jsonb), :date_column, now())
ON CONFLICT (layer_key) DO NOTHING
"""


def bases_extra_de(valor: str | None) -> list[str]:
    return [base.strip() for base in (valor or '').split(',') if base.strip()]


def refrescar_bases_extra(principal: Engine, bases: list[str]) -> int:
    with principal.connect() as conn:
        locales = {fila[0] for fila in conn.execute(text(SQL_ESQUEMAS_LOCALES))}
        configuradas = _columnas_configuradas(conn)

    filas: list[dict[str, str]] = []
    for base in bases:
        filas.extend(_escanear_base(principal, base, locales, configuradas))

    with principal.begin() as conn:
        conn.execute(text(SQL_BORRAR_AJENAS))
        for fila in filas:
            conn.execute(text(SQL_INSERTAR), fila)
    return len(filas)


def _columnas_configuradas(conn: Connection) -> list[str]:
    if not conn.execute(text(SQL_HAY_DATE_COLUMN)).scalar():
        return []
    return [fila[0] for fila in conn.execute(text(SQL_COLUMNAS_CONFIGURADAS))]


def _escanear_base(
    principal: Engine, base: str, locales: set[str], configuradas: list[str]
) -> list[dict[str, str]]:
    engine = create_engine(
        principal.url.set(database=base), isolation_level='AUTOCOMMIT'
    )
    filas: list[dict[str, str]] = []
    try:
        with engine.connect() as conn:
            candidatas = conn.execute(
                text(SQL_CANDIDATAS),
                {'configuradas': configuradas, 'excluidos': ESQUEMAS_EXCLUIDOS},
            ).fetchall()
            for esquema, tabla, columna, tipo in candidatas:
                if esquema in locales:
                    continue
                periodicidad = _periodicidad(conn, esquema, tabla, columna, tipo)
                if periodicidad:
                    filas.append({
                        'layer_key': f'{esquema}:{tabla}',
                        'periodicity': json.dumps(periodicidad),
                        'date_column': columna,
                    })
    finally:
        engine.dispose()
    Logger.info(f'   {base}: {len(filas)} capas con periodicidad')
    return filas


def _periodicidad(
    conn: Connection, esquema: str, tabla: str, columna: str, tipo: str
) -> dict | None:
    quote = conn.dialect.identifier_preparer.quote
    fecha = quote(columna) if tipo in TIPOS_FECHA else f'{quote(columna)}::date'
    sql = SQL_PERIODICIDAD.format(
        fecha=fecha, esquema=quote(esquema), tabla=quote(tabla), columna=quote(columna)
    )
    try:
        return conn.execute(text(sql)).scalar()
    except Exception as exc:
        Logger.warning(f'   {esquema}.{tabla}: {exc}')
        return None
