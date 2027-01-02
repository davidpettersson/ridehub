# User Authentication in RideHub

This document describes the authentication methods available in RideHub and when each is used.

## Design Goal: Frequent Users Stay Signed In

The desirable steady state is that frequent users are signed in most of the time.
Signed-in users get prefilled registration forms, skip email verification, and can
manage their registrations, so the system is designed to establish and preserve
authenticated sessions wherever possible:

- Verifying an email at registration signs the user in, not just confirms the registration
- All anonymous registrations go through that sign-in-producing verification step
- Sessions last 90 days and roll forward on every visit (`SESSION_COOKIE_AGE`,
  `SESSION_SAVE_EVERY_REQUEST` in `settings.py`), so a member only gets signed out
  after 90 days of inactivity

Changes that shorten sessions, add sign-out paths, or let users complete flows
anonymously work against this goal and should be weighed accordingly.

## Authentication Methods

### 1. Passwordless Email Links (Primary)

**For**: All registered members

This is the primary authentication method for the thousands of club members who have registered for rides.

**How it works**:
1. User visits `/login/` and enters their email address
2. System generates a secure, time-limited token using django-sesame
3. An email is sent with a login link containing the token
4. User clicks the link and is automatically logged in

**Configuration** (in `settings.py`):
- `SESAME_MAX_AGE`: Token validity period (default: 15 minutes)
- `SESAME_ONE_TIME`: If set, tokens can only be used once

**Requirements**:
- User must have previously registered for at least one ride
- Email address must match an existing account

### 2. Microsoft Azure AD (Secondary)

**For**: Club volunteers with @ottawabicycleclub.ca accounts

Club board members and volunteers who have Microsoft 365 accounts can sign in directly without waiting for an email.

**How it works**:
1. User clicks "Sign in with Microsoft" on the login page
2. User is redirected to Microsoft's login page
3. After authentication, Microsoft returns the user's profile (email, name)
4. If a RideHub account exists with that email, it's automatically linked
5. User is logged in

**Auto-linking behavior**:
- If an @ottawabicycleclub.ca user already has a RideHub account (from ride registrations), their Microsoft identity is linked to the existing account
- All existing data (registrations, profile) is preserved
- Future logins via Microsoft are instant

**Automatic permissions for @ottawabicycleclub.ca users**:
- Automatically set as Django staff (`is_staff = True`)
- Staff can use the management pages (`/manage`), but not see or change registrations
- This happens on every login

**Access to registrations**:
- The permission "Can manage registrations" lets staff see and change riders' registrations
- The "Ride Administrators" group has it. Admins decide who is in the group; signing in doesn't change it.
  Taking someone out of the group works right away
- Signing in with Microsoft used to add people to the group, and they stay in it until an admin removes them. Review its
  members under Users in the admin, by filtering on the group
- Rights in the Django admin are separate: someone who can view registrations there doesn't need this permission
- Without the permission, staff see what any signed-in member sees. Ride leaders keep access to the
  contact details for the rides they lead
- `ManagementAccessService` holds these rules

**Sessions end on promotion**:
- When an account becomes staff for the first time, every session opened before that sign-in is ended
- This stops anyone who was already signed in to the account from gaining staff access

**Returning to a page**:
- Someone who opens a page that needs signing in, such as `/manage`, returns to it after the Microsoft sign-in
- Login links sent by email always open the profile page

**Exposed pages**:
- Only the Microsoft sign-in pages from django-allauth are routed in `ridehub/urls.py`
- Do not include `allauth.urls`: its signup and email pages accept addresses without verifying them

**Configuration**:
- Requires Azure AD app registration (see `docs/users-configure-azure-ad-authentication.md`)
- Environment variables: `AZURE_AD_CLIENT_ID`, `AZURE_AD_CLIENT_SECRET`, `AZURE_AD_TENANT_ID`
- Restricted to the Ottawa Bicycle Club tenant only

### 3. Django Admin (Superusers Only)

**For**: Site administrators

Traditional username/password authentication is available only through the Django admin interface at `/admin/`.

**How it works**:
- Superuser accounts are created via `python manage.py createsuperuser`
- These accounts use Django's built-in password authentication
- Only used for administrative access, not for the main application
- The "Admin" link is in the account menu, for staff who hold a permission other than "Can manage
  registrations". Volunteers use the management pages at `/manage`, which "Manage" in the menu and the buttons on event pages open

## Email Verification at Event Registration

All anonymous event registrations are held in an `unverified` state until the
registrant clicks a verification link sent by email — having verified the email
in the past is not sufficient. Clicking the link confirms the registration, marks
the email as verified, and signs the user in. Signed-in users registering for
themselves are confirmed directly and their email is considered verified
automatically. The verification link is always sent to the account's own address,
even if staff have edited the email on the registration, and it only signs the user
in when the two addresses match. If the event filled up before the link was followed,
the rider is told they were declined and stays unregistered. This nudges returning members to sign in rather than registering
anonymously.

Someone who signs up again while signed out, before following the link, gets a new link. Their newest answers replace the
earlier ones, and every link they were sent confirms those. Someone who is already registered gets an email that says so,
and nothing changes. The page they see is the same in every case, so it doesn't reveal who is registered.

## Rate Limits

Sign-in and registration are limited to stop email flooding, bulk fake registrations
and password guessing. The limits live in `backoffice/services/rate_limit_service.py`.

| Action | Per network address | Per email address or account |
| --- | --- | --- |
| Request a login link | 50 per 15 minutes | 5 per 15 minutes |
| Register for an event while signed out | 100 per hour | 10 per hour |
| Password sign-in at `/admin/login/` | 10 per 15 minutes | 50 per hour |

- Only valid form submissions count for login links and registrations, so typing mistakes don't use up attempts
- Signed-in users can register without limits
- The answer is the same whether or not an account exists
- The login link window matches `SESAME_MAX_AGE`, so someone who hits the email limit
  still has a working link. Keep the two in step
- Admin password tries count against the account, whether the username or the email address is typed
- An admin who is locked out of password sign-in can still request a login link at `/login/`. Capitals in
  the account's email address don't matter
- Counters are kept in Redis, with addresses and emails hashed. If Redis is unavailable, requests are allowed
- The network address is the last entry in `X-Forwarded-For`, which the Heroku router adds. Putting a proxy
  or CDN in front of the site would make all visitors share one address, so update
  `RequestService.fetch_trusted_address` first

## User Lifecycle

### Account Creation

Users are created in RideHub through:

1. **Event registration**: When someone registers for a ride, their account is created via `UserService.find_by_email_or_create()`.
   When staff add a rider who has an account, the name and phone number they enter are saved to it once the rider is added.
   An emergency contact the rider already has is kept
2. **Azure AD first login**: If a volunteer signs in via Microsoft and no account exists, one is created automatically

### UserProfile

Every user automatically gets a `UserProfile` created via a Django signal. The profile stores:
- Phone number
- Gender identity (optional)
- Legacy flag (for imported data)

### Email Normalization

All email addresses are lowercased when an account is saved, also in the Django admin. Accounts are found whatever
capitals are used. If two accounts share an address, an active one is
used before an inactive one, then the one saved in lowercase, then the oldest. This ensures:
- `John.Doe@example.com` and `john.doe@example.com` are treated as the same account
- Azure AD logins correctly match existing accounts

## Security Considerations

- No passwords are stored for regular users (passwordless design)
- Email tokens are short-lived (15 minutes default) and optionally single-use
- Azure AD tenant restriction prevents unauthorized Microsoft accounts
- Admin accounts should use strong passwords and are separate from member accounts
