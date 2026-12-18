"""
Forms and validation rules for registering students and creating projects.
"""

import re

from django import forms
from django.utils import timezone

from .github_api import GitHubAPIError, check_repo_public
from .models import Membership, Project, Student

GITHUB_USERNAME_RE = re.compile(
    r'^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$'
)
REPO_FULL_NAME_RE = re.compile(r'^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$')


def normalize_repo_full_name(raw_value):
    """
    Convert a GitHub repository URL or owner/repo string into clean 'owner/repo'.
    """
    value = (raw_value or '').strip()
    value = re.sub(r'^https?://(?:www\.)?github\.com/', '', value, flags=re.IGNORECASE)
    value = re.sub(r'^(?:www\.)?github\.com/', '', value, flags=re.IGNORECASE)
    value = value.strip('/')
    if value.lower().endswith('.git'):
        value = value[:-4]
    value = value.strip('/')
    return value


class StudentForm(forms.ModelForm):
    """Form for registering a new student with a validated GitHub username."""

    class Meta:
        model = Student
        fields = ['name', 'roll_no', 'github_username']
        labels = {
            'name': 'Full Name',
            'roll_no': 'Roll Number',
            'github_username': 'GitHub Username',
        }
        widgets = {
            'name': forms.TextInput(attrs={
                'placeholder': 'e.g. Ayesha Khan',
                'autocomplete': 'name',
            }),
            'roll_no': forms.TextInput(attrs={
                'placeholder': 'e.g. UW-24-CS-BS-101',
                'autocorrect': 'off',
                'spellcheck': 'false',
            }),
            'github_username': forms.TextInput(attrs={
                'placeholder': 'e.g. octocat',
                'autocorrect': 'off',
                'autocapitalize': 'none',
                'spellcheck': 'false',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault('class', 'form-control')

    def clean_name(self):
        return self.cleaned_data['name'].strip()

    def clean_roll_no(self):
        roll_no = self.cleaned_data['roll_no'].strip()
        qs = Student.objects.filter(roll_no__iexact=roll_no)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError(
                f'A student with roll number "{roll_no}" is already registered.'
            )
        return roll_no

    def clean_github_username(self):
        username = self.cleaned_data['github_username'].strip().lstrip('@')
        if not GITHUB_USERNAME_RE.match(username):
            raise forms.ValidationError(
                'Enter a valid GitHub username (letters, digits, single hyphens between characters, max 39 chars).'
            )
        qs = Student.objects.filter(github_username__iexact=username)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError(
                f'GitHub username "{username}" is already registered to another student.'
            )
        return username


class ProjectForm(forms.ModelForm):
    """
    Form for creating a project along with 2-3 team members (with roles)
    and 1-3 checkpoints.
    """

    # Team members (rows 1 & 2 required, row 3 optional)
    member_1 = forms.ModelChoiceField(
        queryset=Student.objects.all(),
        label='Member 1',
        empty_label='Select student...',
    )
    role_1 = forms.ChoiceField(
        choices=Membership.ROLE_CHOICES,
        label='Role',
        initial=Membership.ROLE_LEADER,
    )

    member_2 = forms.ModelChoiceField(
        queryset=Student.objects.all(),
        label='Member 2',
        empty_label='Select student...',
    )
    role_2 = forms.ChoiceField(
        choices=Membership.ROLE_CHOICES,
        label='Role',
        initial=Membership.ROLE_MEMBER,
    )

    member_3 = forms.ModelChoiceField(
        queryset=Student.objects.all(),
        label='Member 3 (optional)',
        required=False,
        empty_label='None (optional)',
    )
    role_3 = forms.ChoiceField(
        choices=Membership.ROLE_CHOICES,
        label='Role',
        required=False,
        initial=Membership.ROLE_MEMBER,
    )

    # Checkpoints (row 1 required, rows 2 & 3 optional)
    checkpoint_1_date = forms.DateField(
        label='Checkpoint 1 Due Date',
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    checkpoint_1_min = forms.IntegerField(
        label='Min Commits',
        min_value=1,
        widget=forms.NumberInput(attrs={'min': 1, 'placeholder': 'e.g. 5'}),
    )

    checkpoint_2_date = forms.DateField(
        label='Checkpoint 2 Due Date (optional)',
        required=False,
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    checkpoint_2_min = forms.IntegerField(
        label='Min Commits',
        required=False,
        min_value=1,
        widget=forms.NumberInput(attrs={'min': 1, 'placeholder': 'e.g. 10'}),
    )

    checkpoint_3_date = forms.DateField(
        label='Checkpoint 3 Due Date (optional)',
        required=False,
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    checkpoint_3_min = forms.IntegerField(
        label='Min Commits',
        required=False,
        min_value=1,
        widget=forms.NumberInput(attrs={'min': 1, 'placeholder': 'e.g. 15'}),
    )

    class Meta:
        model = Project
        fields = ['title', 'repo_full_name', 'deadline']
        labels = {
            'title': 'Project Title',
            'repo_full_name': 'GitHub Repository',
            'deadline': 'Final Deadline',
        }
        help_texts = {
            'repo_full_name': 'e.g. owner/repo or the full GitHub URL',
        }
        widgets = {
            'title': forms.TextInput(attrs={'placeholder': 'e.g. Campus Event Management System'}),
            'repo_full_name': forms.TextInput(attrs={
                'placeholder': 'owner/repo or https://github.com/owner/repo',
                'autocorrect': 'off',
                'autocapitalize': 'none',
                'spellcheck': 'false',
            }),
            'deadline': forms.DateInput(attrs={'type': 'date'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Refresh student querysets dynamically on every form instantiation
        students_qs = Student.objects.all()
        for name in ('member_1', 'member_2', 'member_3'):
            self.fields[name].queryset = students_qs

        # Apply Bootstrap classes to every widget
        for field in self.fields.values():
            css_class = 'form-select' if isinstance(field.widget, forms.Select) else 'form-control'
            existing = field.widget.attrs.get('class', '')
            field.widget.attrs['class'] = f'{existing} {css_class}'.strip()

    def clean_title(self):
        return self.cleaned_data['title'].strip()

    def clean_repo_full_name(self):
        normalized = normalize_repo_full_name(self.cleaned_data['repo_full_name'])
        if not REPO_FULL_NAME_RE.match(normalized):
            raise forms.ValidationError(
                'Enter a valid GitHub repository in "owner/repo" format or a full GitHub repository URL.'
            )
        return normalized

    def clean(self):
        cleaned_data = super().clean()

        # ------------------------------------------------------------------
        # 1. Team size and leader (2-3 distinct members, exactly one leader)
        # ------------------------------------------------------------------
        raw_members = [
            ('member_1', 'role_1', cleaned_data.get('member_1'), cleaned_data.get('role_1')),
            ('member_2', 'role_2', cleaned_data.get('member_2'), cleaned_data.get('role_2')),
            ('member_3', 'role_3', cleaned_data.get('member_3'), cleaned_data.get('role_3') or Membership.ROLE_MEMBER),
        ]
        selected_members = [
            (m_field, r_field, student, role)
            for m_field, r_field, student, role in raw_members
            if student is not None
        ]

        if len(selected_members) < 2 and not self.errors.get('member_1') and not self.errors.get('member_2'):
            self.add_error(None, 'A project team must have 2 or 3 members.')

        seen_student_ids = set()
        leader_fields = []
        for m_field, r_field, student, role in selected_members:
            if student.id in seen_student_ids:
                self.add_error(
                    m_field,
                    f'{student.name} is already selected on this team. Choose distinct students.',
                )
            else:
                seen_student_ids.add(student.id)

            if role == Membership.ROLE_LEADER:
                leader_fields.append(r_field)

        if len(selected_members) >= 2:
            if len(leader_fields) == 0:
                self.add_error('role_1', 'Assign exactly one team member as the Leader.')
            elif len(leader_fields) > 1:
                for extra_role_field in leader_fields[1:]:
                    self.add_error(extra_role_field, 'A project can have only one Leader.')

        # ------------------------------------------------------------------
        # 2. No double booking (students cannot be in two active projects)
        # ------------------------------------------------------------------
        checked_ids = set()
        for m_field, _, student, _ in selected_members:
            if student.id in checked_ids:
                continue
            checked_ids.add(student.id)

            active_membership = (
                Membership.objects
                .select_related('project')
                .filter(student=student, project__status=Project.STATUS_ACTIVE)
                .first()
            )
            if active_membership is not None:
                self.add_error(
                    m_field,
                    f'{student.name} is already assigned to active project "{active_membership.project.title}".',
                )

        # ------------------------------------------------------------------
        # 3. Unique repository (case-insensitive)
        # ------------------------------------------------------------------
        repo_full_name = cleaned_data.get('repo_full_name')
        if repo_full_name:
            dup_qs = Project.objects.filter(repo_full_name__iexact=repo_full_name)
            if self.instance.pk:
                dup_qs = dup_qs.exclude(pk=self.instance.pk)
            if dup_qs.exists():
                self.add_error(
                    'repo_full_name',
                    f'Repository "{repo_full_name}" is already registered in another project.',
                )

        # ------------------------------------------------------------------
        # 4. Dates & checkpoints (deadline not past, checkpoints before
        #    deadline and strictly in chronological order)
        # ------------------------------------------------------------------
        deadline = cleaned_data.get('deadline')
        today = timezone.localdate()
        if deadline and deadline < today:
            self.add_error(
                'deadline',
                'Deadline cannot be in the past. Please choose today or a later date.',
            )

        parsed_checkpoints = []
        prev_cp_date = None

        for idx in (1, 2, 3):
            date_field = f'checkpoint_{idx}_date'
            min_field = f'checkpoint_{idx}_min'
            cp_date = cleaned_data.get(date_field)
            cp_min = cleaned_data.get(min_field)

            # For optional rows 2 & 3, enforce "fully filled or fully empty"
            if idx > 1:
                has_date_err = date_field in self.errors
                has_min_err = min_field in self.errors
                if cp_date is None and cp_min is None and not has_date_err and not has_min_err:
                    continue
                if cp_date is not None and cp_min is None and not has_min_err:
                    self.add_error(
                        min_field,
                        'Enter minimum commits for this checkpoint, or leave the due date blank.',
                    )
                    continue
                if cp_min is not None and cp_date is None and not has_date_err:
                    self.add_error(
                        date_field,
                        'Enter a due date for this checkpoint, or leave minimum commits blank.',
                    )
                    continue

            if cp_date is None or cp_min is None:
                continue

            if cp_min < 1:
                self.add_error(min_field, 'Minimum commits must be at least 1.')

            if deadline and cp_date >= deadline:
                self.add_error(
                    date_field,
                    'Checkpoint due date must be before the project deadline.',
                )

            if prev_cp_date is not None and cp_date <= prev_cp_date:
                self.add_error(
                    date_field,
                    'Each checkpoint due date must be strictly later than the previous checkpoint.',
                )

            prev_cp_date = cp_date
            parsed_checkpoints.append((cp_date, cp_min))

        # ------------------------------------------------------------------
        # 5. GitHub public repository check (only if checks 1-4 all passed)
        # ------------------------------------------------------------------
        if not self.errors and repo_full_name:
            try:
                ok, message = check_repo_public(repo_full_name)
                if not ok:
                    self.add_error('repo_full_name', message)
            except GitHubAPIError as exc:
                self.add_error(
                    None,
                    f'Could not verify the repository with GitHub: {exc} The project was not created.',
                )

        cleaned_data['parsed_members'] = [
            (student, role) for _, _, student, role in selected_members
        ]
        cleaned_data['parsed_checkpoints'] = parsed_checkpoints
        return cleaned_data
