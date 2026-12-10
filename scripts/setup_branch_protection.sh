#!/usr/bin/env bash
# Protect the default branch so that nothing merges unless CI passes and a human reviews it.
#
#   ./scripts/setup_branch_protection.sh owner/repo [branch]
#
# Requires the GitHub CLI authenticated as a repository admin (`gh auth login`).
# Review before running: this changes repository settings.
set -euo pipefail

REPO="${1:?usage: $0 owner/repo [branch]}"
BRANCH="${2:-main}"

# Job names from .github/workflows/django-ci.yml - these become required status checks.
read -r -d '' PAYLOAD <<'JSON' || true
{
  "required_status_checks": {
    "strict": true,
    "contexts": [
      "Code quality & Django checks",
      "Automated tests (PostgreSQL)",
      "Docker image build"
    ]
  },
  "enforce_admins": true,
  "required_pull_request_reviews": {
    "required_approving_review_count": 1,
    "dismiss_stale_reviews": true,
    "require_code_owner_reviews": false
  },
  "restrictions": null,
  "required_linear_history": true,
  "allow_force_pushes": false,
  "allow_deletions": false,
  "required_conversation_resolution": true
}
JSON

echo "Applying branch protection to ${REPO}@${BRANCH} ..."
printf '%s' "$PAYLOAD" | gh api --method PUT \
  -H "Accept: application/vnd.github+json" \
  "repos/${REPO}/branches/${BRANCH}/protection" --input - >/dev/null
echo "Done. Required checks:"
gh api "repos/${REPO}/branches/${BRANCH}/protection/required_status_checks" --jq '.contexts[]'
