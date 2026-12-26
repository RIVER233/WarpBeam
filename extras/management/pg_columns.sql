-- Owner-side psql export. Select the approved schema in the session first.
-- Only visible column counts for base tables, no defaults, comments or rows.
SELECT COALESCE(json_agg(counts ORDER BY name), '[]'::json) AS visible_columns
FROM (
    SELECT c.table_name AS name, count(*) AS columns
    FROM information_schema.columns AS c
    JOIN information_schema.tables AS t USING (table_catalog, table_schema, table_name)
    WHERE c.table_schema = current_schema() AND t.table_type = 'BASE TABLE'
    GROUP BY c.table_name
) AS counts;
