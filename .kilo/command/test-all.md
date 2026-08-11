---
description: Run pytest with detailed output for the backend
agent: code
model: ecomagent/claude-opus-4.6
---
Run the full pytest suite for the backend with verbose output.

Execute from `backend/` directory:
`python -m pytest -v --tb=short`

Also check `backend/pytest.ini` for test configuration.

Report total tests, passed, failed, and any errors or warnings.