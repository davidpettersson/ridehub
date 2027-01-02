from datetime import timedelta
from importlib import import_module
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from returns.maybe import Nothing
from waffle.testutils import override_flag

from backoffice.models import Event, Program, Registration, UserMembershipNumber
from backoffice.services.membership_service import MembershipService
from backoffice.services.user_service import UserDetail, UserService

migration = import_module('backoffice.migrations.0099_lowercase_user_emails')


def create_account(username, email):
    user = User.objects.create_user(username=username, email=f'{username}@placeholder.example')
    User.objects.filter(pk=user.pk).update(email=email)
    return User.objects.get(pk=user.pk)


class FindAccountTests(TestCase):
    def setUp(self):
        self.service = UserService()

    def test_an_account_saved_with_capitals_is_found(self):
        # Arrange
        user = create_account('rae', 'Rae.Rider@Example.com')

        for email in ('rae.rider@example.com', 'Rae.Rider@Example.com', 'RAE.RIDER@EXAMPLE.COM'):
            with self.subTest(email):
                # Act
                found = self.service.find_by_email(email)

                # Assert
                self.assertEqual(found.unwrap(), user)

    def test_no_second_account_is_created(self):
        # Arrange
        user = create_account('rae', 'Rae@Example.com')

        # Act
        found = self.service.find_by_email_or_create(
            UserDetail(first_name='Rae', last_name='Rider', email='rae@example.com', phone='+16135550100'))

        # Assert
        self.assertEqual(found, user)
        self.assertEqual(User.objects.count(), 1)

    def test_the_lowercase_account_is_used_when_two_share_an_address(self):
        # Arrange
        create_account('first', 'Rae@Example.com')
        lowercase = create_account('second', 'rae@example.com')

        # Act
        with self.assertLogs('backoffice.services.user_service', 'WARNING') as logs:
            found = self.service.find_by_email('RAE@example.com')

        # Assert
        self.assertEqual(found.unwrap(), lowercase)
        self.assertNotIn('example.com', ''.join(logs.output))

    def test_the_oldest_account_is_used_when_none_or_all_are_lowercase(self):
        for emails in (('Rae@Example.com', 'RAE@example.com'), ('rae@example.com', 'rae@example.com')):
            with self.subTest(emails):
                # Arrange
                User.objects.all().delete()
                oldest = create_account('first', emails[0])
                create_account('second', emails[1])

                # Act
                found = self.service.find_by_email('rae@example.com')

                # Assert
                self.assertEqual(found.unwrap(), oldest)

    def test_an_active_account_is_used_before_an_inactive_one(self):
        # Arrange
        inactive = create_account('first', 'rae@example.com')
        User.objects.filter(pk=inactive.pk).update(is_active=False)
        active = create_account('second', 'Rae@Example.com')

        # Act
        found = self.service.find_by_email('rae@example.com')

        # Assert
        self.assertEqual(found.unwrap(), active)

    def test_a_new_account_gets_another_username_when_the_address_is_taken_as_one(self):
        detail = UserDetail(first_name='New', last_name='Rider', email='', phone='+16135550100')
        for username, email in (
            ('old@example.com', 'old@example.com'), ('kay_s@example.com', 'kay_ſ@example.com')):
            with self.subTest(email):
                # Arrange
                existing = create_account(username, f'moved-{username}')
                detail.email = email

                # Act
                created = self.service.find_by_email_or_create(detail)
                again = self.service.find_by_email_or_create(detail)

                # Assert
                self.assertNotEqual(created, existing)
                self.assertEqual(created.email, email)
                self.assertTrue(created.username.startswith(f'{User.normalize_username(email)}-'))
                self.assertEqual(again, created)
                self.assertEqual(User.objects.get(pk=existing.pk).first_name, '')

    def test_a_simultaneous_sign_up_uses_the_account_that_was_just_created(self):
        first = UserDetail(first_name='First', last_name='Rider', email='new@example.com', phone='+16135550100')
        second = UserDetail(first_name='Second', last_name='Rider', email='new@example.com', phone='+16135550199')
        find = UserService.find_by_email

        for added_by_staff, expected in ((False, 'First'), (True, 'Second')):
            with self.subTest(added_by_staff=added_by_staff):
                # Arrange
                User.objects.all().delete()
                lookups = []

                def find_then_sign_up_elsewhere(service, email):
                    found = find(service, email)
                    lookups.append(email)
                    if len(lookups) == 1:
                        UserService().find_by_email_or_create(first)
                    return found

                # Act
                with patch.object(UserService, 'find_by_email', find_then_sign_up_elsewhere):
                    user = self.service.find_by_email_or_create(second)
                if added_by_staff:
                    self.service.update_from_staff(user, second)

                # Assert
                self.assertEqual(User.objects.get(), user)
                self.assertEqual(User.objects.get().first_name, expected)
                self.assertFalse(User.objects.get().has_usable_password())

    def test_look_alike_and_wildcard_characters_do_not_match(self):
        # Arrange
        create_account('mike', 'mike_b@example.com')

        # Act & Assert
        for email in ('mıke_b@example.com', 'mikeab@example.com', 'mike%@example.com', 'ike_b@example.com'):
            with self.subTest(email):
                self.assertEqual(self.service.find_by_email(email), Nothing)

    def test_accounts_without_an_email_are_never_found(self):
        # Arrange
        create_account('blank', '')

        # Act & Assert
        for email in ('', None):
            self.assertEqual(self.service.find_by_email(email), Nothing)


class SaveAccountTests(TestCase):
    def test_saving_an_account_lowercases_its_email(self):
        # Act
        user = User.objects.create(username='rae', email='Rae@Example.com')

        # Assert
        self.assertEqual(User.objects.get(pk=user.pk).email, 'rae@example.com')

    def test_changing_an_email_in_the_admin_lowercases_it(self):
        # Arrange
        user = create_account('rae', 'rae@example.com')
        self.client.force_login(User.objects.create_superuser('admin', 'admin@example.com'))
        joined = timezone.localtime(user.date_joined)

        # Act
        response = self.client.post(reverse('admin:auth_user_change', args=[user.pk]), {
            'username': 'rae', 'email': 'New.Rae@Example.com', 'is_active': 'on',
            'date_joined_0': joined.strftime('%Y-%m-%d'), 'date_joined_1': joined.strftime('%H:%M:%S'),
        })

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.objects.get(pk=user.pk).email, 'new.rae@example.com')

    def test_an_address_another_account_uses_keeps_its_capitals(self):
        # Arrange
        first = create_account('first', 'Rae@Example.com')
        second = create_account('second', 'rae@example.com')

        # Act
        first.save()

        # Assert
        self.assertEqual(User.objects.get(pk=first.pk).email, 'Rae@Example.com')
        self.assertEqual(UserService().find_by_email('rae@example.com').unwrap(), second)

    def test_saving_other_fields_leaves_the_email_alone(self):
        # Arrange
        user = create_account('rae', 'Rae@Example.com')

        user.first_name = 'Rae'

        # Act
        user.save(update_fields=['first_name'])

        # Assert
        self.assertEqual(user.email, 'Rae@Example.com')
        self.assertEqual(User.objects.get(pk=user.pk).email, 'Rae@Example.com')


class LowercaseEmailsMigrationTests(TestCase):
    def _emails(self):
        return dict(User.objects.values_list('username', 'email'))

    def test_emails_are_lowercased_unless_another_account_uses_the_address(self):
        # Arrange
        create_account('alone', 'Alone@Example.com')
        create_account('lowercase', 'fine@example.com')
        create_account('original', 'Shared@Example.com')
        create_account('duplicate', 'shared@example.com')
        create_account('older', 'Twice@Example.com')
        create_account('newer', 'TWICE@example.com')
        create_account('blank', '')
        expected = {
            'alone': 'alone@example.com', 'lowercase': 'fine@example.com',
            'original': 'Shared@Example.com', 'duplicate': 'shared@example.com',
            'older': 'twice@example.com', 'newer': 'TWICE@example.com', 'blank': '',
        }

        for attempt in ('first', 'again'):
            with self.subTest(attempt):
                # Act
                migration.lowercase_emails(apps, None)

                # Assert
                self.assertEqual(self._emails(), expected)


class RiderWithCapitalsTests(TestCase):
    def setUp(self):
        starts_at = timezone.now() + timedelta(days=3)
        self.event = Event.objects.create(
            program=Program.objects.create(name='Sunday Rides'), name='Sunday Ride', starts_at=starts_at,
            registration_closes_at=starts_at, requires_emergency_contact=False, ride_leaders_wanted=False,
            requires_membership=False)
        self.rider = create_account('rae', 'Rae@Example.com')
        self.data = {
            'first_name': 'Rae', 'last_name': 'Rider', 'email': 'rae@example.com', 'phone': '+16135550100'}

    def _sign_up(self):
        return self.client.post(reverse('registration_create', args=[self.event.id]), self.data)

    def test_a_signed_in_rider_is_confirmed_on_their_own_account(self):
        # Arrange
        self.client.force_login(self.rider)

        # Act
        self._sign_up()

        # Assert
        registration = Registration.objects.get()
        self.assertEqual(registration.user, self.rider)
        self.assertEqual(registration.state, Registration.STATE_CONFIRMED)
        self.assertEqual(User.objects.count(), 1)

    def test_a_signed_in_rider_with_a_second_account_stays_on_their_own(self):
        # Arrange
        create_account('second', 'rae@example.com')
        self.client.force_login(self.rider)

        # Act
        self._sign_up()

        # Assert
        registration = Registration.objects.get()
        self.assertEqual(registration.user, self.rider)
        self.assertEqual(registration.state, Registration.STATE_CONFIRMED)

    def test_changes_made_to_the_account_during_sign_up_are_kept(self):
        # Arrange
        signed_in = User.objects.get(pk=self.rider.pk)
        User.objects.filter(pk=self.rider.pk).update(email='moved@example.com', is_staff=True)

        # Act
        user = UserService().find_by_email_or_create(
            UserDetail(first_name='Rae', last_name='Rider', email='rae@example.com', phone='+16135550100'),
            own_account=signed_in)

        # Assert
        saved = User.objects.get(pk=self.rider.pk)
        self.assertEqual(user, saved)
        self.assertEqual((saved.email, saved.is_staff, saved.first_name), ('moved@example.com', True, 'Rae'))

    @override_flag('capture_membership_number', active=True)
    def test_the_membership_number_is_saved_on_the_account_that_signed_up(self):
        # Arrange
        Event.objects.update(requires_membership=True)
        second = create_account('second', 'rae@example.com')
        MembershipService().save_membership_number(second, '99999')
        self.client.force_login(self.rider)

        # Act
        self.client.post(
            reverse('registration_create', args=[self.event.id]), {**self.data, 'membership_confirmation': 'on'})
        self.client.post(reverse('membership_number_capture', args=[self.event.id]), {'membership_number': '12345'})

        # Assert
        self.assertEqual(Registration.objects.get().user, self.rider)
        self.assertEqual(
            dict(UserMembershipNumber.objects.values_list('user', 'number')),
            {self.rider.pk: '12345', second.pk: '99999'})

    def test_a_signed_out_rider_gets_the_verification_email_on_their_own_account(self):
        # Act
        self._sign_up()

        # Assert
        registration = Registration.objects.get()
        self.assertEqual(registration.user, self.rider)
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)
        self.assertEqual(mail.outbox[0].to, ['Rae@Example.com'])

    def test_a_login_link_is_sent_to_the_address_on_the_account(self):
        # Act
        self.client.post(reverse('login_form'), {'email': 'RAE@example.com'})

        # Assert
        self.assertEqual([message.to for message in mail.outbox], [['Rae@Example.com']])

    def test_a_login_link_is_sent_when_two_accounts_share_an_address(self):
        # Arrange
        User.objects.filter(pk=self.rider.pk).update(email='rae@example.com')
        create_account('second', 'rae@example.com')

        # Act
        response = self.client.post(reverse('login_form'), {'email': 'rae@example.com'})

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)

    def test_a_login_link_is_not_sent_for_an_unknown_address(self):
        # Act
        response = self.client.post(reverse('login_form'), {'email': 'other@example.com'})

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mail.outbox, [])
