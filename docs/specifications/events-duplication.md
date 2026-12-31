# Events: Duplication

## Summary

Duplication of events happens in the management pages (`/manage`), one event at a time, or in the admin. It is meant to reduce the work burden for ride administrators that
frequently need to create either a new single or multiple events based off existing records. For instance,
one ride admin needs to duplicate his Thursday ride event to happen the next Thursday and only make minimal
changes to it. Other ride administrators need to duplicate a month's worth of events, for instance all Sunday
rides, and so they need more of a bulk editing functionality in combination with the duplication.

## Event data record duplication

Rules:

 - Duplication of an event creates a new event record.
 - All fields from the existing event are copied over to the new event, with exceptions. A field added to the
   event later is copied too, unless it is listed in `FIELDS_NOT_DUPLICATED` in `EventService`:
   - A new event must never carry over any cancellation status.
   - A new event keeps the state of a draft, announced or live event. A cancelled event is duplicated as a draft.
   - A new event must never carry over archived status. An archived event may be duplicated; the
     duplicate is created as a draft.
   - A new event must never carry over legacy import fields.
 - Linked records may sometimes be deep copied, sometimes not.
   - Ride records must be duplicated.
     - Routes referenced from a ride must never be duplicated, but the ride should reference the same route.
     - Speed ranges referenced from a ride must never be duplicated, but the ride should be associated to the same ranges.
   - Registration records must never be duplicated.
   - Program records must never be duplicated.

## User experience

Flow:

 - The ride admin will use the checkboxes and select one or more events to duplicate in the admin
 - Once they select the duplicate action, a bulk edit view is shown.
 - For each ride selected for duplication, the administrator must have the option to:
   - Change the name of the event
   - Change the date of the event (the time of day is inherited from the original event)
 - When the administrator presses save, the new events should be created as per the rules above, with the following side-effects:
   - Name should be changed to what was entered in the bulk edit view
   - Date of the event should be updated to what was entered in the bulk view
   - Start time, end time, and registration close time inherit the same time of day from the original event, shifted to the new date. Dates and times are Ottawa local time, so a 9 am event stays at 9 am across a clock change
 - The new date must be between a year ago and five years from now
 - If something is wrong with one row, nothing is created and the page keeps what was entered
 - Once everything is saved, the ride administrator must be redirected to the event index view with a success message at the top

## Field copying rules

| Field | Action |
|-------|--------|
| name | Use form value |
| location, location_url, description | Copy from source |
| external_registration_url, registration_limit | Copy from source |
| virtual, all_day, registration_enabled, ride_leaders_wanted | Copy from source |
| requires_emergency_contact, requires_membership, ask_first_time_attendee, ask_prospective_member | Copy from source |
| organizer_email | Copy from source |
| program | Same FK reference |
| starts_at | Inherit time from source, use new date from form |
| ends_at | Inherit time from source, shift date by same offset as starts_at |
| registration_closes_at | Inherit time from source, shift date by same offset as starts_at |
| state | Copy from source when draft, announced or live, otherwise `draft` |
| cancelled, cancelled_at, cancellation_reason | Reset to defaults |
| rescheduled_at, reschedule_reason, previous_starts_at, previous_ends_at | Do not copy (use defaults) |
| archived_at, archival_reason | Do not copy (use defaults) |
| legacy, legacy_event_id | Do not copy (use defaults) |

## Ride copying

Each ride is deep copied as a new `Ride` object with:
- Same `name`, `description`, `ordering` values
- Same `route` FK reference (not duplicated)
- Same `speed_ranges` M2M associations (not duplicated)
