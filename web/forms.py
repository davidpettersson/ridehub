from django import forms
from phonenumber_field.formfields import PhoneNumberField

from backoffice.models import Registration, Event, Ride, SpeedRange, UserProfile
from backoffice.services.registration_service import RegistrationService

EVENT_CHANGED_MESSAGE = 'The event was changed just now. Please check your answers and submit again.'


def bool_to_yes_no(value, choices_class):
    if value is None:
        return None
    return choices_class.YES if value else choices_class.NO


class EventRegistrationFieldsMixin:
    def _apply_widget_classes(self):
        for field_name, field in self.fields.items():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs['class'] = 'form-check-input'
            elif isinstance(field.widget, forms.Select) and not isinstance(field.widget, forms.RadioSelect):
                field.widget.attrs['class'] = 'form-select'
            elif not isinstance(field.widget, (forms.HiddenInput, forms.RadioSelect)):
                field.widget.attrs['class'] = 'form-control'

    def clean(self):
        cleaned_data = super().clean()
        ride = cleaned_data.get('ride')
        speed_range_preference = cleaned_data.get('speed_range_preference')

        registration_service = RegistrationService()
        errors = registration_service.validate_registration_selections(
            self.event, ride, speed_range_preference
        )
        for field, message in errors.items():
            self.add_error(field, message)

        return cleaned_data


class RegistrationForm(EventRegistrationFieldsMixin, forms.Form):
    first_name = forms.CharField(
        max_length=128,
        required=True,
        min_length=2,
        widget=forms.TextInput(attrs={
            'autocomplete': 'given-name'
        })
    )

    last_name = forms.CharField(
        max_length=128,
        required=True,
        min_length=2,
        widget=forms.TextInput(attrs={
            'autocomplete': 'family-name'
        })
    )

    email = forms.EmailField(
        max_length=128,
        required=True,
        widget=forms.EmailInput(attrs={
            'autocomplete': 'email'
        })
    )

    phone = PhoneNumberField(
        region='CA',
        label="Phone number",
    )

    def __init__(self, *args, **kwargs):
        event: Event = kwargs.pop('event', None)
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

        assert event
        self.event = event

        if user is not None and user.is_authenticated and user.email:
            self.fields['email'].disabled = True
            self.initial['email'] = user.email

        registration_service = RegistrationService()
        requirements = registration_service.get_event_requirements(event)
        rides = registration_service.get_rides_for_event(event)

        if requirements.requires_emergency_contact:
            self.fields['emergency_contact_name'] = forms.CharField(
                max_length=128,
                min_length=2,
                label="Emergency contact name",
                required=True,
                widget=forms.TextInput(attrs={
                    'autocomplete': 'off'
                })
            )
            self.fields['emergency_contact_phone'] = forms.CharField(
                max_length=128,
                min_length=2,
                label="Emergency contact phone",
                required=True,
                widget=forms.TextInput(attrs={
                    'type': 'tel',
                    'autocomplete': 'off'
                })
            )

        if rides.exists():
            self.fields['ride'] = forms.ModelChoiceField(
                queryset=rides,
                label="Ride",
                required=True
            )

            self.fields['speed_range_preference'] = forms.ModelChoiceField(
                queryset=SpeedRange.objects.all(),
                label="Speed range preference",
                required=False
            )

        if requirements.ride_leaders_wanted:
            self.fields['ride_leader_preference'] = forms.BooleanField(
                label="Willing to be a ride leader",
                required=False,
            )

        if requirements.ask_first_time_attendee:
            self.fields['first_time_attendee'] = forms.BooleanField(
                label=f"First time attending {event.program.get_article_display()} {event.program.name} event",
                required=False,
            )

        if requirements.ask_prospective_member:
            self.fields['prospective_member'] = forms.BooleanField(
                label="I am not (yet) a member",
                required=False,
            )

        if requirements.requires_membership:
            self.fields['membership_confirmation'] = forms.BooleanField(
                required=True,
                label="I am a current OBC member",
                error_messages={
                    'required': 'You must confirm that you are a current OBC member to register for this event.'
                }
            )

        self._apply_widget_classes()


class StaffRegistrationForm(EventRegistrationFieldsMixin, forms.Form):
    first_name = forms.CharField(
        max_length=128,
        required=True,
        min_length=2,
    )

    last_name = forms.CharField(
        max_length=128,
        required=True,
        min_length=2,
    )

    email = forms.EmailField(
        max_length=128,
        required=True,
    )

    phone = PhoneNumberField(
        region='CA',
        label="Phone number",
    )

    def __init__(self, *args, **kwargs):
        event: Event = kwargs.pop('event', None)
        registration = kwargs.pop('registration', None)
        super().__init__(*args, **kwargs)

        assert event
        self.event = event

        registration_service = RegistrationService()
        requirements = registration_service.get_event_requirements(event)
        rides = registration_service.get_rides_for_event(event, registration)

        if rides.exists():
            self.fields['ride'] = forms.ModelChoiceField(
                queryset=rides,
                label="Ride",
                required=True,
            )

            self.fields['speed_range_preference'] = forms.ModelChoiceField(
                queryset=SpeedRange.objects.all(),
                label="Speed range preference",
                required=False,
            )

        if requirements.requires_emergency_contact:
            self.fields['emergency_contact_name'] = forms.CharField(
                max_length=128,
                min_length=2,
                label="Emergency contact name",
                required=True,
            )
            self.fields['emergency_contact_phone'] = forms.CharField(
                max_length=128,
                min_length=2,
                label="Emergency contact phone",
                required=True,
                widget=forms.TextInput(attrs={'type': 'tel'}),
            )

        if requirements.ride_leaders_wanted:
            self.fields['ride_leader_preference'] = forms.BooleanField(
                label="Willing to be a ride leader",
                required=False,
            )

        if requirements.ask_first_time_attendee:
            self.fields['first_time_attendee'] = forms.BooleanField(
                label=f"First time attending {event.program.get_article_display()} {event.program.name} event",
                required=False,
            )

        if requirements.ask_prospective_member:
            self.fields['prospective_member'] = forms.BooleanField(
                label="I am not (yet) a member",
                required=False,
            )

        self._apply_widget_classes()


class RegistrationEditForm(EventRegistrationFieldsMixin, forms.Form):
    def __init__(self, *args, **kwargs):
        event: Event = kwargs.pop('event', None)
        registration = kwargs.pop('registration', None)
        super().__init__(*args, **kwargs)

        assert event
        self.event = event

        registration_service = RegistrationService()
        requirements = registration_service.get_event_requirements(event)
        rides = registration_service.get_rides_for_event(event, registration)

        if requirements.requires_emergency_contact:
            self.fields['emergency_contact_name'] = forms.CharField(
                max_length=128,
                min_length=2,
                label="Emergency contact name",
                required=True,
                widget=forms.TextInput(attrs={
                    'autocomplete': 'off'
                })
            )
            self.fields['emergency_contact_phone'] = forms.CharField(
                max_length=128,
                min_length=2,
                label="Emergency contact phone",
                required=True,
                widget=forms.TextInput(attrs={
                    'type': 'tel',
                    'autocomplete': 'off'
                })
            )

        if rides.exists():
            self.fields['ride'] = forms.ModelChoiceField(
                queryset=rides,
                label="Ride",
                required=True
            )

            self.fields['speed_range_preference'] = forms.ModelChoiceField(
                queryset=SpeedRange.objects.all(),
                label="Speed range preference",
                required=False
            )

        if requirements.ride_leaders_wanted:
            self.fields['ride_leader_preference'] = forms.BooleanField(
                label="Willing to be a ride leader",
                required=False,
            )

        if requirements.ask_first_time_attendee:
            self.fields['first_time_attendee'] = forms.BooleanField(
                label=f"First time attending {event.program.get_article_display()} {event.program.name} event",
                required=False,
            )

        if registration is not None and registration_service.is_membership_answer_missing(registration):
            self.fields['prospective_member'] = forms.BooleanField(
                label="I am not (yet) a member",
                required=False,
            )

        self._apply_widget_classes()


class MembershipNumberForm(forms.Form):
    membership_number = forms.CharField(
        max_length=32,
        required=True,
        label="Membership number",
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'e.g. OBC-12345',
        })
    )


class NameVisibilityForm(forms.Form):
    name_visibility = forms.ChoiceField(
        choices=UserProfile.NameVisibility.choices,
        required=True,
        widget=forms.RadioSelect,
    )


class EmailLoginForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={
        'autocomplete': 'email'
    }))
