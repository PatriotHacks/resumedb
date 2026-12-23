"""supabase/schema.sql on a temporary local PostgreSQL. Skipped where the `pgserver` package has no build."""
import pathlib
import subprocess

import pytest

SCHEMA = (pathlib.Path(__file__).parent.parent / "supabase" / "schema.sql").read_text(encoding="utf-8")
RESULT = """
insert into resumes (id, candidate_name, text) values ('a', 'A Synth', 't'), ('b', 'B Synth', 't');
insert into saved_match_ids (id) values ('m');
insert into saved_matches (id, title, engine_id, engine_label, matched_at) values ('m', 'Role', 'builtin', 'B', now());
insert into saved_match_candidates (match_id, rank, display_score, meter_value) values ('m', 1, '90', 90), ('m', 2, '50', 50);
insert into saved_match_evidence (match_id, rank, resume_id, met) values ('m', 1, 'a', '["quote a"]'), ('m', 2, 'b', '["quote b"]');
"""


@pytest.fixture(scope="module")
def run_sql(tmp_path_factory):
    server = pytest.importorskip("pgserver").get_server(tmp_path_factory.mktemp("pg"))

    def run(sql):
        """The rows printed by `sql`. Raises CalledProcessError at the first error."""
        done = subprocess.run([str(server_psql()), "-qtAX", "-v", "ON_ERROR_STOP=1", server.get_uri()],
                              input=sql, capture_output=True, text=True, check=True)
        return done.stdout.split()

    def server_psql():
        from pgserver._commands import POSTGRES_BIN_PATH
        return POSTGRES_BIN_PATH / "psql"
    yield run
    server.cleanup()


@pytest.fixture
def db(run_sql):
    run_sql("drop schema public cascade; create schema public;")
    run_sql(SCHEMA + SCHEMA + RESULT)                          # applying it twice is harmless
    return run_sql


def test_evidence_is_the_only_link_to_a_resume_and_goes_with_it(db):
    db("delete from resumes where id = 'a'")
    assert db("select rank, resume_id, met->>0 from saved_match_evidence") == ["2|b|quote", "b"]
    assert db("select rank, display_score from saved_match_candidates order by rank") == ["1|90", "2|50"]
    # Nothing else in a saved result can point at a resume, so no row can disagree with the evidence about its owner.
    assert db("""select conrelid::regclass from pg_constraint where contype = 'f' and confrelid = 'resumes'::regclass
                 and conrelid::regclass::text like 'saved%'""") == ["saved_match_evidence"]
    assert db("select count(*) from information_schema.columns where column_name = 'resume_id' and table_name like 'saved%'") == ["1"]


@pytest.mark.parametrize("sql", [
    "insert into saved_match_evidence (match_id, rank, resume_id) values ('m', 1, 'b')",         # rank 1 already has an owner
    "update saved_match_evidence set resume_id = 'b' where rank = 1",                            # one resume, two ranks
    "insert into saved_match_evidence (match_id, rank, resume_id) values ('m', 9, 'a')",         # no such rank
    "delete from saved_match_evidence where rank = 1; insert into saved_match_evidence (match_id, rank) values ('m', 1)",
])
def test_evidence_with_a_wrong_or_missing_owner_is_refused(db, sql):
    with pytest.raises(subprocess.CalledProcessError) as error:
        db(sql)
    assert "violates" in error.value.stderr


FEEDBACK = "insert into saved_match_feedback (match_id, rank, assessment, revision, updated_at) values ('m', {}, '{}', {}, now())"


def test_feedback_goes_with_the_resume_or_the_result(db):
    for rank in (1, 2):
        db(FEEDBACK.format(rank, "overrated", 1))
    db("delete from resumes where id = 'a'")
    assert db("select rank from saved_match_feedback") == ["2"] and db("select count(*) from saved_match_candidates") == ["2"]
    with pytest.raises(subprocess.CalledProcessError):          # a deleted candidate can't get any
        db(FEEDBACK.format(1, "overrated", 1))
    db("delete from saved_matches where id = 'm'")
    assert db("select count(*) from saved_match_feedback") == ["0"]


def test_feedback_rules(db):
    db(FEEDBACK.format(1, "overrated", 1))
    for sql in (FEEDBACK.format(1, "underrated", 1), FEEDBACK.format(2, "great", 1), FEEDBACK.format(2, "uncertain", 0), FEEDBACK.format(9, "uncertain", 1),
                FEEDBACK.format(2, "uncertain", 1).replace("now()", "null"),                 # active feedback has a time
                "update saved_match_feedback set updated_at = null",
                "update saved_match_feedback set assessment = '', revision = 2",             # a removal keeps no time or user
                "update saved_match_feedback set assessment = '', revision = 2, updated_at = null, updated_by = 'user'"):
        with pytest.raises(subprocess.CalledProcessError) as error:
            db(sql)
        assert "violates" in error.value.stderr
    # The compare-and-set described in supabase_store.py: an older revision changes nothing, also after a removal.
    change = "update saved_match_feedback set assessment = '{}', revision = revision + 1, updated_at = {} where match_id = 'm' and rank = 1 and revision = {} returning revision"
    assert db(change.format("", "null", 1)) == ["2"]
    assert db(change.format("overrated", "now()", 1)) == [] and db(FEEDBACK.format(1, "overrated", 1) + " on conflict do nothing returning rank") == []
    assert db("select assessment || '-' || revision from saved_match_feedback") == ["-2"]


def test_the_id_of_a_deleted_result_stays_used(db):
    save = "insert into saved_match_ids (id) values ('m') on conflict do nothing returning id"
    assert db(save) == []
    db("delete from saved_matches where id = 'm'")
    assert db(save) == [] and db("select count(*) from saved_match_candidates") == db("select count(*) from saved_match_evidence") == ["0"]
    with pytest.raises(subprocess.CalledProcessError):          # and no result can skip that step
        db("insert into saved_matches (id, title, engine_id, engine_label, matched_at) values ('n', 'x', 'x', 'x', now())")
