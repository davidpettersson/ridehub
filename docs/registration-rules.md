# Registration Rules

`backoffice/services/registration_transitions.py` decides what happens to a registration. Each action is a function that
takes the facts about the event and the registration's state, and returns a `Transition`: the outcome, the new state,
whether the rider's answers are replaced, and the email to send. The functions don't use the database or send anything.

| Action | Function |
|---|---|
| A rider signs up | `sign_up` |
| A rider follows a confirmation link | `follow_link` |
| Staff add a rider | `add_by_staff` |
| A rider withdraws | `withdraw` |
| Staff withdraw a rider | `withdraw_by_staff` |

`RegistrationService` locks the event, reads the facts, calls the function, saves the result and sends the email. To change
a rule, change its function.

## Checks

- **Table tests** (`test_registration_transitions.py`) list the expected outcome for each situation.
- **Model tests** (`test_registration_model.py`) start with an empty event, try every action in every order with three
  riders, and check rules that must always hold, such as "only staff exceed the limit". When a rule breaks, the failure
  shows the step that broke it. Add a new action to `_list_rider_steps` so that it's included. The model assumes that
  registration is switched on without an external link, and that each rider signs up at most twice and has at most one
  active registration. It has its own copy of how an event's state can change, so update that with `Event`.
- **Simultaneous changes** (`test_simultaneous_changes.py`) check the locking, which the model can't. See
  [Running the Tests on PostgreSQL](testing-postgres.md).
- **Types:** `uv run mypy` checks the modules listed under `[tool.mypy]` in `pyproject.toml`. CI runs it too.
