# Running the Tests on PostgreSQL

Production uses PostgreSQL, while development uses SQLite. CI runs the whole suite on both.

- SQLite ignores row locks, so the tests in `backoffice/tests/test_simultaneous_changes.py` are skipped there. They start
  several threads that change the same event or registration at once.
- To run the suite on PostgreSQL, set `TEST_DATABASE_URL` to a local server. Django creates a separate test database
  there and removes it afterwards:

  ```
  TEST_DATABASE_URL=postgres://postgres:postgres@localhost:5432/ridehub uv run python manage.py test
  ```

- Set it for one command at a time, as above. Other commands, such as `runserver` and `migrate`, would use that
  database too.
- Don't give records fixed ids in tests. PostgreSQL's own numbering can reach the same id later in the run.
