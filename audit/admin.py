from django.contrib import admin

from .models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'actor', 'action', 'target_repr', 'viewed_as', 'viewed_data')
    list_filter = ('action', 'target_content_type', 'created_at')
    search_fields = ('actor__username', 'actor__email', 'target_repr')
    date_hierarchy = 'created_at'

    @admin.display(description='Viewed as')
    def viewed_as(self, obj):
        return ', '.join(role.replace('_', ' ') for role in obj.details.get('roles', []))

    @admin.display(description='Data viewed')
    def viewed_data(self, obj):
        if 'registration_ids' not in obj.details:
            return ''
        count = len(obj.details['registration_ids'])
        fields = ', '.join(field.replace('_', ' ') for field in obj.details.get('fields', []))
        return f"{fields} ({count} registration{'' if count == 1 else 's'})"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
