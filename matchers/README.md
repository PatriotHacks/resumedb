# matchers/

Your matching engine goes in this folder. To start:

```
cp app/matching_engine/template_engine.py matchers/my_engine.py   # then rename the class
python -m app.matching_engine.check matchers.my_engine:TemplateMatchEngine
RESUMEDB_MATCH_ENGINE=matchers.my_engine:TemplateMatchEngine flask --app app run
```

The full guide is `docs/matcher-integration.md`.
