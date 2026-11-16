---
name: flask-web-app-debugging
description: Diagnose and fix errors in Flask web applications.
---

# Flask Web App Debugging

This skill covers debugging Flask web applications.

## Core Debugging Tools

- **Debug mode** — `app.debug = True`, debugger toolbar, breakpoints
- **Error handling** — `@app.errorhandler(500)`, custom error pages
- **Logging** — `logging.basicConfig()`, `app.logger.info()`
- **Environment variables** — `os.getenv()`, `.env` with `python-dotenv`
- **Sandboxing** — `flask.testing.FlaskClient`, `app.config.update(TESTING=True)`

## Debugging Techniques

- **Print statements and logging** — `logger.debug()`, `app.logger.info()`
- **Breakpoints** — `breakpoint()` in Python 3.7+, `pdb.set_trace()`
- **Post-mortem debugging** — `flask_debugtoolbar`, `Sentry`, `loguru`
- **Request inspection** — `print(request.method)`, `request.args`, `request.form`
- **Response inspection** — `print(response.status_code)`, `response.data`

## Common Flask Errors

- **500 Internal Server Error** — exceptions in view functions
- **404 Not Found** — routes not registered, URL building errors
- **502 Bad Gateway** — upstream server errors, database connection issues
- **503 Service Unavailable** — server overloaded, worker processes down
- **CORS errors** — missing `flask-cors` or misconfigured `CORS_ERROR`
- **Template rendering errors** — `TemplateNotFound`, `UndefinedError`

## Debugging Checklist

- [ ] Check the Flask application log
- [ ] Verify the database connection
- [ ] Check the request method and path
- [ ] Check the response status code
- [ ] Verify the template path and context
- [ ] Check the database query and result
- [ ] Verify the configuration file
- [ ] Check the application server

## Related Skills

- `flask-testing-and-debugging` — Flask testing and unit testing
- `python` — Python fundamentals, debugging techniques
- `pytest` — pytest fixtures, mocking, parameterization
- `hermes-agent` — multi-agent debugging orchestration
