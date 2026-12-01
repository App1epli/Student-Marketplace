-- =============================================================================
-- Student Marketplace — Read-Only Database Audit Script (PostgreSQL 14+)
-- =============================================================================
-- Назначение:
--   Безопасный read-only аудит структуры БД, размеров таблиц и индексов,
--   статистики сканирований, дублирующихся индексов, неиндексированных FK,
--   ограничений (PK/UNIQUE/FK/CHECK), триггеров и применённых миграций.
--
-- Использование (ТОЛЬКО локальная или тестовая БД, не запускать на prod без проверки):
--   psql "$TEST_DATABASE_URL" -f scripts/database_audit.sql
-- =============================================================================

-- 1. Общая информация о БД и текущем состоянии расширений
SELECT
    current_database() AS database_name,
    current_schema() AS active_schema,
    version() AS postgres_version,
    pg_size_pretty(pg_database_size(current_database())) AS database_size;

SELECT
    extname AS extension_name,
    extversion AS extension_version
FROM pg_extension
ORDER BY extname;

-- 2. Применённые SQL-миграции (если таблица schema_migrations уже создана)
SELECT
    version,
    applied_at
FROM schema_migrations
ORDER BY version;

-- 3. Размеры таблиц, индексов и TOAST (актуально для BYTEA в product_photos / student_profiles)
SELECT
    c.relname AS table_name,
    pg_size_pretty(pg_total_relation_size(c.oid)) AS total_size,
    pg_size_pretty(pg_relation_size(c.oid)) AS heap_size,
    pg_size_pretty(pg_indexes_size(c.oid)) AS indexes_size,
    pg_size_pretty(COALESCE(pg_total_relation_size(c.reltoastrelid), 0)) AS toast_size,
    c.reltuples::BIGINT AS estimated_rows
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = current_schema()
  AND c.relkind = 'r'
ORDER BY pg_total_relation_size(c.oid) DESC, c.relname;

-- 4. Статистика использования таблиц (Seq Scan vs Index Scan, dead tuples, autovacuum)
SELECT
    relname AS table_name,
    n_live_tup AS live_rows,
    n_dead_tup AS dead_rows,
    seq_scan,
    seq_tup_read,
    idx_scan,
    idx_tup_fetch,
    CASE
        WHEN COALESCE(seq_scan, 0) + COALESCE(idx_scan, 0) = 0 THEN NULL
        ELSE ROUND(100.0 * COALESCE(idx_scan, 0) / (COALESCE(seq_scan, 0) + COALESCE(idx_scan, 0)), 2)
    END AS idx_scan_pct,
    last_vacuum,
    last_autovacuum,
    last_analyze,
    last_autoanalyze
FROM pg_stat_user_tables
WHERE schemaname = current_schema()
ORDER BY COALESCE(seq_tup_read, 0) DESC, relname;

-- 5. Кэш-хит-рейт (Buffer Cache Hit Ratio) по таблицам
SELECT
    relname AS table_name,
    heap_blks_read,
    heap_blks_hit,
    CASE
        WHEN COALESCE(heap_blks_read, 0) + COALESCE(heap_blks_hit, 0) = 0 THEN NULL
        ELSE ROUND(100.0 * heap_blks_hit / (heap_blks_read + heap_blks_hit), 2)
    END AS heap_hit_pct,
    idx_blks_read,
    idx_blks_hit,
    CASE
        WHEN COALESCE(idx_blks_read, 0) + COALESCE(idx_blks_hit, 0) = 0 THEN NULL
        ELSE ROUND(100.0 * idx_blks_hit / (idx_blks_read + idx_blks_hit), 2)
    END AS idx_hit_pct
FROM pg_statio_user_tables
WHERE schemaname = current_schema()
ORDER BY relname;

-- 6. Все существующие индексы, их тип, размер и число обращений
SELECT
    t.relname AS table_name,
    i.relname AS index_name,
    am.amname AS access_method,
    ix.indisprimary AS is_primary,
    ix.indisunique AS is_unique,
    ix.indisvalid AS is_valid,
    pg_size_pretty(pg_relation_size(i.oid)) AS index_size,
    COALESCE(s.idx_scan, 0) AS idx_scan,
    COALESCE(s.idx_tup_read, 0) AS idx_tup_read,
    COALESCE(s.idx_tup_fetch, 0) AS idx_tup_fetch,
    pg_get_indexdef(i.oid) AS index_definition
FROM pg_index ix
JOIN pg_class t ON t.oid = ix.indrelid
JOIN pg_class i ON i.oid = ix.indexrelid
JOIN pg_namespace n ON n.oid = t.relnamespace
JOIN pg_am am ON am.oid = i.relam
LEFT JOIN pg_stat_user_indexes s ON s.indexrelid = i.oid
WHERE n.nspname = current_schema()
ORDER BY t.relname, ix.indisprimary DESC, ix.indisunique DESC, i.relname;

-- 7. Потенциально избыточные / дублирующие (включая префиксные) индексы
WITH idx_cols AS (
    SELECT
        t.oid AS table_oid,
        t.relname AS table_name,
        i.oid AS index_oid,
        i.relname AS index_name,
        ix.indisprimary,
        ix.indisunique,
        string_to_array(ix.indkey::text, ' ')::int2[] AS key_cols,
        pg_get_expr(ix.indpred, ix.indrelid) AS partial_pred,
        pg_get_indexdef(i.oid) AS index_def
    FROM pg_index ix
    JOIN pg_class t ON t.oid = ix.indrelid
    JOIN pg_class i ON i.oid = ix.indexrelid
    JOIN pg_namespace n ON n.oid = t.relnamespace
    WHERE n.nspname = current_schema()
      AND ix.indisvalid
)
SELECT
    a.table_name,
    a.index_name AS candidate_redundant_index,
    a.indisunique AS candidate_is_unique,
    pg_size_pretty(pg_relation_size(a.index_oid)) AS candidate_size,
    b.index_name AS covered_by_index,
    b.indisprimary AS covering_is_primary,
    b.indisunique AS covering_is_unique,
    a.index_def AS candidate_def,
    b.index_def AS covering_def
FROM idx_cols a
JOIN idx_cols b
  ON a.table_oid = b.table_oid
 AND a.index_oid <> b.index_oid
 AND COALESCE(a.partial_pred, '') = COALESCE(b.partial_pred, '')
 AND cardinality(a.key_cols) <= cardinality(b.key_cols)
 AND a.key_cols = b.key_cols[1:cardinality(a.key_cols)]
 AND (
     NOT a.indisunique
     OR (b.indisunique AND cardinality(a.key_cols) = cardinality(b.key_cols) AND a.index_oid > b.index_oid)
 )
ORDER BY a.table_name, a.index_name;

-- 8. Неиндексированные внешние ключи (Foreign Keys без ведущего индекса)
WITH fk_list AS (
    SELECT
        c.oid AS constraint_oid,
        c.conname AS constraint_name,
        c.conrelid AS table_oid,
        t.relname AS table_name,
        c.confrelid::regclass AS referenced_table,
        c.conkey AS fk_cols
    FROM pg_constraint c
    JOIN pg_class t ON t.oid = c.conrelid
    JOIN pg_namespace n ON n.oid = t.relnamespace
    WHERE c.contype = 'f'
      AND n.nspname = current_schema()
)
SELECT
    fk.table_name,
    fk.constraint_name,
    fk.referenced_table,
    ARRAY(
        SELECT a.attname
        FROM unnest(fk.fk_cols) WITH ORDINALITY AS u(attnum, ord)
        JOIN pg_attribute a ON a.attrelid = fk.table_oid AND a.attnum = u.attnum
        ORDER BY u.ord
    ) AS fk_columns
FROM fk_list fk
WHERE NOT EXISTS (
    SELECT 1
    FROM pg_index ix
    WHERE ix.indrelid = fk.table_oid
      AND ix.indisvalid
      AND ix.indpred IS NULL
      AND (string_to_array(ix.indkey::text, ' ')::int2[])[1:cardinality(fk.fk_cols)] = fk.fk_cols::int2[]
)
ORDER BY fk.table_name, fk.constraint_name;

-- 9. Все ограничения таблиц (PRIMARY KEY, UNIQUE, FOREIGN KEY, CHECK)
SELECT
    t.relname AS table_name,
    c.conname AS constraint_name,
    CASE c.contype
        WHEN 'p' THEN 'PRIMARY KEY'
        WHEN 'u' THEN 'UNIQUE'
        WHEN 'f' THEN 'FOREIGN KEY'
        WHEN 'c' THEN 'CHECK'
        ELSE c.contype::text
    END AS constraint_type,
    pg_get_constraintdef(c.oid) AS definition
FROM pg_constraint c
JOIN pg_class t ON t.oid = c.conrelid
JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname = current_schema()
ORDER BY t.relname, c.contype, c.conname;

-- 10. Триггеры (включая финансовые/целостные триггеры лояльности и покупок)
SELECT
    t.relname AS table_name,
    tg.tgname AS trigger_name,
    CASE WHEN tg.tgenabled = 'D' THEN 'DISABLED' ELSE 'ENABLED' END AS state,
    pg_get_triggerdef(tg.oid) AS trigger_definition
FROM pg_trigger tg
JOIN pg_class t ON t.oid = tg.tgrelid
JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname = current_schema()
  AND NOT tg.tgisinternal
ORDER BY t.relname, tg.tgname;
