"""
Business rules for project progress tracking, checkpoint evaluation,
contribution shares, and submission eligibility.
"""

from datetime import datetime, time, timedelta

from django.utils import timezone

MIN_SUBMISSION_COMMITS = 10
MAX_MEMBER_SHARE_PERCENT = 80
STALLED_DAYS = 7


def end_of_day(d):
    """
    Return an aware datetime for date `d` at 23:59:59 in the current
    Django time zone (Asia/Karachi).
    """
    naive_end = datetime.combine(d, time(23, 59, 59))
    return timezone.make_aware(naive_end, timezone.get_current_timezone())


def days_until_deadline(deadline_date):
    """Return signed number of days from today (local date) until deadline_date."""
    return (deadline_date - timezone.localdate()).days


def commits_last_7_days(commits):
    """Count commits whose author date is within the last 7 days."""
    cutoff = timezone.now() - timedelta(days=STALLED_DAYS)
    return sum(
        1 for c in commits
        if c.get('date') is not None and c['date'] >= cutoff
    )


def last_commit_date(commits):
    """Return the newest commit datetime, or None if there are no dated commits."""
    dates = [c['date'] for c in commits if c.get('date') is not None]
    return max(dates) if dates else None


def is_stalled(commits):
    """Return True if there have been no commits in the last 7 days (empty repo counts)."""
    return commits_last_7_days(commits) == 0


def contribution_shares(project, commits):
    """
    Calculate per-member commit counts and percentage shares against ALL
    fetched commits (including null-author and non-member commits).

    Returns a dict with:
        - members: list of dicts (student, role, role_display, count, percent,
          is_zero, is_over_limit)
        - unmatched_count: commits not matching any team member's GitHub username
        - unmatched_percent: percentage of unmatched commits
        - total: total fetched commits
    """
    total = len(commits)

    # Order leader first, then alphabetically by student name
    memberships = list(
        project.memberships.select_related('student').all()
    )
    memberships.sort(key=lambda m: (0 if m.role == 'leader' else 1, m.student.name.lower()))

    member_rows = []
    matched_total = 0

    for membership in memberships:
        username_lower = membership.student.github_username.strip().lower()
        count = sum(1 for c in commits if c.get('login') == username_lower)
        matched_total += count
        percent = round(count / total * 100, 1) if total > 0 else 0
        # Exact integer comparison so exactly 80% is allowed and >80% is flagged
        is_over_limit = total > 0 and (count * 100 > total * MAX_MEMBER_SHARE_PERCENT)

        member_rows.append({
            'student': membership.student,
            'role': membership.role,
            'role_display': membership.get_role_display(),
            'count': count,
            'percent': percent,
            'is_zero': count == 0,
            'is_over_limit': is_over_limit,
        })

    unmatched_count = total - matched_total
    unmatched_percent = round(unmatched_count / total * 100, 1) if total > 0 else 0

    return {
        'members': member_rows,
        'unmatched_count': unmatched_count,
        'unmatched_percent': unmatched_percent,
        'total': total,
    }


def evaluate_checkpoints(project, commits):
    """
    Evaluate every checkpoint of `project` in due_date order and persist
    `is_passed` only when its value changes.

    Window for each checkpoint:
        - First checkpoint: commit date <= end_of_day(due_date)
        - Subsequent checkpoints: prev_end < commit date <= end_of_day(due_date)

    Returns a list of dicts: checkpoint, count, status ('Passed'|'Pending'|'Failed').
    """
    checkpoints = list(project.checkpoints.all().order_by('due_date', 'id'))
    today = timezone.localdate()
    rows = []
    prev_end = None

    for cp in checkpoints:
        window_end = end_of_day(cp.due_date)

        if prev_end is None:
            count = sum(
                1 for c in commits
                if c.get('date') is not None and c['date'] <= window_end
            )
        else:
            count = sum(
                1 for c in commits
                if c.get('date') is not None and prev_end < c['date'] <= window_end
            )

        passed = count >= cp.min_commits_required

        if passed:
            status = 'Passed'
        elif cp.due_date >= today:
            status = 'Pending'
        else:
            status = 'Failed'

        if cp.is_passed != passed:
            cp.is_passed = passed
            cp.save(update_fields=['is_passed'])

        rows.append({
            'checkpoint': cp,
            'count': count,
            'status': status,
            'status_key': status.lower(),
        })
        prev_end = window_end

    return rows


def is_submission_late(project, commits):
    """Return True if the newest commit is after end_of_day(project.deadline)."""
    latest = last_commit_date(commits)
    if latest is None:
        return False
    return latest > end_of_day(project.deadline)


def check_submission(project, commits):
    """
    Validate whether a project meets all submission requirements.

    Mandatory rules:
        1. Repository has at least 10 commits.
        2. Every team member has at least 1 commit.
        3. No single member has more than 80% of total commits (80% is allowed).

    Returns:
        tuple[bool, list[str], list[dict]]: (ok, errors, checklist)
    """
    shares = contribution_shares(project, commits)
    total = shares['total']
    members = shares['members']
    errors = []

    # Rule 1: At least 10 total commits
    has_min_commits = total >= MIN_SUBMISSION_COMMITS
    if not has_min_commits:
        errors.append(
            f'Repository has {total} commit(s); at least {MIN_SUBMISSION_COMMITS} commits are required.'
        )

    # Rule 2: Every member has at least 1 commit
    zero_members = [m for m in members if m['is_zero']]
    all_members_active = len(zero_members) == 0 and len(members) > 0
    if zero_members:
        names = ', '.join(
            f"{m['student'].name} (@{m['student'].github_username})"
            for m in zero_members
        )
        errors.append(
            f'Every team member must have at least 1 commit. Members with 0 commits: {names}.'
        )
    elif not members:
        errors.append('Project has no registered team members.')

    # Rule 3: No single member over 80% of total commits
    over_limit_members = [m for m in members if m['is_over_limit']]
    balanced_shares = len(over_limit_members) == 0
    if over_limit_members:
        over_text = ', '.join(
            f"{m['student'].name} ({m['percent']}%)"
            for m in over_limit_members
        )
        errors.append(
            f'No single member may exceed {MAX_MEMBER_SHARE_PERCENT}% of commits. Over limit: {over_text}.'
        )

    # Informational check: whether last commit is on/before deadline (decides Submitted vs Late)
    latest = last_commit_date(commits)
    if latest is None:
        on_time = False
        deadline_detail = 'No commits found yet.'
    elif latest <= end_of_day(project.deadline):
        on_time = True
        deadline_detail = 'Last commit is on or before the deadline (marks as Submitted).'
    else:
        on_time = False
        deadline_detail = 'Last commit is after the deadline (will be marked as Late).'

    checklist = [
        {
            'label': f'At least {MIN_SUBMISSION_COMMITS} commits',
            'passed': has_min_commits,
            'detail': f'{total} commit(s) fetched.',
            'informational': False,
        },
        {
            'label': 'Every member has at least 1 commit',
            'passed': all_members_active,
            'detail': (
                'All team members have contributed.'
                if all_members_active
                else f'{len(zero_members)} member(s) have 0 commits.'
            ),
            'informational': False,
        },
        {
            'label': f'No single member exceeds {MAX_MEMBER_SHARE_PERCENT}% share',
            'passed': balanced_shares,
            'detail': (
                'Work distribution is within the 80% limit.'
                if balanced_shares
                else ', '.join(f"{m['student'].name} ({m['percent']}%)" for m in over_limit_members)
            ),
            'informational': False,
        },
        {
            'label': 'Last commit on or before deadline (info)',
            'passed': on_time,
            'detail': deadline_detail,
            'informational': True,
        },
    ]

    ok = len(errors) == 0
    return ok, errors, checklist
