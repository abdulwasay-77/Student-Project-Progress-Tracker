"""
Function-based views for the Student Project Progress Tracker.
"""

from datetime import timedelta

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import github_api, services
from .forms import ProjectForm, StudentForm
from .github_api import GitHubAPIError
from .models import Checkpoint, Membership, Project, Student


def dashboard(request):
    """Show project summary stats, priority stalled alert, due-soon checkpoints, and all projects."""
    projects = list(
        Project.objects.prefetch_related('memberships__student', 'checkpoints').all()
    )
    today = timezone.localdate()
    due_soon_limit = today + timedelta(days=3)

    project_rows = []
    stalled_projects = []
    due_soon_checkpoints = []
    api_warning = None

    for project in projects:
        is_active = project.status == Project.STATUS_ACTIVE
        days_left = services.days_until_deadline(project.deadline)
        overdue_days = abs(days_left) if days_left < 0 else 0

        try:
            commits = github_api.get_commits(project.repo_full_name)
        except GitHubAPIError as exc:
            # Show a single warning at the top and never change any database status
            if api_warning is None:
                api_warning = f'GitHub data could not be loaded for one or more projects: {exc}'

            members = list(project.memberships.all())
            members.sort(key=lambda m: (0 if m.role == 'leader' else 1, m.student.name.lower()))

            project_rows.append({
                'project': project,
                'github_available': False,
                'days_left': days_left,
                'overdue_days': overdue_days,
                'recent_commits_count': None,
                'last_commit_date': None,
                'is_stalled': False,
                'member_shares': [
                    {
                        'student': m.student,
                        'role': m.role,
                        'role_display': m.get_role_display(),
                        'count': None,
                        'percent': None,
                    }
                    for m in members
                ],
            })

            # Still surface upcoming unpassed checkpoints from the database without altering them
            if is_active:
                for cp in project.checkpoints.all():
                    if today <= cp.due_date <= due_soon_limit and not cp.is_passed:
                        due_soon_checkpoints.append({
                            'project': project,
                            'checkpoint': cp,
                            'count': None,
                            'days_until': (cp.due_date - today).days,
                        })
            continue

        # Refresh checkpoint statuses before building the due-soon list
        checkpoint_rows = services.evaluate_checkpoints(project, commits)
        shares = services.contribution_shares(project, commits)
        recent_count = services.commits_last_7_days(commits)
        latest_commit = services.last_commit_date(commits)
        stalled = is_active and services.is_stalled(commits)

        row = {
            'project': project,
            'github_available': True,
            'days_left': days_left,
            'overdue_days': overdue_days,
            'recent_commits_count': recent_count,
            'last_commit_date': latest_commit,
            'is_stalled': stalled,
            'member_shares': shares['members'],
        }
        project_rows.append(row)

        if stalled:
            stalled_projects.append(row)

        if is_active:
            for cp_row in checkpoint_rows:
                cp = cp_row['checkpoint']
                if today <= cp.due_date <= due_soon_limit and not cp.is_passed:
                    due_soon_checkpoints.append({
                        'project': project,
                        'checkpoint': cp,
                        'count': cp_row['count'],
                        'days_until': (cp.due_date - today).days,
                    })

    # Stalled active projects sorted by nearest deadline
    stalled_projects.sort(key=lambda r: (r['project'].deadline, r['project'].title.lower()))
    due_soon_checkpoints.sort(key=lambda item: (item['checkpoint'].due_date, item['project'].title.lower()))
    check_first = stalled_projects[0] if stalled_projects else None

    context = {
        'active_nav': 'dashboard',
        'total_projects': len(projects),
        'active_count': sum(1 for p in projects if p.status == Project.STATUS_ACTIVE),
        'stalled_count': len(stalled_projects),
        'due_soon_count': len(due_soon_checkpoints),
        'check_first': check_first,
        'stalled_projects': stalled_projects,
        'due_soon_checkpoints': due_soon_checkpoints,
        'project_rows': project_rows,
        'api_warning': api_warning,
    }
    return render(request, 'tracker/dashboard.html', context)


def students(request):
    """List all students with their active project and handle adding new students."""
    if request.method == 'POST':
        form = StudentForm(request.POST)
        if form.is_valid():
            student = form.save()
            messages.success(request, f'Student "{student.name}" has been added.')
            return redirect('students')
    else:
        form = StudentForm()

    active_memberships = (
        Membership.objects
        .select_related('project')
        .filter(project__status=Project.STATUS_ACTIVE)
    )
    active_project_map = {m.student_id: m.project for m in active_memberships}

    student_rows = [
        {
            'student': student,
            'active_project': active_project_map.get(student.id),
        }
        for student in Student.objects.all()
    ]

    context = {
        'active_nav': 'students',
        'form': form,
        'student_rows': student_rows,
    }
    return render(request, 'tracker/students.html', context)


def project_create(request):
    """Create a new project with team members and checkpoints in a single transaction."""
    student_count = Student.objects.count()

    if request.method == 'POST':
        form = ProjectForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                project = form.save(commit=False)
                project.status = Project.STATUS_ACTIVE
                project.save()

                for student, role in form.cleaned_data['parsed_members']:
                    Membership.objects.create(
                        project=project,
                        student=student,
                        role=role,
                    )

                for due_date, min_commits in form.cleaned_data['parsed_checkpoints']:
                    Checkpoint.objects.create(
                        project=project,
                        due_date=due_date,
                        min_commits_required=min_commits,
                    )

            messages.success(request, f'Project "{project.title}" created successfully.')
            return redirect('project_detail', project_id=project.id)
    else:
        form = ProjectForm()

    context = {
        'active_nav': 'project_create',
        'form': form,
        'student_count': student_count,
    }
    return render(request, 'tracker/project_form.html', context)


def project_detail(request, project_id):
    """Show full GitHub activity, contribution shares, checkpoints, and submission readiness."""
    project = get_object_or_404(
        Project.objects.prefetch_related('memberships__student', 'checkpoints'),
        pk=project_id,
    )
    today = timezone.localdate()
    days_left = services.days_until_deadline(project.deadline)
    overdue_days = abs(days_left) if days_left < 0 else 0

    try:
        commits = github_api.get_commits(project.repo_full_name)
    except GitHubAPIError as exc:
        # Show DB data cleanly and never alter Project.status or Checkpoint.is_passed
        memberships = list(project.memberships.all())
        memberships.sort(key=lambda m: (0 if m.role == 'leader' else 1, m.student.name.lower()))

        member_rows = [
            {
                'student': m.student,
                'role': m.role,
                'role_display': m.get_role_display(),
                'count': None,
                'percent': None,
                'is_zero': False,
                'is_over_limit': False,
            }
            for m in memberships
        ]

        checkpoint_rows = []
        for cp in project.checkpoints.all():
            if cp.is_passed:
                status = 'Passed'
            elif cp.due_date >= today:
                status = 'Pending'
            else:
                status = 'Failed'
            checkpoint_rows.append({
                'checkpoint': cp,
                'count': None,
                'status': status,
                'status_key': status.lower(),
            })

        context = {
            'active_nav': 'dashboard',
            'project': project,
            'github_available': False,
            'api_error': str(exc),
            'days_left': days_left,
            'overdue_days': overdue_days,
            'fetched_at': None,
            'total_commits': None,
            'recent_commits_count': None,
            'last_commit_date': None,
            'is_stalled': False,
            'member_rows': member_rows,
            'unmatched_count': None,
            'unmatched_percent': None,
            'checkpoint_rows': checkpoint_rows,
            'checklist': None,
            'can_submit': False,
            'recent_commits': [],
        }
        return render(request, 'tracker/project_detail.html', context)

    fetched_at = github_api.get_fetched_at(project.repo_full_name)
    total_commits = len(commits)
    recent_commits_count = services.commits_last_7_days(commits)
    latest_commit = services.last_commit_date(commits)
    stalled = (project.status == Project.STATUS_ACTIVE) and services.is_stalled(commits)
    shares = services.contribution_shares(project, commits)
    checkpoint_rows = services.evaluate_checkpoints(project, commits)
    can_submit, _, checklist = services.check_submission(project, commits)

    context = {
        'active_nav': 'dashboard',
        'project': project,
        'github_available': True,
        'api_error': None,
        'days_left': days_left,
        'overdue_days': overdue_days,
        'fetched_at': fetched_at,
        'total_commits': total_commits,
        'recent_commits_count': recent_commits_count,
        'last_commit_date': latest_commit,
        'is_stalled': stalled,
        'member_rows': shares['members'],
        'unmatched_count': shares['unmatched_count'],
        'unmatched_percent': shares['unmatched_percent'],
        'checkpoint_rows': checkpoint_rows,
        'checklist': checklist,
        'can_submit': can_submit,
        'recent_commits': commits[:10],
    }
    return render(request, 'tracker/project_detail.html', context)


@require_POST
def project_submit(request, project_id):
    """Validate submission rules against GitHub commits and mark project Submitted or Late."""
    project = get_object_or_404(Project, pk=project_id)

    if project.status != Project.STATUS_ACTIVE:
        messages.error(
            request,
            f'Project "{project.title}" is already marked as {project.get_status_display()} and cannot be submitted again.',
        )
        return redirect('project_detail', project_id=project.id)

    try:
        commits = github_api.get_commits(project.repo_full_name)
    except GitHubAPIError as exc:
        messages.error(
            request,
            f'Could not verify repository commits from GitHub: {exc} Project status was not changed.',
        )
        return redirect('project_detail', project_id=project.id)

    ok, errors, _ = services.check_submission(project, commits)
    if not ok:
        for err in errors:
            messages.error(request, err)
        return redirect('project_detail', project_id=project.id)

    # Update checkpoint statuses while we have valid commit data
    services.evaluate_checkpoints(project, commits)

    if services.is_submission_late(project, commits):
        project.status = Project.STATUS_LATE
        project.save(update_fields=['status'])
        messages.warning(
            request,
            f'Project "{project.title}" was marked as Late because its latest commit is after the deadline ({project.deadline}).',
        )
    else:
        project.status = Project.STATUS_SUBMITTED
        project.save(update_fields=['status'])
        messages.success(
            request,
            f'Project "{project.title}" has been marked as Submitted.',
        )

    return redirect('project_detail', project_id=project.id)


@require_POST
def project_refresh(request, project_id):
    """Clear the cached GitHub data for this project and reload its detail page."""
    project = get_object_or_404(Project, pk=project_id)
    github_api.clear_repo_cache(project.repo_full_name)
    messages.info(
        request,
        f'GitHub cache cleared for {project.repo_full_name}. Fresh data has been loaded.',
    )
    return redirect('project_detail', project_id=project.id)
