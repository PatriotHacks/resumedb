# matchers/

Your matching engine goes in this folder. To start, from the repository root:

```
source .venv/bin/activate
cp app/matching_engine/template_engine.py matchers/my_engine.py   # then rename the class to MyEngine
python -m app.matching_engine.check matchers.my_engine:MyEngine
RESUMEDB_MATCH_ENGINE=matchers.my_engine:MyEngine flask --app app run --port 5050
```

The full guide, with a complete example, is [docs/matcher-integration.md](../docs/matcher-integration.md).
