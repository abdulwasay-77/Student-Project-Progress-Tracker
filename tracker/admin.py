from django.contrib import admin

from .models import Checkpoint, Membership, Project, Student


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 1


class CheckpointInline(admin.TabularInline):
    model = Checkpoint
    extra = 1


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ('name', 'roll_no', 'github_username')
    search_fields = ('name', 'roll_no', 'github_username')


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ('title', 'repo_full_name', 'deadline', 'status')
    list_filter = ('status', 'deadline')
    search_fields = ('title', 'repo_full_name')
    inlines = [MembershipInline, CheckpointInline]


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ('project', 'student', 'role')
    list_filter = ('role',)
    search_fields = ('project__title', 'student__name', 'student__roll_no')


@admin.register(Checkpoint)
class CheckpointAdmin(admin.ModelAdmin):
    list_display = ('project', 'due_date', 'min_commits_required', 'is_passed')
    list_filter = ('is_passed', 'due_date')
    search_fields = ('project__title',)
