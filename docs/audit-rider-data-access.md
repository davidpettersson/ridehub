# Rider data access trail

Ride leaders, and staff with the permission "Can manage registrations", can view rider contact details. Each view is recorded as an
`AuditEvent`, visible in the admin under Audit events.

| Action | Recorded when |
|--------|---------------|
| `emergency_contacts_revealed` | "Reveal contact details" is used on the riders page, or "Show emergency contacts" on "Manage registrations" |
| `registration_management_viewed` | "Manage registrations" is opened. It shows names, emails and phone numbers. The names of withdrawn riders are listed too, but aren't in the entry |
| `registration_opened` | A registration is opened for editing, which shows all its contact details |
| `printable_emergency_contacts_viewed` | The printable contact page is opened |
| `all_emails_copied` | All rider emails are copied |
| `ride_leader_emails_copied` | Ride leader emails are copied |

Besides who, when and which event, `details` holds:

- `roles`: whether the viewer was a `ride_leader` for the event, `staff` with that permission, or both, at that moment
- `fields`: which kinds of data were shown
- `registration_ids`: whose data was shown, after any filters the viewer applied

Only registration ids are stored, never the contact details themselves. The event is written
before the response is sent, so if recording fails, no data is shown. Events recorded before
`details` was introduced have it empty.

To find everyone who viewed a given registration (PostgreSQL only):

```python
AuditEvent.objects.filter(details__registration_ids__contains=[registration_id])
```
