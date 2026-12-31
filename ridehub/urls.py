from allauth.socialaccount.views import login_cancelled, login_error
from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.urls import path, include
from django.views.generic import RedirectView
from markdownx.views import ImageUploadView, MarkdownifyView

from web.views.admin_login import admin_login

urlpatterns = [
    path('admin/login/', admin_login),
    path('admin/', admin.site.urls),
    path('accounts/login/', RedirectView.as_view(pattern_name='login_form'), name='account_login'),
    path('accounts/inactive/', login_error, name='account_inactive'),
    path('accounts/3rdparty/login/cancelled/', login_cancelled, name='socialaccount_login_cancelled'),
    path('accounts/3rdparty/login/error/', login_error, name='socialaccount_login_error'),
    path('accounts/3rdparty/signup/', login_error, name='socialaccount_signup'),
    path('accounts/', include('allauth.socialaccount.providers.microsoft.urls')),
    path('markdownx/upload/', staff_member_required(ImageUploadView.as_view()), name='markdownx_upload'),
    path('markdownx/markdownify/', staff_member_required(MarkdownifyView.as_view()), name='markdownx_markdownify'),
    path('', include('agents.urls')),
    path('', include('web.urls')),
]
