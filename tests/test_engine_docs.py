"""docs/matcher-integration.md must stay true: its examples are generated from real objects, the
commands exist, and the settings it names are the ones the code reads."""
import json
import os
import re

from app.matching_engine import validate_response
from app.matching_engine.sample_data import DOC_EXAMPLE_REQUEST, DOC_EXAMPLE_RESPONSE

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOC = open(os.path.join(BASE, "docs", "matcher-integration.md")).read()


def test_the_documented_examples_are_the_real_sample_objects():
    assert json.dumps(DOC_EXAMPLE_REQUEST.to_dict(), indent=2) in DOC
    assert json.dumps(DOC_EXAMPLE_RESPONSE.to_dict(), indent=2) in DOC
    validate_response(DOC_EXAMPLE_REQUEST, DOC_EXAMPLE_RESPONSE)


def test_every_setting_and_file_the_guide_names_exists():
    pipeline = open(os.path.join(BASE, "app/services/matching/pipeline.py")).read()
    for env in ("RESUMEDB_MATCH_ENGINE", "RESUMEDB_MATCH_ENGINE_FALLBACK", "RESUMEDB_MATCH_ENGINE_TIMEOUT"):
        assert env in DOC and env in pipeline
    for rel in re.findall(r"`((?:app|tests|matchers|docs)/[\w/.]+\.\w+)`", DOC):
        assert os.path.exists(os.path.join(BASE, rel)), rel


def test_the_quick_start_template_copy_works(tmp_path):
    """Follow the guide: copy the template, rename the class, check it, select it."""
    import importlib
    import sys
    from app.matching_engine import load_engine
    from app.matching_engine.testing import assert_engine_conforms
    src = open(os.path.join(BASE, "app/matching_engine/template_engine.py")).read().replace("TemplateMatchEngine", "MyEngine")
    path = os.path.join(BASE, "matchers", "_doc_test_engine.py")
    try:
        open(path, "w").write(src)
        importlib.invalidate_caches()
        engine = load_engine("matchers._doc_test_engine:MyEngine")
        assert_engine_conforms(engine)
    finally:
        os.remove(path)
        sys.modules.pop("matchers._doc_test_engine", None)


def test_a_class_is_built_for_every_search_and_an_instance_only_once():
    from app.data.models import Resume
    from app.services.matching import match_job
    from tests.engines import SkillCountEngine

    class Counted(SkillCountEngine):
        built = 0

        def __init__(self):
            type(self).built += 1
    people = [Resume("Avery Fake", "Avery Fake\nSKILLS\nPython\n", id="a", skills=["Python"])]
    for engine, built in ((Counted, 2), (Counted(), 0)):                 # section 7.1
        Counted.built = 0
        for _ in range(2):
            assert match_job("Python", people, engine=engine).engine_error is None
        assert Counted.built == built
