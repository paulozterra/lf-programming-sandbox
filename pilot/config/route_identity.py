"""CHG-1204 (E0, PR 1): the route's own identity, in one place.

The route's repository, its owner, its bots, its labels, the Train's merge
subject, its required checks and its branch prefixes. Today they are written
by hand in dozens of files (route_identity_inventory.json lists every use,
file by file); later E0 PRs replace those literals with these constants, one
small zone at a time, without changing a byte of behaviour.

No consumer reads this module yet (PR 1 changes nothing). It is plain
standard-library Python with no package import, so a script that runs without
the package installed (sys.path on pilot/ or pilot/config/) can load it.

Security: the route is the fixed value ROUTE_REPO. GITHUB_REPOSITORY (or any
other environment value) never decides alone who the route is: a fork's
workflow sets it to the fork. Guards compare the environment against this
constant (is_route_repository), never the other way round.
"""
from __future__ import annotations

import re

# The route's repository: owner and name (a GitHub login and repository name).
ROUTE_OWNER = "paulozterra"
ROUTE_NAME = "lf-programming-sandbox"
ROUTE_REPO = ROUTE_OWNER + "/" + ROUTE_NAME

# The owner's login, which also approves CHGs ("approved_by"). Today the same
# login as the repository owner; kept apart because they are different roles.
OWNER_LOGIN = "paulozterra"

# Bots whose comments, labels and merges the route trusts.
ACTIONS_BOT = "github-actions[bot]"
TRAIN_BOT = "sandbox-train[bot]"
BOTS = (ACTIONS_BOT, TRAIN_BOT)
# Other spellings GitHub uses for the same Actions bot: `gh pr list --json
# author` gives "app/github-actions", and some listings "github-actions"
# (CHG-0809). Kept apart from ACTIONS_BOT on purpose (owner, CHG-1211): only
# the places that already accepted them read this; a check that trusts
# ACTIONS_BOT alone keeps comparing with ACTIONS_BOT.
ACTIONS_BOT_ALIASES = ("app/github-actions", "github-actions")

# The Train's merge commit subject, and the exact patterns readers match.
MERGE_SUBJECT_TEMPLATE = "Merge PR #{number} via sandbox-train"
MERGE_SUBJECT_PATTERN = r"Merge PR #([1-9][0-9]*) via sandbox-train"
MERGE_SUBJECT = re.compile(MERGE_SUBJECT_PATTERN + r"\Z")


def merge_subject(number: int) -> str:
    """The subject the Train writes for PR ``number`` (sandbox_train.py)."""
    if type(number) is not int or number < 1:
        raise ValueError("ROUTE_MERGE_NUMBER_INVALID")
    return MERGE_SUBJECT_TEMPLATE.format(number=number)


# The route's labels (the repository's own label set, without GitHub's
# defaults), by role.
LABEL_READY = "ready-to-merge"
LABEL_REQUEST = "lf-request"
LABEL_REQUEST_BLOCKED = "lf-request-blocked"
LABEL_REQUEST_DECISION = "lf-request-decision"
LABEL_REQUEST_DUPLICATE = "lf-request-duplicate"
LABEL_FICHA_INCOMPLETE = "ficha-incompleta"
LABEL_LOT_READY = "lf-lot-ready"
LABEL_PROGRAMMER_CLAUDE = "lf-programmer-claude"
LABEL_EXAM_REQUEST = "exam-request"
LABEL_EXAM_RETRY = "exam-retry"
LABEL_EXAMINER_WORKING = "examiner-working"
LABEL_EXAMINER_BLOCKED = "examiner-blocked"
LABEL_AUDIT_REQUEST = "audit-request"
LABEL_UX_REQUEST = "ux-request"
LABEL_UX_WORKING = "ux-working"
LABEL_UX_REVIEW = "ux-review"
LABEL_UX_BLOCKED = "ux-blocked"
LABELS = (
    LABEL_READY, LABEL_REQUEST, LABEL_REQUEST_BLOCKED, LABEL_REQUEST_DECISION,
    LABEL_REQUEST_DUPLICATE, LABEL_FICHA_INCOMPLETE, LABEL_LOT_READY,
    LABEL_PROGRAMMER_CLAUDE, LABEL_EXAM_REQUEST, LABEL_EXAM_RETRY,
    LABEL_EXAMINER_WORKING, LABEL_EXAMINER_BLOCKED, LABEL_AUDIT_REQUEST,
    LABEL_UX_REQUEST, LABEL_UX_WORKING, LABEL_UX_REVIEW, LABEL_UX_BLOCKED,
)

# CHG-1217 (E1-a, owner 27/12/2026): the destination of a request. The owner
# puts one label LABEL_DESTINATION_PREFIX + <destination id> on the request
# issue; the closed list of destinations is DESTINATIONS_FILE. With no such
# label the request is the sandbox's, byte for byte as before E1. These are a
# prefix and a path, not labels of the repository: LABELS does not change.
# E1 has one destination, the sandbox, which takes no label; any label with
# this prefix stops the request (E1-c). Before a real destination is enabled
# (E2), the owner decides whether DESTINATIONS_FILE joins the Train's lock,
# since it will say which repository the route writes to.
LABEL_DESTINATION_PREFIX = "lf-destino-"
DESTINATIONS_FILE = "pilot/config/destinations.json"


def destination_labels(labels) -> list[str]:
    """The names among ``labels`` (names, or GitHub label objects) that carry
    the destination prefix, sorted; [] when there is none (every request today).
    Only the prefix decides: an unknown or malformed suffix is still one."""
    names = []
    for label in labels or ():
        name = label.get("name") if isinstance(label, dict) else label
        if isinstance(name, str) and name.startswith(LABEL_DESTINATION_PREFIX):
            names.append(name)
    return sorted(names)

# Required checks: two lists with their own names (owner's decision (a),
# CHG-1204, 23/12/2026); they are not merged:
# - REQUIRED_PR_CHECKS: the checks a PR needs to merge, as main's branch rule,
#   sandbox_train.REQUIRED and auto_integrate.REQUIRED have them (six);
# - MAIN_CI_GATE_FILE: the jobs the Train requires of main's own CI (twelve:
#   the six plus six more), read from that file, which does not change.
REQUIRED_PR_CHECKS = (
    "backend (Maven verify)",
    "frontend (lint, tipos, build)",
    "estándares (catálogo y checks)",
    "infra local (docker compose)",
    "Worker pilot (offline budget, policy, vendor integrity)",
    "native push policy (offline only)",
)
MAIN_CI_GATE_FILE = "pilot/train_main_ci_gate_v1.json"

# Branch prefixes the route writes (bots) or recognises.
BRANCH_PREFIXES = (
    "lf/native-registration/", "lf/native-integration/", "lf/native-proposal/",
    "lf/native-precheck/", "lf/exam/", "lf/exam-retire/", "lf/generated-t7/",
    "lf/implemented-registry/", "lf/request/", "lf/ux/", "lf/evidence/",
    "lf/chain-complete/", "lf/chain-blocked/", "lf/chain-terminal/",
    "lf/deploy-package/", "lf/chain-programmer/", "exam/", "audit-",
    # CHG-1221 (E2-a): the owner-merged draft that writes a request's
    # destination (pilot/runs/<request>/destination.json). Nothing writes it
    # until E2-e; a remote destination is off until E3/E4.
    "lf/chain-destination/",
    # CHG-1332: the owner-merged draft with the commit CP3.5 built for a lot
    # of another repository (remote_record).
    "lf/chain-lot/",
)

# The route's project (pilot/config/projects; holdouts' project_ref).
PROJECT_REF = "lf_java"


def head_filter(branch: str) -> str:
    """The ``head=`` value of a pulls query for a route branch."""
    if not isinstance(branch, str) or not branch or ":" in branch:
        raise ValueError("ROUTE_BRANCH_INVALID")
    return ROUTE_OWNER + ":" + branch


def is_route_repository(value) -> bool:
    """True only for the fixed route repository. A value from the environment
    (GITHUB_REPOSITORY) is compared against ROUTE_REPO, never trusted alone."""
    return isinstance(value, str) and value == ROUTE_REPO
