"""The functions SQL written by people may call (ADR-032, V2_DESIGN 3.3).

Each list is by name. Gate 1 checks the name sqlglot reports (`sql_name()`, or the
name of a function it does not know), gate 3 the name DuckDB's own parser reports.
The two differ (sqlglot calls `strftime` TIME_TO_STR, DuckDB calls `string_agg` that
or `listagg`), so each gate has its own list. A function DuckDB or sqlglot adds in an
upgrade is refused until it is listed here. Nothing here reads files, the network,
settings or the environment.
"""

from __future__ import annotations

from opsis.semantic.expressions import ALLOWED_FUNCTIONS as V1_FUNCTIONS

# Aggregates and window functions, by sqlglot's names. R3 needs to know them: they
# mix rows (see lineage.py).
SQLGLOT_AGGREGATES = frozenset(
    {
        "SUM", "COUNT", "AVG", "MIN", "MAX", "MEDIAN", "ARRAY_AGG", "GROUP_CONCAT",
        "FIRST", "LAST", "ARG_MAX", "ARG_MIN", "LOGICAL_AND", "LOGICAL_OR", "STDDEV",
        "STDDEV_POP", "STDDEV_SAMP", "VARIANCE", "VARIANCE_POP", "PERCENTILE_CONT",
        "PERCENTILE_DISC", "MODE", "APPROX_DISTINCT", "COUNT_IF", "ANY_VALUE", "CORR",
        "COVAR_POP", "COVAR_SAMP", "STRING_AGG", "LIST", "BOOL_AND", "BOOL_OR",
        "QUANTILE_CONT", "QUANTILE_DISC", "APPROX_COUNT_DISTINCT", "ARBITRARY",
    }
)  # fmt: skip
SQLGLOT_WINDOW = frozenset(
    {
        "ROW_NUMBER", "RANK", "DENSE_RANK", "LAG", "LEAD", "FIRST_VALUE", "LAST_VALUE",
        "NTILE", "PERCENT_RANK", "CUME_DIST", "NTH_VALUE",
    }
)  # fmt: skip

# Scalar functions, by sqlglot's names: v1's list (semantic/expressions.py) and the
# string, date, number and list functions transforms need.
SQLGLOT_SCALAR = frozenset(
    V1_FUNCTIONS
    | {
        # text
        "CONCAT_WS", "PAD", "STR_POSITION", "SPLIT_PART", "SPLIT", "STRING_SPLIT",
        "STR_SPLIT", "REGEXP_REPLACE", "REGEXP_LIKE", "REGEXP_EXTRACT", "REGEXP_MATCHES",
        "REVERSE", "REPEAT", "CHR", "ASCII", "UNICODE", "TRANSLATE", "MD5", "SHA2",
        "FORMAT", "PRINTF", "STRIP_ACCENTS", "LTRIM", "RTRIM", "LPAD", "RPAD", "STRPOS",
        "INSTR", "LCASE", "UCASE", "SUBSTR", "TYPEOF", "REGEXP_FULL_MATCH", "HASH",
        # numbers
        "EXP", "TRUNC", "LOG10", "LOG2", "PI", "MOD", "CEILING", "RAND", "RANDOM",
        "UUID", "GEN_RANDOM_UUID",
        # dates and times
        "WEEK", "DAY_OF_YEAR", "DAYOFWEEK_ISO", "HOUR", "MINUTE", "SECOND", "DATE_ADD", "DATE_SUB",
        "DATE_DIFF", "STR_TO_TIME", "STR_TO_DATE", "DATE_FROM_PARTS", "TIME_TO_UNIX",
        "UNIX_TO_TIME", "LAST_DAY", "MONTHNAME", "DAYNAME", "CURRENT_DATE",
        "CURRENT_TIMESTAMP", "EXTRACT", "DATE_PART", "DATEPART", "AGE", "NOW",
        "TRY_STRPTIME", "STRPTIME", "STRFTIME", "MAKE_DATE", "MAKE_TIMESTAMP",
        "TIME_BUCKET", "DATE_BIN", "EPOCH", "EPOCH_MS", "TO_TIMESTAMP", "TODAY", "DAYOFWEEK",
        "DAYOFYEAR", "TIMESTAMP_FROM_PARTS", "DATE", "TIMESTAMP_ADD", "TIMESTAMP_SUB",
        "TIMESTAMP_DIFF", "TS_OR_DS_TO_DATE", "TS_OR_DS_ADD", "TIME_STR_TO_TIME",
        # lists, structs and JSON
        "ARRAY", "STRUCT", "ARRAY_SIZE", "ARRAY_LENGTH", "ARRAY_CONTAINS", "STRUCT_EXTRACT",
        "EXPLODE", "UNNEST", "TRANSFORM", "FILTER", "FLATTEN", "ARRAY_DISTINCT",
        "ARRAY_SORT", "ARRAY_TO_STRING", "LIST_EXTRACT", "LIST_SUM", "LIST_VALUE",
        "LIST_CONTAINS", "LIST_TRANSFORM", "LIST_FILTER", "LIST_DISTINCT", "LIST_SORT",
        "LEN", "JSON_EXTRACT", "JSON_EXTRACT_SCALAR", "STRUCT_PACK", "ARRAY_EXTRACT",
        "ARRAY_SLICE", "LIST_SLICE", "LIST_AGGREGATE",
    }
)  # fmt: skip
SQLGLOT_FUNCTIONS = SQLGLOT_SCALAR | SQLGLOT_AGGREGATES | SQLGLOT_WINDOW

# The same functions by DuckDB's names (json_serialize_sql), for gate 3. Operators
# (`+`, `||`, `~~` for LIKE, `->>`) are allowed as a class.
DUCKDB_AGGREGATES = frozenset(
    {
        "sum", "count", "count_star", "avg", "mean", "min", "max", "median", "list",
        "array_agg", "string_agg", "listagg", "group_concat", "first", "last", "arg_max",
        "arg_min", "argmax", "argmin", "max_by", "min_by", "bool_and", "bool_or", "stddev",
        "stddev_pop", "stddev_samp", "variance", "var_pop", "var_samp", "quantile_cont",
        "quantile_disc", "quantile", "mode", "approx_count_distinct", "count_if",
        "countif", "any_value", "arbitrary", "corr", "covar_pop", "covar_samp",
    }
)  # fmt: skip
DUCKDB_WINDOW = frozenset(
    {
        "row_number", "rank", "dense_rank", "lag", "lead", "first_value", "last_value",
        "ntile", "percent_rank", "cume_dist", "nth_value",
    }
)  # fmt: skip
DUCKDB_SCALAR = frozenset(
    {
        # text
        "lower", "upper", "lcase", "ucase", "trim", "ltrim", "rtrim", "length", "len",
        "substring", "substr", "left", "right", "replace", "concat", "concat_ws",
        "contains", "starts_with", "ends_with", "prefix", "suffix", "lpad", "rpad",
        "strpos", "instr", "position", "split_part", "str_split", "string_split",
        "regexp_replace", "regexp_matches", "regexp_extract", "regexp_full_match",
        "reverse", "repeat", "chr", "ascii", "unicode", "translate", "md5", "sha256",
        "format", "printf", "strip_accents", "typeof", "hash",
        # numbers
        "abs", "round", "floor", "ceil", "ceiling", "sign", "sqrt", "power", "pow", "exp",
        "ln", "log", "log10", "log2", "trunc", "greatest", "least", "nullif", "pi", "mod",
        "xor", "random", "uuid", "gen_random_uuid",
        # dates and times
        "year", "quarter", "month", "day", "week", "dayofweek", "dayofyear", "isodow",
        "hour", "minute", "second", "date_trunc", "datetrunc", "date_diff", "datediff",
        "date_part", "datepart", "date_add", "date_sub", "strftime", "strptime",
        "try_strptime", "make_date", "make_timestamp", "epoch", "epoch_ms", "to_timestamp",
        "last_day", "monthname", "dayname", "age", "now", "today", "current_date",
        "time_bucket", "to_days", "to_months", "to_years", "to_hours", "to_minutes",
        "to_seconds", "to_weeks", "timezone",
        # lists, structs and JSON
        "list_value", "list_extract", "list_element", "array_extract", "array_length",
        "array_contains", "list_contains", "list_has", "list_sum", "struct_pack",
        "struct_extract", "unnest", "list_transform", "list_filter", "flatten",
        "list_distinct", "list_sort", "array_to_string", "list_aggregate", "array_value",
        "json_extract", "json_extract_string", "array_slice", "list_slice",
    }
)  # fmt: skip
DUCKDB_FUNCTIONS = DUCKDB_SCALAR | DUCKDB_AGGREGATES | DUCKDB_WINDOW
