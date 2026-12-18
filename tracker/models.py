from django.db import models


class Student(models.Model):
    """Represents a student who can join project teams."""

    name = models.CharField(max_length=100)
    roll_no = models.CharField(max_length=30, unique=True)
    # Stored stripped with no leading '@' so it matches GitHub author logins cleanly
    github_username = models.CharField(max_length=39, unique=True)

    class Meta:
        ordering = ['name']

    def save(self, *args, **kwargs):
        # Clean whitespace and strip any leading '@' before saving
        if self.name:
            self.name = self.name.strip()
        if self.roll_no:
            self.roll_no = self.roll_no.strip()
        if self.github_username:
            self.github_username = self.github_username.strip().lstrip('@')
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.name} ({self.roll_no})'


class Project(models.Model):
    """Represents a student group project linked to a public GitHub repository."""

    STATUS_ACTIVE = 'active'
    STATUS_SUBMITTED = 'submitted'
    STATUS_LATE = 'late'

    STATUS_CHOICES = [
        (STATUS_ACTIVE, 'Active'),
        (STATUS_SUBMITTED, 'Submitted'),
        (STATUS_LATE, 'Late'),
    ]

    title = models.CharField(max_length=150)
    # Stored in 'owner/repo' format
    repo_full_name = models.CharField(max_length=200, unique=True)
    deadline = models.DateField()
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE,
    )

    class Meta:
        ordering = ['deadline']

    def __str__(self):
        return self.title


class Membership(models.Model):
    """Links a Student to a Project with a specific role (leader or member)."""

    ROLE_LEADER = 'leader'
    ROLE_MEMBER = 'member'

    ROLE_CHOICES = [
        (ROLE_LEADER, 'Leader'),
        (ROLE_MEMBER, 'Member'),
    ]

    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name='memberships',
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name='memberships',
    )
    role = models.CharField(
        max_length=10,
        choices=ROLE_CHOICES,
        default=ROLE_MEMBER,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['project', 'student'],
                name='unique_project_student',
            )
        ]

    def __str__(self):
        return f'{self.student.name} - {self.project.title} ({self.get_role_display()})'


class Checkpoint(models.Model):
    """Represents a milestone with a due date and minimum required commits."""

    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name='checkpoints',
    )
    due_date = models.DateField()
    min_commits_required = models.PositiveIntegerField()
    is_passed = models.BooleanField(default=False)

    class Meta:
        ordering = ['due_date']

    def __str__(self):
        return f'{self.project.title} - Due {self.due_date} (min {self.min_commits_required})'
