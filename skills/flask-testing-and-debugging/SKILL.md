---
name: flask-testing-and-debugging
description: Test and debug Flask apps with pytest and fixtures.
---

# Flask Testing and Debugging

This skill covers Flask testing and debugging practices.

## Core Testing Concepts

- **Unit tests with pytest** — `pytest`, `pytest-flask`, `@pytest.fixture`
- **Test client** — `app.test_client().get()`, `post()`, `put()`, `delete()`
- **Fixtures and dependency injection** — `@pytest.fixture(scope="function")`
- **Mocks and side effects** — `unittest.mock.patch`, `MagicMock`
- **Database fixtures** — `Flask-Migrate`, `db.create_all()`, `db.session.add()`
- **Continuous integration** — GitHub Actions, GitLab CI, Docker Compose for tests

## Debugging Flask

- **Debug mode** — `app.debug = True`, debugger toolbar, breakpoints
- **Error handling** — `@app.errorhandler(500)`, custom error pages
- **Logging** — `logging.basicConfig()`, `app.logger.info()`
- **Environment variables** — `os.getenv()`, `.env` with `python-dotenv`
- **Sandboxing** — `flask.testing.FlaskClient`, `app.config.update(TESTING=True)`

## Best Practices

- Keep tests isolated — use `scope="function"` for fixtures
- Use `pytest-flask` for request/response testing
- Mock external services with `unittest.mock` or `pytest-mock`
- Use `app.test_client()` for integration testing
- Run tests in CI with `pytest` and `pytest-cov` for coverage

## Related Skills

- `python` — Python fundamentals, testing patterns
- `pytest` — pytest fixtures, mocking, parameterization
- `pytest-flask` — Flask-specific test utilities
- `flask-web-app-debugging` — Flask debugging, error handling, logging
- `hermes-agent` — multi-agent testing orchestration
