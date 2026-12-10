"""Framework-independent QA tooling: test report parsing, summaries and email alerts.

Deliberately free of Django imports so that CI can still report and alert when the
Django project itself fails to import or configure.
"""

PROJECT_NAME = "HIS Patient Flow"
