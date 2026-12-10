from django.contrib import admin

from apps.qa_dashboard.models import TestCaseRecord, TestRun


class TestCaseRecordInline(admin.TabularInline):
    model = TestCaseRecord
    extra = 0
    can_delete = False


@admin.register(TestRun)
class TestRunAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "created_at",
        "source",
        "status",
        "branch",
        "passed",
        "failed",
        "coverage_percent",
    ]
    list_filter = ["status", "source"]
    inlines = [TestCaseRecordInline]
