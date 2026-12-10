## Summary
<!-- What does this change and why? -->

## Modules affected
- [ ] Patients  - [ ] Appointments  - [ ] Check-in/Queue  - [ ] Consultations
- [ ] Prescriptions  - [ ] Laboratory  - [ ] Billing  - [ ] Discharge  - [ ] Workflow  - [ ] QA/CI

## Checklist
- [ ] Tests added/updated for the change (API + workflow where relevant)
- [ ] `python scripts/run_qa.py` passes locally
- [ ] Migrations included and reviewed (`makemigrations --check` is clean)
- [ ] Only fictitious data in tests, fixtures and examples - no real patient information
- [ ] No secrets, passwords, tokens or SMTP credentials in code, logs or this PR
- [ ] API docs (Swagger) / README updated if endpoints changed

> Merging requires all CI checks to pass and an approving human review. CI never deploys.
