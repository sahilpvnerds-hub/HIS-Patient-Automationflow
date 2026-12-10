from datetime import date

# All tests run with the clock frozen at Monday 2030-01-07 08:00 UTC (see conftest.py),
# so date-dependent business rules are deterministic.
FROZEN_NOW = "2030-01-07 08:00:00"
TODAY = date(2030, 1, 7)
TOMORROW = date(2030, 1, 8)
SUNDAY = date(2030, 1, 13)
