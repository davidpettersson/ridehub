# Event State Machine

This document describes the event lifecycle state machine. The `state` field is the single source of truth for event visibility, cancellation, and archival status.

## States

The Event model has five possible states, defined as class constants (e.g., `Event.STATE_LIVE`):

| State       | Description                                    | Listed publicly | Public detail page      | Registration |
|-------------|------------------------------------------------|-----------------|-------------------------|--------------|
| `draft`     | Event is being prepared                        | No              | Full page               | Closed       |
| `announced` | Event is visible but not open for registration | Yes             | Full page               | Closed       |
| `live`      | Event is live and accepting registrations      | Yes             | Full page               | Open         |
| `cancelled` | Event has been cancelled                       | Yes             | Full page               | Closed       |
| `archived`  | Event has been removed/deleted                 | No              | Not found (404)         | Closed       |

"Listed publicly" covers the upcoming-events list and the calendar. The public detail URL stays
resolvable in every state except `archived`. A `draft` event is reachable by anyone holding its link,
which is what makes sharing a work-in-progress event with a colleague possible. An `archived` event is
a 404 for everyone, exactly like an event that never existed.

## Computed Properties

The model provides computed properties derived from `state`:

| Property    | True when state is                          |
|-------------|---------------------------------------------|
| `visible`   | `announced`, `live`, `cancelled`            |
| `cancelled` | `cancelled`                                 |
| `archived`  | `archived`                                  |

## State Transitions

```
                    +-----------+
                    |   draft   |
                    +-----+-----+
                          |
            +-------------+-------------+
            |                           |
            v                           v
      +-----------+               +-----------+
      | announced |<------------->|   live    |
      +-----------+               +-----+-----+
                                        |
                                        v
                                  +-----------+
                                  | cancelled |
                                  +-----------+

      draft, announced, live, cancelled ------> archived
```

Any state can transition to `archived`. Nothing transitions out of `archived`: archival is
permanent and an archived event can never be restored.

### Available Transitions

| Transition   | Source States                        | Target State | Side Effects          | Guard Conditions                |
|--------------|--------------------------------------|--------------|-----------------------|---------------------------------|
| `live()`     | draft, announced                     | live         | None                  | None                            |
| `announce()` | draft, live                          | announced    | None                  | No confirmed registrations      |
| `draft()`    | announced, live                      | draft        | None                  | No confirmed registrations      |
| `cancel()`   | live                                 | cancelled    | Sets `cancelled_at`   | None                            |
| `archive()`  | draft, announced, live               | archived     | Sets `archived_at`    | No confirmed registrations      |
| `archive()`  | cancelled                            | archived     | Sets `archived_at`    | None                            |

An event that has confirmed registrations must be cancelled before it can be archived. Cancelling
notifies the registrants; archiving afterwards is unguarded because that notification already went out.

Riders can only be confirmed while the event is `live`. This covers signing up and following a
verification link, which also sends no new link when the event is in another state. Both lock the event,
so a rider is either confirmed before a cancellation and told about it, or not confirmed at all. Staff
can still add riders to draft and announced events, but not to cancelled ones.

## Archival

Archival is a permanent administrative cleanup step, not a member-facing one:

- Archived events are excluded from public event listings and the calendar.
  `EventService.fetch_events` excludes them by default.
- Every page of an archived event returns 404, for visitors, members, ride leaders and staff alike.
  This includes the riders list, contacts, emails, forecasts and registration management. Views look
  events up through `Event.objects.not_archived()`; use it for any new event page.
- Registrations for an archived event can't be edited, withdrawn or verified from an old link. They
  don't appear in members' past events, ride counts, the yearly review, the agent tools or the
  unconfirmed registrations alert.
- Archiving is irreversible. There is no transition out of `archived`, and re-archiving an already
  archived event is reported back to the admin as a no-op rather than an error.
- `archived_at` records when it happened; `archival_reason` records why. Both are read-only in the
  admin and only ever set through the Archive Event action, which requires a non-blank reason.
- No email is sent when an event is archived.
- Archived events remain visible in the admin changelist and can still be duplicated. A duplicate of
  an archived event is created as a `draft` and carries over neither `archived_at` nor
  `archival_reason`.

## Admin Interface

The state field is:
- Displayed in the event list view
- Available as a filter
- Editable via a dropdown in the detail view
- State changes trigger FSM transitions with side effects and guard conditions
- Invalid transitions or guard failures show validation errors in the admin UI

`cancelled` and `archived` are not offered in the state dropdown. Both are reached only through
their respective changelist actions, which show a confirmation page first. Both actions require a
reason: the submitted value is stripped, and a blank or whitespace-only reason redisplays the
confirmation page with an error rather than relying on the HTML `required` attribute. Nothing is
transitioned and no email is sent when the reason is rejected.
