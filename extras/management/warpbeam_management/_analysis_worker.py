"""Private in-memory worker. No source paths, caller SQL, catalog or credentials."""
import hashlib
import json
import sqlite3
import sys

QUERY = """
WITH combined AS (
    SELECT k, amount AS a, NULL AS b FROM lhs
    UNION ALL SELECT k, NULL, amount FROM rhs
), pairs AS (
    SELECT k, MAX(a) AS a, MAX(b) AS b FROM combined GROUP BY k
)
SELECT COUNT(a), COUNT(b), COUNT(CASE WHEN a IS NOT NULL AND b IS NOT NULL THEN 1 END),
       COUNT(CASE WHEN a <> b THEN 1 END), COALESCE(SUM(a),0), COALESCE(SUM(b),0)
FROM pairs
"""


def compute(engine, memory, rows):
    if type(memory) is not int or not 1 <= memory <= 128:
        raise ValueError("invalid_budget")
    oom = MemoryError
    if engine == "sqlite":
        db = sqlite3.connect(":memory:")
        version = sqlite3.sqlite_version
        limit = memory * 1024**2
        setting = db.execute(f"PRAGMA hard_heap_limit={limit}").fetchone()
        if not setting or not 0 < setting[0] <= limit:
            raise RuntimeError("unsupported")
        db.execute("PRAGMA temp_store=MEMORY")
    elif engine == "duckdb":
        import duckdb

        oom = duckdb.OutOfMemoryException
        version = duckdb.__version__
        db = duckdb.connect(":memory:", config=dict(threads="1", memory_limit=f"{memory}MiB",
                            max_temp_directory_size="0B", enable_external_access="false",
                            autoinstall_known_extensions="false", autoload_known_extensions="false"))
        db.execute("SET lock_configuration=true")
    else:
        raise ValueError("unknown_engine")
    try:
        db.execute("BEGIN TRANSACTION")
        for table, data in zip(("lhs", "rhs"), rows, strict=True):
            db.execute(f"CREATE TABLE {table}(k VARCHAR, amount BIGINT)")
            if data:
                db.executemany(f"INSERT INTO {table} VALUES (?,?)", data)
        db.execute("COMMIT")
        a, b, both, changes, total_a, total_b = db.execute(QUERY).fetchone()
        return dict(version=version, query=hashlib.sha256(QUERY.encode()).hexdigest(),
                    result=dict(left_rows=a, right_rows=b, matched=both, changed=changes,
                                left_only=a-both, right_only=b-both, left_total=total_a, right_total=total_b))
    except oom:
        raise MemoryError from None
    finally:
        db.close()


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        print(json.dumps(compute(**request)))
    except ImportError:
        sys.exit(3)
    except MemoryError:
        sys.exit(5)
    except (sqlite3.Error, RuntimeError):
        sys.exit(4)
