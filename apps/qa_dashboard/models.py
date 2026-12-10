from django.db import models


class TestRun(models.Model):
    """One execution of the automated test pipeline (local, CI or uploaded via API)."""

    __test__ = False  # not a pytest test class

    class Status(models.TextChoices):
        PASSED = "PASSED", "Passed"
        FAILED = "FAILED", "Failed"
        NO_RESULTS = "NO_RESULTS", "No results"

    class Source(models.TextChoices):
        LOCAL = "LOCAL", "Local run"
        CI = "CI", "GitHub Actions"
        API = "API", "Uploaded via API"

    source = models.CharField(max_length=8, choices=Source.choices, default=Source.LOCAL)
    status = models.CharField(max_length=12, choices=Status.choices, db_index=True)
    repository = models.CharField(max_length=255, blank=True)
    branch = models.CharField(max_length=255, blank=True)
    commit_sha = models.CharField(max_length=64, blank=True)
    author = models.CharField(max_length=255, blank=True)
    workflow_url = models.URLField(max_length=500, blank=True)
    event = models.CharField(max_length=50, blank=True)
    total = models.PositiveIntegerField(default=0)
    passed = models.PositiveIntegerField(default=0)
    failed = models.PositiveIntegerField(default=0)
    errors = models.PositiveIntegerField(default=0)
    skipped = models.PositiveIntegerField(default=0)
    duration_seconds = models.FloatField(default=0)
    coverage_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    stage_results = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"Run {self.pk} {self.status} ({self.passed}/{self.total})"

    @property
    def pass_rate(self) -> float:
        return round(self.passed / self.total * 100, 2) if self.total else 0.0


class TestCaseRecord(models.Model):
    __test__ = False  # not a pytest test class

    run = models.ForeignKey(TestRun, on_delete=models.CASCADE, related_name="cases")
    nodeid = models.CharField(max_length=500)
    name = models.CharField(max_length=255)
    module = models.CharField(max_length=100, db_index=True)
    status = models.CharField(max_length=10, db_index=True)
    duration_seconds = models.FloatField(default=0)
    message = models.TextField(blank=True)

    class Meta:
        ordering = ["module", "nodeid"]

    def __str__(self) -> str:
        return f"{self.nodeid} {self.status}"
