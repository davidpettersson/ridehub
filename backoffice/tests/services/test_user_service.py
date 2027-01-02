from django.test import TestCase
from django.contrib.auth.models import User
from returns.maybe import Some, Nothing

from backoffice.models import UserProfile
from backoffice.services.user_service import UserService, UserDetail


class TestUserServiceFindByEmail(TestCase):
    def setUp(self):
        self.service = UserService()
        self.test_email = "test@example.com"
        User.objects.create_user(
            username=self.test_email,
            email=self.test_email,
            first_name="Existing",
            last_name="User"
        )
        
        self.lower_case_email_casing = "findcasing@example.com"
        User.objects.create_user(
            username=self.lower_case_email_casing,
            email=self.lower_case_email_casing,
            first_name="Existing",
            last_name="CasingUser"
        )

    def test_find_by_email_when_user_exists(self):
        # Act
        result = self.service.find_by_email(self.test_email)

        # Assert
        self.assertIsInstance(result, Some)
        user = result.unwrap()
        self.assertEqual(user.email, self.test_email)
        self.assertEqual(user.first_name, "Existing")
        self.assertEqual(user.last_name, "User")

    def test_find_by_email_when_user_does_not_exist(self):
        # Act
        result = self.service.find_by_email("nonexistent@example.com")

        # Assert
        self.assertEqual(Nothing, result)

    def test_find_by_email_with_different_casing(self):
        # Arrange
        upper_case_email = "FINDcasING@EXAMPLE.COM"
        mixed_case_email = "FindCasing@Example.com"

        # Act & Assert - Find using upper case
        result_upper = self.service.find_by_email(upper_case_email)
        self.assertIsInstance(result_upper, Some)
        self.assertEqual(result_upper.unwrap().email, self.lower_case_email_casing)

        # Act & Assert - Find using mixed case
        result_mixed = self.service.find_by_email(mixed_case_email)
        self.assertIsInstance(result_mixed, Some)
        self.assertEqual(result_mixed.unwrap().email, self.lower_case_email_casing)

    def test_find_by_email_creates_profile_if_none_exists(self):
        # Arrange - profiles are automatically created by signals
        initial_count = UserProfile.objects.count()

        # Act
        result = self.service.find_by_email(self.test_email)

        # Assert
        self.assertIsInstance(result, Some)
        user = result.unwrap()
        self.assertTrue(UserProfile.objects.filter(user=user).exists())

    def test_find_by_email_does_not_affect_existing_profile(self):
        # Arrange
        user = User.objects.get(email=self.test_email)
        # Profile is automatically created by signals, just update the phone
        user.profile.phone = "+16135552222"
        user.profile.save()
        initial_count = UserProfile.objects.count()

        # Act
        result = self.service.find_by_email(self.test_email)

        # Assert
        self.assertIsInstance(result, Some)
        self.assertEqual(UserProfile.objects.count(), initial_count)
        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.phone, "+16135552222")


class TestUserServiceFindByEmailOrCreate(TestCase):
    def setUp(self):
        self.service = UserService()
        self.test_email = "test@example.com"
        self.test_phone = "+16135551234"
        self.test_user_detail = UserDetail(
            first_name="Test",
            last_name="User",
            email=self.test_email,
            phone=self.test_phone,
        )
        
        # User for non-staff update test
        self.non_staff_email = "nonstaffupdate@example.com"
        non_staff_user = User.objects.create_user(
            username=self.non_staff_email,
            email=self.non_staff_email,
            first_name="Old",
            last_name="Name"
        )
        non_staff_user.set_unusable_password()
        non_staff_user.save()
        # Profile is automatically created by signals, just update the phone
        non_staff_user.profile.phone = "+16135558888"
        non_staff_user.profile.save()
        
        # User for staff no-update test
        self.staff_email = "staffnoupdate@example.com"
        staff_user = User.objects.create_user(
            username=self.staff_email,
            email=self.staff_email,
            first_name="Old",
            last_name="Name",
            is_staff=True
        )
        staff_user.set_unusable_password()
        staff_user.save()
        
        # Users for casing test
        self.non_staff_casing_email = "nonstaffcasing@example.com"
        non_staff_casing_user = User.objects.create_user(
            username=self.non_staff_casing_email,
            email=self.non_staff_casing_email,
            first_name="OldNon",
            last_name="Staff"
        )
        # Profile is automatically created by signals, just update the phone
        non_staff_casing_user.profile.phone = "+16135557777"
        non_staff_casing_user.profile.save()

        self.staff_casing_email = "staffcasing@example.com"
        staff_casing_user = User.objects.create_user(
            username=self.staff_casing_email,
            email=self.staff_casing_email,
            first_name="Old",
            last_name="Staff",
            is_staff=True
        )
        staff_casing_user.save()

    def test_find_by_email_or_create_when_user_does_not_exist(self):
        # Act
        user = self.service.find_by_email_or_create(self.test_user_detail)

        # Assert
        self.assertEqual(user.email, self.test_email)
        self.assertEqual(user.first_name, "Test")
        self.assertEqual(user.last_name, "User")
        self.assertFalse(user.has_usable_password())
        self.assertFalse(user.is_staff)
        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.phone, self.test_phone)
        # Check it was actually created
        self.assertTrue(User.objects.filter(email=self.test_email).exists())

    def test_find_by_email_or_create_does_not_update_existing_by_default(self):
        # Arrange
        user = User.objects.get(email=self.non_staff_email)
        user.profile.emergency_contact_name = "Original Contact"
        user.profile.emergency_contact_phone = "613-555-0100"
        user.profile.save()

        attacker_detail = UserDetail(
            first_name="Attacker",
            last_name="Injected",
            email=self.non_staff_email,
            phone="+16135550000",
            emergency_contact_name="Attacker Contact",
            emergency_contact_phone="613-555-9999",
        )

        # Act
        result = self.service.find_by_email_or_create(attacker_detail)

        # Assert
        self.assertEqual(result.pk, user.pk)
        result.refresh_from_db()
        self.assertEqual(result.first_name, "Old")
        self.assertEqual(result.last_name, "Name")
        result.profile.refresh_from_db()
        self.assertEqual(result.profile.phone, "+16135558888")
        self.assertEqual(result.profile.emergency_contact_name, "Original Contact")
        self.assertEqual(result.profile.emergency_contact_phone, "613-555-0100")

    def test_find_by_email_or_create_when_non_staff_user_exists(self):
        # Arrange
        user_detail_upper = UserDetail(
            first_name="Test",
            last_name="User",
            email="NONSTAFFUPDATE@EXAMPLE.COM", # Upper case email
            phone="+16135552222"
        )

        # Act
        user = self.service.find_by_email_or_create(user_detail_upper)
        self.service.update_from_staff(user, user_detail_upper)

        # Assert
        self.assertEqual(user.email, self.non_staff_email) # Original email
        self.assertEqual(user.first_name, "Test")  # Should be updated
        self.assertEqual(user.last_name, "User")   # Should be updated
        self.assertFalse(user.has_usable_password())
        self.assertFalse(user.is_staff)
        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.phone, "+16135552222")

    def test_find_by_email_or_create_when_staff_user_exists(self):
        # Arrange
        user = User.objects.get(email=self.staff_email)
        # Profile is automatically created by signals, just update the phone
        user.profile.phone = "+16135559999"
        user.profile.save()
        
        user_detail_mixed = UserDetail(
            first_name="Test",
            last_name="User",
            email="StaffNoUpdate@Example.com", # Mixed case email
            phone="+16135552222"
        )
        
        # Act
        user = self.service.find_by_email_or_create(user_detail_mixed)
        self.service.update_from_staff(user, user_detail_mixed)

        # Assert
        self.assertEqual(user.email, self.staff_email) # Original email
        self.assertEqual(user.first_name, "Test")  # Should be updated
        self.assertEqual(user.last_name, "User")  # Should be updated
        self.assertFalse(user.has_usable_password())
        self.assertTrue(user.is_staff)
        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.phone, "+16135552222")

    def test_find_by_email_or_create_with_different_casing_updates_non_staff(self):
        # Arrange
        non_staff_detail_upper = UserDetail("NewNon", "Staff", "NONSTAFFCASING@EXAMPLE.COM", "+16135552222")
        
        # Act
        updated_non_staff = self.service.find_by_email_or_create(non_staff_detail_upper)
        self.service.update_from_staff(updated_non_staff, non_staff_detail_upper)
        
        # Assert
        self.assertEqual(updated_non_staff.email, self.non_staff_casing_email)
        self.assertEqual(updated_non_staff.first_name, "NewNon") # Updated
        self.assertEqual(updated_non_staff.last_name, "Staff") # Updated
        self.assertFalse(updated_non_staff.is_staff)
        profile = UserProfile.objects.get(user=updated_non_staff)
        self.assertEqual(profile.phone, "+16135552222")

    def test_find_by_email_or_create_with_different_casing_updates_staff(self):
        # Arrange
        user = User.objects.get(email=self.staff_casing_email)
        # Profile is automatically created by signals, just update the phone
        user.profile.phone = "+16135559999"
        user.profile.save()

        staff_detail_mixed = UserDetail("New", "Staff", "StaffCasing@Example.com", "+16135552222")

        # Act
        found_staff = self.service.find_by_email_or_create(staff_detail_mixed)
        self.service.update_from_staff(found_staff, staff_detail_mixed)

        # Assert
        self.assertEqual(found_staff.email, self.staff_casing_email)
        self.assertEqual(found_staff.first_name, "New") # Should be updated
        self.assertEqual(found_staff.last_name, "Staff") # Should be updated
        self.assertTrue(found_staff.is_staff)
        profile = UserProfile.objects.get(user=found_staff)
        self.assertEqual(profile.phone, "+16135552222")

    def test_find_by_email_or_create_keeps_unusable_password_unchanged(self):
        # Arrange
        user = User.objects.get(email=self.non_staff_email)
        password_before = user.password
        user_detail = UserDetail(
            first_name="Test",
            last_name="User",
            email=self.non_staff_email,
            phone="+16135552222",
        )

        # Act
        self.service.update_from_staff(self.service.find_by_email_or_create(user_detail), user_detail)

        # Assert
        user.refresh_from_db()
        self.assertEqual(user.password, password_before)

    def test_find_by_email_or_create_makes_usable_password_unusable_for_non_staff(self):
        # Arrange
        user = User.objects.get(email=self.non_staff_email)
        user.set_password("secret123")
        user.save()
        user_detail = UserDetail(
            first_name="Test",
            last_name="User",
            email=self.non_staff_email,
            phone="+16135552222",
        )

        # Act
        self.service.update_from_staff(self.service.find_by_email_or_create(user_detail), user_detail)

        # Assert
        user.refresh_from_db()
        self.assertFalse(user.has_usable_password())

    def test_find_by_email_or_create_saves_emergency_contact_to_new_profile(self):
        # Arrange
        user_detail = UserDetail(
            first_name="New",
            last_name="User",
            email="newemergency@example.com",
            phone="+16135551234",
            emergency_contact_name="Jane Doe",
            emergency_contact_phone="613-555-0199",
        )

        # Act
        user = self.service.find_by_email_or_create(user_detail)

        # Assert
        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.emergency_contact_name, "Jane Doe")
        self.assertEqual(profile.emergency_contact_phone, "613-555-0199")

    def test_find_by_email_or_create_saves_emergency_contact_to_existing_profile(self):
        # Arrange
        user_detail = UserDetail(
            first_name="Test",
            last_name="User",
            email=self.non_staff_email,
            phone="+16135552222",
            emergency_contact_name="John Smith",
            emergency_contact_phone="613-555-0200",
        )

        # Act
        user = self.service.find_by_email_or_create(user_detail)
        self.service.update_from_staff(user, user_detail)

        # Assert
        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.emergency_contact_name, "John Smith")
        self.assertEqual(profile.emergency_contact_phone, "613-555-0200")

    def test_find_by_email_or_create_does_not_overwrite_emergency_contact_with_empty(self):
        # Arrange
        user = User.objects.get(email=self.non_staff_email)
        user.profile.emergency_contact_name = "Existing Contact"
        user.profile.emergency_contact_phone = "613-555-0100"
        user.profile.save()

        user_detail = UserDetail(
            first_name="Test",
            last_name="User",
            email=self.non_staff_email,
            phone="+16135552222",
        )

        # Act
        self.service.update_from_staff(self.service.find_by_email_or_create(user_detail), user_detail)

        # Assert
        user.profile.refresh_from_db()
        self.assertEqual(user.profile.emergency_contact_name, "Existing Contact")
        self.assertEqual(user.profile.emergency_contact_phone, "613-555-0100")

    def test_find_by_email_or_create_updates_emergency_contact_when_provided(self):
        # Arrange
        user = User.objects.get(email=self.non_staff_email)
        user.profile.emergency_contact_name = "Old Contact"
        user.profile.emergency_contact_phone = "613-555-0100"
        user.profile.save()

        user_detail = UserDetail(
            first_name="Test",
            last_name="User",
            email=self.non_staff_email,
            phone="+16135552222",
            emergency_contact_name="New Contact",
            emergency_contact_phone="613-555-0200",
        )

        # Act
        self.service.find_by_email_or_create(user_detail, own_account=user)

        # Assert
        user.profile.refresh_from_db()
        self.assertEqual(user.profile.emergency_contact_name, "New Contact")
        self.assertEqual(user.profile.emergency_contact_phone, "613-555-0200")

    def test_update_from_staff_only_fills_in_a_missing_or_incomplete_emergency_contact(self):
        user = User.objects.get(email=self.non_staff_email)
        user_detail = UserDetail(
            first_name="Test", last_name="User", email=self.non_staff_email, phone="+16135552222",
            emergency_contact_name="Typed Contact", emergency_contact_phone="613-555-0200")
        typed = ("Typed Contact", "613-555-0200")
        for own, expected in (
                (("Own Contact", "613-555-0100"), ("Own Contact", "613-555-0100")),
                (("Own Contact", ""), typed), (("", "613-555-0100"), typed), (("", ""), typed)):
            with self.subTest(own=own):
                # Arrange
                UserProfile.objects.filter(user=user).update(
                    emergency_contact_name=own[0], emergency_contact_phone=own[1])

                # Act
                self.service.update_from_staff(User.objects.get(pk=user.pk), user_detail)

                # Assert
                profile = UserProfile.objects.get(user=user)
                self.assertEqual((profile.emergency_contact_name, profile.emergency_contact_phone), expected)
                self.assertEqual(profile.phone, "+16135552222")


class TestUserServiceUpdateNameVisibility(TestCase):
    def setUp(self):
        self.service = UserService()
        self.user = User.objects.create_user(
            username="rider@example.com",
            email="rider@example.com",
            first_name="Rider",
            last_name="User"
        )

    def test_default_name_visibility_is_public(self):
        # Assert
        self.assertEqual(self.user.profile.name_visibility, UserProfile.NameVisibility.PUBLIC)

    def test_update_name_visibility_to_only_users(self):
        # Act
        self.service.update_name_visibility(self.user, UserProfile.NameVisibility.ONLY_USERS)

        # Assert
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.name_visibility, UserProfile.NameVisibility.ONLY_USERS)

    def test_update_name_visibility_to_only_required_users(self):
        # Act
        self.service.update_name_visibility(self.user, UserProfile.NameVisibility.ONLY_REQUIRED_USERS)

        # Assert
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.name_visibility, UserProfile.NameVisibility.ONLY_REQUIRED_USERS)

    def test_update_name_visibility_rejects_invalid_choice(self):
        # Act & Assert
        with self.assertRaises(Exception):
            self.service.update_name_visibility(self.user, 'xx')

        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.name_visibility, UserProfile.NameVisibility.PUBLIC)
