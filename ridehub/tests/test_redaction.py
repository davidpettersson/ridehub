from django.test import TestCase

from ridehub.redaction import redact


class RedactTests(TestCase):
    def test_redacts_email_addresses(self):
        # Arrange
        addresses = ['rider@example.com', "o'neil+club@mail.example.co.uk", 'RIDER@EXAMPLE.COM', 'rider%40example.com']

        # Act
        redacted = [redact(f'<{address}>') for address in addresses]

        # Assert
        self.assertEqual(redacted, ['<[email]>'] * len(addresses))

    def test_redacts_failing_database_rows(self):
        # Arrange
        message = 'null value in column "x"\nDETAIL:  Failing row contains (1, Jane (JD) Doe, 6135550100, null).'

        # Act
        redacted = redact(message)

        # Assert
        self.assertNotIn('Jane', redacted)
        self.assertNotIn('6135550100', redacted)
        self.assertIn('null value in column "x"', redacted)

    def test_redacts_nested_values(self):
        # Arrange
        value = {'a': ['rider@example.com', {'b': ('rider@example.com', 1, None)}]}

        # Act
        redacted = redact(value)

        # Assert
        self.assertEqual(redacted, {'a': ['[email]', {'b': ('[email]', 1, None)}]})

    def test_redacts_sensitive_query_parameters(self):
        # Arrange
        lines = {
            '"GET /login/auth/?sesame=AAAA-b_c HTTP/1.1" 302': '"GET /login/auth/?sesame=[Filtered] HTTP/1.1" 302',
            '/registrations/verify?token=12:1abc:x-Y_z': '/registrations/verify?token=[Filtered]',
            '/events/1/registrations/manage?ride=2&search=Jane%20Doe&page=3':
                '/events/1/registrations/manage?ride=2&search=[Filtered]&page=3',
            '/accounts/microsoft/login/callback/?code=0.AX&state=xyz':
                '/accounts/microsoft/login/callback/?code=[Filtered]&state=[Filtered]',
            'sesame=AAAA': 'sesame=[Filtered]',
        }

        # Act
        redacted = [redact(line) for line in lines]

        # Assert
        self.assertEqual(redacted, list(lines.values()))

    def test_keeps_other_query_parameters(self):
        # Arrange
        text = '"GET /calendar?program=2&postcode=K1A&date=2026-12 HTTP/1.1" 200'

        # Act
        redacted = redact(text)

        # Assert
        self.assertEqual(redacted, text)

    def test_leaves_other_text_unchanged(self):
        # Arrange
        text = 'User 12 withdrew registration 5 @ 10:30'

        # Act
        redacted = redact(text)

        # Assert
        self.assertEqual(redacted, text)
