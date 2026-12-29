"""Fixed projection for an isolated, bounded buffer. Never follow Parquet file paths."""
import json
import resource
import sys


def validate(data, partition, limit):
    import pyarrow as pa
    import pyarrow.parquet as pq
    if pa.__version__ != "24.0.0":
        raise SystemExit(3)
    table = pq.ParquetFile(pa.BufferReader(data), arrow_extensions_enabled=False,
                           thrift_string_size_limit=1024**2, thrift_container_size_limit=10000,
                           page_checksum_verification=True)
    schema = table.schema_arrow
    if (schema.names != ["item_key", "partition", "amount"] or list(schema.types) !=
            [pa.string(), pa.string(), pa.int64()] or table.metadata.num_rows > limit
            or table.num_row_groups > 1024 or schema.metadata or any(f.metadata for f in schema)
            or set(table.metadata.metadata or {}) - {b"ARROW:schema"}):
        raise ValueError
    # Three visible columns do not preclude per-chunk metadata or external file references.
    for index in range(table.num_row_groups):
        group = table.metadata.row_group(index)
        for column in range(group.num_columns):
            chunk = group.column(column)
            if chunk.file_path or chunk.metadata:
                raise ValueError
    seen = set()
    unknown = total = 0
    for batch in table.iter_batches(batch_size=256, use_threads=False):
        for key, part, value in zip(*(col.to_pylist() for col in batch.columns), strict=True):
            if (not key or len(key) > 128 or not key.isprintable() or " " in key or key in seen
                    or part != partition or len(seen) >= limit):
                raise ValueError
            seen.add(key)
            if value is None:
                unknown += 1
            elif value < 0 or total + value > 2**63 - 1:
                raise ValueError
            else:
                total += value
    if len(seen) != table.metadata.num_rows:
        raise ValueError
    return dict(rows=len(seen), unknown=unknown, known_sum=total)


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    try:
        if sys.argv[1:] == ["--probe"]:
            import pyarrow
            import pyarrow.parquet
            if pyarrow.__version__ != "24.0.0":
                sys.exit(3)
            sys.stdout.write("ready")
            sys.exit(0)
        print(json.dumps(validate(sys.stdin.buffer.read(32 * 1024**2 + 1), sys.argv[1], int(sys.argv[2]))))
    except ImportError:
        sys.exit(3)
    except Exception:
        sys.exit(2)
