"""
Automated tests covering models, GitHub API caching/error handling,
business rules, form validation, and views.
"""

from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from . import github_api, services
from .forms import ProjectForm, StudentForm
from .github_api import GitHubAPIError
from .models import Checkpoint, Membership, Project, Student


def make_commit(login, days_ago=1, message='Commit message', sha='abcdef1234567'):
    return {
        'sha': sha,
        'date': timezone.now() - timedelta(days=days_ago),
        'message': message,
        'login': login,
    }


def mock_response(status_code=200, json_data=None, headers=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.json.return_value = json_data if json_data is not None else {}
    return resp


class StudentAndProjectFormTests(TestCase):
    def setUp(self):
        cache.clear()
        self.today = timezone.localdate()
        self.s1 = Student.objects.create(name='Ali Raza', roll_no='UW-24-CS-001', github_username='aliraza')
        self.s2 = Student.objects.create(name='Bilal Khan', roll_no='UW-24-CS-002', github_username='bilalkhan')
        self.s3 = Student.objects.create(name='Sara Ahmed', roll_no='UW-24-CS-003', github_username='saraahmed')
        self.s4 = Student.objects.create(name='Hina Tariq', roll_no='UW-24-CS-004', github_username='hinatariq')

    def _valid_project_data(self, **overrides):
        data = {
            'title': 'Library System',
            'repo_full_name': 'https://github.com/octocat/Hello-World.git',
            'deadline': (self.today + timedelta(days=20)).isoformat(),
            'member_1': self.s1.id,
            'role_1': Membership.ROLE_LEADER,
            'member_2': self.s2.id,
            'role_2': Membership.ROLE_MEMBER,
            'member_3': '',
            'role_3': Membership.ROLE_MEMBER,
            'checkpoint_1_date': (self.today + timedelta(days=5)).isoformat(),
            'checkpoint_1_min': 3,
            'checkpoint_2_date': (self.today + timedelta(days=12)).isoformat(),
            'checkpoint_2_min': 6,
            'checkpoint_3_date': '',
            'checkpoint_3_min': '',
        }
        data.update(overrides)
        return data

    def test_student_form_strips_at_and_enforces_case_insensitive_uniqueness(self):
        form = StudentForm(data={
            'name': '  Zain Malik  ',
            'roll_no': 'UW-24-CS-099',
            'github_username': '  @zain-malik  ',
        })
        self.assertTrue(form.is_valid(), form.errors)
        student = form.save()
        self.assertEqual(student.github_username, 'zain-malik')

        # Case-insensitive duplicate GitHub username rejected
        dup = StudentForm(data={
            'name': 'Another Zain',
            'roll_no': 'UW-24-CS-100',
            'github_username': '@ZAIN-MALIK',
        })
        self.assertFalse(dup.is_valid())
        self.assertIn('github_username', dup.errors)

        # Invalid GitHub username format rejected
        bad = StudentForm(data={
            'name': 'Bad User',
            'roll_no': 'UW-24-CS-101',
            'github_username': '-bad--user-',
        })
        self.assertFalse(bad.is_valid())
        self.assertIn('github_username', bad.errors)

    @patch('tracker.forms.check_repo_public', return_value=(True, ''))
    def test_project_form_accepts_valid_data_and_normalizes_url(self, mock_check):
        form = ProjectForm(data=self._valid_project_data())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['repo_full_name'], 'octocat/Hello-World')
        mock_check.assert_called_once_with('octocat/Hello-World')

    @patch('tracker.forms.check_repo_public')
    def test_project_form_rejects_one_member_duplicate_member_zero_or_two_leaders(self, mock_check):
        # 1 member only
        f1 = ProjectForm(data=self._valid_project_data(member_2=''))
        self.assertFalse(f1.is_valid())
        self.assertIn('member_2', f1.errors)

        # Duplicate member
        f2 = ProjectForm(data=self._valid_project_data(member_2=self.s1.id))
        self.assertFalse(f2.is_valid())
        self.assertIn('member_2', f2.errors)

        # Zero leaders
        f3 = ProjectForm(data=self._valid_project_data(role_1=Membership.ROLE_MEMBER, role_2=Membership.ROLE_MEMBER))
        self.assertFalse(f3.is_valid())
        self.assertIn('role_1', f3.errors)

        # Two leaders
        f4 = ProjectForm(data=self._valid_project_data(role_1=Membership.ROLE_LEADER, role_2=Membership.ROLE_LEADER))
        self.assertFalse(f4.is_valid())
        self.assertIn('role_2', f4.errors)

        # GitHub API must NOT be called when checks 1-4 fail
        mock_check.assert_not_called()

    @patch('tracker.forms.check_repo_public', return_value=(True, ''))
    def test_project_form_rejects_double_booked_active_student_but_allows_submitted(self, mock_check):
        active_proj = Project.objects.create(
            title='Active App',
            repo_full_name='team/active-app',
            deadline=self.today + timedelta(days=15),
            status=Project.STATUS_ACTIVE,
        )
        Membership.objects.create(project=active_proj, student=self.s1, role=Membership.ROLE_LEADER)

        f_blocked = ProjectForm(data=self._valid_project_data())
        self.assertFalse(f_blocked.is_valid())
        self.assertIn('member_1', f_blocked.errors)
        self.assertIn('Active App', f_blocked.errors['member_1'][0])
        mock_check.assert_not_called()

        # Once marked submitted, student is free to join a new project
        active_proj.status = Project.STATUS_SUBMITTED
        active_proj.save()
        f_allowed = ProjectForm(data=self._valid_project_data())
        self.assertTrue(f_allowed.is_valid(), f_allowed.errors)

    @patch('tracker.forms.check_repo_public')
    def test_project_form_rejects_duplicate_repo_case_insensitive(self, mock_check):
        Project.objects.create(
            title='Existing',
            repo_full_name='octocat/Hello-World',
            deadline=self.today + timedelta(days=15),
        )
        form = ProjectForm(data=self._valid_project_data(repo_full_name='OCTOCAT/hello-world'))
        self.assertFalse(form.is_valid())
        self.assertIn('repo_full_name', form.errors)
        mock_check.assert_not_called()

    @patch('tracker.forms.check_repo_public')
    def test_project_form_rejects_bad_dates_and_unordered_or_partial_checkpoints(self, mock_check):
        # Past deadline
        f_past = ProjectForm(data=self._valid_project_data(
            deadline=(self.today - timedelta(days=1)).isoformat(),
            checkpoint_1_date=(self.today - timedelta(days=2)).isoformat(),
            checkpoint_2_date='',
            checkpoint_2_min='',
        ))
        self.assertFalse(f_past.is_valid())
        self.assertIn('deadline', f_past.errors)

        # Checkpoint on deadline
        deadline_str = (self.today + timedelta(days=10)).isoformat()
        f_on_deadline = ProjectForm(data=self._valid_project_data(
            deadline=deadline_str,
            checkpoint_1_date=deadline_str,
            checkpoint_2_date='',
            checkpoint_2_min='',
        ))
        self.assertFalse(f_on_deadline.is_valid())
        self.assertIn('checkpoint_1_date', f_on_deadline.errors)

        # Checkpoints out of order
        f_order = ProjectForm(data=self._valid_project_data(
            checkpoint_1_date=(self.today + timedelta(days=10)).isoformat(),
            checkpoint_2_date=(self.today + timedelta(days=8)).isoformat(),
        ))
        self.assertFalse(f_order.is_valid())
        self.assertIn('checkpoint_2_date', f_order.errors)

        # Partially filled optional checkpoint
        f_partial = ProjectForm(data=self._valid_project_data(
            checkpoint_2_date=(self.today + timedelta(days=12)).isoformat(),
            checkpoint_2_min='',
        ))
        self.assertFalse(f_partial.is_valid())
        self.assertIn('checkpoint_2_min', f_partial.errors)

        mock_check.assert_not_called()

    @patch('tracker.forms.check_repo_public', return_value=(False, 'Repository is private. Only public repositories are allowed.'))
    def test_project_form_rejects_private_or_missing_repo(self, mock_check):
        form = ProjectForm(data=self._valid_project_data())
        self.assertFalse(form.is_valid())
        self.assertIn('repo_full_name', form.errors)

    @patch('tracker.forms.check_repo_public', side_effect=GitHubAPIError('Could not reach GitHub.'))
    def test_project_form_handles_api_error_without_creating_project(self, mock_check):
        form = ProjectForm(data=self._valid_project_data())
        self.assertFalse(form.is_valid())
        self.assertTrue(form.non_field_errors())
        self.assertIn('The project was not created', form.non_field_errors()[0])


class GitHubAPICachingAndErrorTests(TestCase):
    def setUp(self):
        cache.clear()

    @patch('tracker.github_api.requests.get')
    def test_commits_are_cached_for_10_minutes_and_cleared_by_refresh(self, mock_get):
        payload = [
            {
                'sha': '1111111',
                'commit': {'author': {'date': '2026-12-17T10:00:00Z'}, 'message': 'First line\nSecond line'},
                'author': {'login': 'OctoCat'},
            },
            {
                'sha': '2222222',
                'commit': {'author': {'date': '2026-12-16T10:00:00Z'}, 'message': 'Null author commit'},
                'author': None,
            },
        ]
        mock_get.return_value = mock_response(200, payload)

        first = github_api.get_commits('Octocat/Demo')
        second = github_api.get_commits('octocat/demo')  # case-insensitive cache hit
        self.assertEqual(mock_get.call_count, 1)
        self.assertEqual(len(first), 2)
        self.assertEqual(first[0]['login'], 'octocat')
        self.assertEqual(first[0]['message'], 'First line')
        self.assertIsNone(first[1]['login'])
        self.assertEqual(second, first)
        self.assertIsNotNone(github_api.get_fetched_at('octocat/demo'))

        # Clearing cache triggers a fresh fetch
        github_api.clear_repo_cache('octocat/demo')
        self.assertIsNone(github_api.get_fetched_at('octocat/demo'))
        github_api.get_commits('octocat/demo')
        self.assertEqual(mock_get.call_count, 2)

    @patch('tracker.github_api.requests.get')
    def test_empty_repo_409_returns_empty_list_and_caches(self, mock_get):
        mock_get.return_value = mock_response(409)
        commits = github_api.get_commits('octocat/empty')
        self.assertEqual(commits, [])
        github_api.get_commits('octocat/empty')
        self.assertEqual(mock_get.call_count, 1)

    @patch('tracker.github_api.requests.get')
    def test_errors_are_never_cached(self, mock_get):
        # Network error
        mock_get.side_effect = requests.ConnectionError('offline')
        with self.assertRaises(GitHubAPIError):
            github_api.get_commits('octocat/offline')
        self.assertIsNone(github_api.get_fetched_at('octocat/offline'))

        # 401 invalid token
        mock_get.side_effect = None
        mock_get.return_value = mock_response(401)
        with self.assertRaises(GitHubAPIError) as ctx:
            github_api.get_commits('octocat/auth')
        self.assertIn('invalid or expired', str(ctx.exception))

        # 403 rate limit
        mock_get.return_value = mock_response(
            403,
            headers={'X-RateLimit-Remaining': '0', 'X-RateLimit-Reset': '1800000000'},
        )
        with self.assertRaises(GitHubAPIError) as ctx:
            github_api.get_commits('octocat/limited')
        self.assertIn('rate limit reached', str(ctx.exception).lower())


class ServicesAndViewsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.today = timezone.localdate()
        self.s1 = Student.objects.create(name='Ali Raza', roll_no='UW-24-CS-001', github_username='aliraza')
        self.s2 = Student.objects.create(name='Bilal Khan', roll_no='UW-24-CS-002', github_username='bilalkhan')

        self.project = Project.objects.create(
            title='Tracker Demo',
            repo_full_name='aliraza/tracker-demo',
            deadline=self.today + timedelta(days=10),
            status=Project.STATUS_ACTIVE,
        )
        Membership.objects.create(project=self.project, student=self.s1, role=Membership.ROLE_LEADER)
        Membership.objects.create(project=self.project, student=self.s2, role=Membership.ROLE_MEMBER)
        self.cp1 = Checkpoint.objects.create(
            project=self.project,
            due_date=self.today + timedelta(days=2),
            min_commits_required=3,
        )
        self.cp2 = Checkpoint.objects.create(
            project=self.project,
            due_date=self.today + timedelta(days=7),
            min_commits_required=2,
        )

    def test_contribution_shares_and_80_percent_boundary(self):
        # 8 by s1, 2 by s2 -> exact 80.0% is ALLOWED
        commits_80 = [make_commit('aliraza', 1) for _ in range(8)] + [make_commit('bilalkhan', 1) for _ in range(2)]
        ok, errors, _ = services.check_submission(self.project, commits_80)
        self.assertTrue(ok, errors)

        # 9 by s1, 1 by s2 -> 90.0% is REJECTED
        commits_90 = [make_commit('aliraza', 1) for _ in range(9)] + [make_commit('bilalkhan', 1)]
        ok, errors, _ = services.check_submission(self.project, commits_90)
        self.assertFalse(ok)
        self.assertTrue(any('80%' in e for e in errors))

        # Null author commits included in total and unmatched count
        commits_mixed = [make_commit('aliraza', 1), make_commit(None, 1), make_commit('outsider', 1), make_commit('bilalkhan', 1)]
        shares = services.contribution_shares(self.project, commits_mixed)
        self.assertEqual(shares['total'], 4)
        self.assertEqual(shares['unmatched_count'], 2)
        self.assertEqual(shares['unmatched_percent'], 50.0)

    def test_checkpoint_windows_and_statuses(self):
        # 3 commits before cp1 -> cp1 Passed, cp2 Pending
        commits = [make_commit('aliraza', 1) for _ in range(3)]
        rows = services.evaluate_checkpoints(self.project, commits)
        self.assertEqual(rows[0]['status'], 'Passed')
        self.assertEqual(rows[0]['count'], 3)
        self.assertEqual(rows[1]['status'], 'Pending')
        self.assertEqual(rows[1]['count'], 0)
        self.cp1.refresh_from_db()
        self.assertTrue(self.cp1.is_passed)

    @patch('tracker.views.github_api.get_commits')
    def test_submit_fails_when_rules_unmet_and_succeeds_on_time_or_late(self, mock_commits):
        # Only 4 commits -> submission rejected, status remains active
        mock_commits.return_value = [make_commit('aliraza', 1) for _ in range(4)]
        resp = self.client.post(reverse('project_submit', args=[self.project.id]), follow=True)
        self.assertEqual(resp.status_code, 200)
        self.project.refresh_from_db()
        self.assertEqual(self.project.status, Project.STATUS_ACTIVE)

        # 6 by s1 + 4 by s2 before deadline -> marked Submitted
        mock_commits.return_value = (
            [make_commit('aliraza', 1) for _ in range(6)]
            + [make_commit('bilalkhan', 1) for _ in range(4)]
        )
        self.client.post(reverse('project_submit', args=[self.project.id]))
        self.project.refresh_from_db()
        self.assertEqual(self.project.status, Project.STATUS_SUBMITTED)

        # Now test Late: reset to active with a past deadline before latest commit
        self.project.status = Project.STATUS_ACTIVE
        self.project.deadline = self.today - timedelta(days=3)
        self.project.save()
        self.client.post(reverse('project_submit', args=[self.project.id]))
        self.project.refresh_from_db()
        self.assertEqual(self.project.status, Project.STATUS_LATE)

    @patch('tracker.views.github_api.get_commits', side_effect=GitHubAPIError('Could not reach GitHub.'))
    def test_api_failure_shows_error_and_never_changes_statuses(self, mock_commits):
        self.cp1.is_passed = False
        self.cp1.save()

        # Dashboard loads cleanly with warning and 0 stalled (unknown is not stalled)
        dash = self.client.get(reverse('dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, 'GitHub data unavailable')
        self.assertEqual(dash.context['stalled_count'], 0)

        # Detail page loads DB info and shows error alert
        detail = self.client.get(reverse('project_detail', args=[self.project.id]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'Unavailable')

        # Submit fails safely without changing Project.status
        self.client.post(reverse('project_submit', args=[self.project.id]))
        self.project.refresh_from_db()
        self.cp1.refresh_from_db()
        self.assertEqual(self.project.status, Project.STATUS_ACTIVE)
        self.assertFalse(self.cp1.is_passed)

    @patch('tracker.forms.check_repo_public', return_value=(True, ''))
    @patch('tracker.views.github_api.get_commits')
    def test_students_project_create_and_refresh_views(self, mock_commits, mock_public):
        mock_commits.return_value = [make_commit('aliraza', 1)]

        # Add student via POST (PRG redirect)
        resp = self.client.post(reverse('students'), {
            'name': 'Zara Noor',
            'roll_no': 'UW-24-CS-055',
            'github_username': '@zaranoor',
        })
        self.assertEqual(resp.status_code, 302)
        s3 = Student.objects.get(roll_no='UW-24-CS-055')
        self.assertEqual(s3.github_username, 'zaranoor')

        # Create another student so two free students can start a new project
        s4 = Student.objects.create(name='Omar Farooq', roll_no='UW-24-CS-056', github_username='omarfarooq')
        resp = self.client.post(reverse('project_create'), {
            'title': 'New Tracker App',
            'repo_full_name': 'https://github.com/zaranoor/new-tracker-app',
            'deadline': (self.today + timedelta(days=20)).isoformat(),
            'member_1': s3.id,
            'role_1': Membership.ROLE_LEADER,
            'member_2': s4.id,
            'role_2': Membership.ROLE_MEMBER,
            'member_3': '',
            'role_3': Membership.ROLE_MEMBER,
            'checkpoint_1_date': (self.today + timedelta(days=5)).isoformat(),
            'checkpoint_1_min': 3,
            'checkpoint_2_date': '',
            'checkpoint_2_min': '',
            'checkpoint_3_date': '',
            'checkpoint_3_min': '',
        })
        self.assertEqual(resp.status_code, 302)
        new_proj = Project.objects.get(repo_full_name='zaranoor/new-tracker-app')
        self.assertEqual(new_proj.memberships.count(), 2)
        self.assertEqual(new_proj.checkpoints.count(), 1)

        # Refresh endpoint clears cache and redirects back to detail
        cache.set('gh:commits:zaranoor/new-tracker-app', {'data': [], 'fetched_at': timezone.now()}, 600)
        refresh_resp = self.client.post(reverse('project_refresh', args=[new_proj.id]))
        self.assertEqual(refresh_resp.status_code, 302)
        self.assertIsNone(cache.get('gh:commits:zaranoor/new-tracker-app'))

