"""Static checks for SQL schema/seed, repository SQL construction, and init script."""

from __future__ import annotations

import ast
import importlib.util
import re
from pathlib import Path

from sukoon import repository as repository_module

ROOT = Path(__file__).resolve().parents[1]


def _norm(text: str) -> str:
    return " ".join(text.split())


def _schema() -> str:
    return (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")


def _seed() -> str:
    return (ROOT / "sql" / "seed.sql").read_text(encoding="utf-8")


def test_schema_defines_five_application_tables():
    tables = set(re.findall(r"CREATE TABLE\s+([a-z_]+)", _schema(), flags=re.IGNORECASE))
    assert tables == {"customers", "outages", "tickets", "ticket_events", "credits"}


def test_schema_has_exact_partial_unique_index_one_open_ticket_per_category():
    normalized = _norm(_schema()).lower()
    assert (
        "create unique index one_open_ticket_per_category "
        "on tickets (customer_id, category) "
        "where status <> 'resolved';"
    ) in normalized


def test_schema_is_the_canonical_pdf_appendix_ddl_identity_columns():
    normalized = _norm(_schema()).lower()
    assert "id integer generated always as identity primary key" in normalized
    assert "integer generated always as identity (start with 1001) primary key" in normalized
    assert "note text not null" in normalized
    assert "drop table" not in normalized


def test_seed_has_all_eight_synthetic_customer_phones():
    seed = _seed()
    for suffix in range(101, 109):
        assert f"'0300-0000{suffix}'" in seed


def test_seed_has_tickets_1001_through_1004():
    normalized = _norm(_seed()).lower()
    assert "insert into tickets" in normalized
    # Identity-based inserts: four ticket rows with the canonical seed content.
    assert normalized.count("(") >= 4
    for marker in (
        "(1, 'no_internet', 'open', 'no internet since this morning.', 1,",
        "(4, 'slow_speed', 'in_progress', 'speed drops to 2 mbps every evening.',",
        "(7, 'billing', 'open', 'charged twice this month.',",
        "(8, 'no_internet', 'resolved', 'down during the exchange power failure.',",
    ):
        assert marker in normalized
    # Events reference canonical ticket ids 1001..1004 and canonical kinds/notes.
    for event_marker in (
        "(1001, now() - interval '90 minutes', 'opened', 'opened by chat.')",
        "(1001, now() - interval '90 minutes', 'linked_outage', 'linked to outage 1.')",
        "(1002, now() - interval '2 days', 'opened', 'opened by chat.')",
        "(1003, now() - interval '1 day', 'opened', 'opened by chat.')",
        "(1004, now() - interval '3 days', 'opened', 'opened by chat.')",
        "(1004, now() - interval '2 days', 'resolved', 'exchange power restored.')",
    ):
        assert event_marker in normalized


def test_seed_has_active_gulshan_outage_and_resolved_g11_outage():
    normalized = _norm(_seed()).lower()
    assert "insert into outages" in normalized
    assert re.search(
        r"\('gulshan-e-iqbal', now\(\) - interval '2 hours', now\(\) \+ interval '3 hours', 'active',",
        normalized,
    )
    assert re.search(
        r"\('g-11', now\(\) - interval '3 days', now\(\) - interval '2 days', 'resolved',",
        normalized,
    )


def test_repository_execute_calls_never_build_sql_with_interpolation():
    source = (ROOT / "src" / "sukoon" / "repository.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    execute_calls = 0
    offenders: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_execute = isinstance(func, ast.Attribute) and func.attr == "execute"
        if not is_execute:
            continue
        execute_calls += 1
        if not node.args or not isinstance(node.args[0], ast.Name):
            offenders.append(f"line {getattr(node, 'lineno', '?')}: {ast.dump(node.args[0]) if node.args else 'no args'}")
    assert execute_calls >= 10
    assert offenders == []

    forbidden_nodes = (ast.JoinedStr, ast.BinOp, ast.Call)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "execute":
            sql_arg = node.args[0]
            assert isinstance(sql_arg, ast.Name)
            assert not isinstance(sql_arg, forbidden_nodes)


def test_repository_sql_constants_enforce_ownership_predicates():
    get_ticket_sql = _norm(repository_module.SQL_GET_TICKET_FOR_CUSTOMER)
    lock_sql = _norm(repository_module.SQL_LOCK_TICKET_FOR_CREDIT)
    list_sql = _norm(repository_module.SQL_LIST_UNRESOLVED_TICKETS)
    unresolved_sql = _norm(repository_module.SQL_GET_UNRESOLVED_TICKET_FOR_CATEGORY)

    assert "t.id = %s AND t.customer_id = %s" in get_ticket_sql
    assert "t.id = %s AND t.customer_id = %s" in lock_sql
    assert "t.customer_id = %s" in list_sql
    assert "WHERE customer_id = %s AND category = %s AND status <> 'resolved'" in unresolved_sql


def test_repository_insert_ticket_uses_partial_conflict_target_and_returning():
    insert_sql = _norm(repository_module.SQL_INSERT_TICKET)
    assert "ON CONFLICT (customer_id, category) WHERE status <> 'resolved' DO NOTHING" in insert_sql
    assert "RETURNING id, customer_id, category, status, priority, summary, outage_id" in insert_sql


def test_init_db_expected_seed_counts_match_seed():
    init_path = ROOT / "scripts" / "init_db.py"
    spec = importlib.util.spec_from_file_location("sukoon_init_db_under_test", init_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.EXPECTED_SEED_COUNTS == {
        "customers": 8,
        "outages": 2,
        "tickets": 4,
        "ticket_events": 6,
        "credits": 0,
    }
