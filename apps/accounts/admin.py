from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from apps.accounts.models import DoctorLeave, DoctorProfile, DoctorSchedule, User


@admin.register(User)
class HISUserAdmin(UserAdmin):
    list_display = ["username", "first_name", "last_name", "role", "is_active"]
    list_filter = ["role", "is_active"]
    fieldsets = (*UserAdmin.fieldsets, ("Hospital", {"fields": ("role", "phone")}))


class DoctorScheduleInline(admin.TabularInline):
    model = DoctorSchedule
    extra = 0


@admin.register(DoctorProfile)
class DoctorProfileAdmin(admin.ModelAdmin):
    list_display = [
        "doctor_code",
        "user",
        "specialization",
        "department",
        "is_accepting_appointments",
    ]
    inlines = [DoctorScheduleInline]
    readonly_fields = ["doctor_code"]


admin.site.register(DoctorLeave)
