"""
GitHub REST API client with Django caching and friendly error handling.

Unauthenticated requests to the GitHub REST API are limited to only
60 requests/hour per IP address (5,000 requests/hour with a personal
access token). To stay well within the rate limit and keep pages fast,
successful repository and commit responses are cached for 10 minutes
using Django's cache framework. Errors are never cached.
"""

from datetime import datetime, timezone as dt_timezone

import requests
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime

GITHUB_API_BASE = 'https://api.github.com'
CACHE_SECONDS = 600  # 10 minutes
REQUEST_TIMEOUT = 10
PER_PAGE = 100
MAX_PAGES = 3  # Fetch at most 300 commits per repository


class GitHubAPIError(Exception):
    """Raised when a GitHub API request fails with a user-friendly message."""


def _repo_cache_key(full_name):
    return f'gh:repo:{full_name.strip().lower()}'


def _commits_cache_key(full_name):
    return f'gh:commits:{full_name.strip().lower()}'


def _build_headers():
    """Build standard GitHub API headers, attaching the token only if configured."""
    headers = {
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'UW-CS371-Project-Tracker',
    }
    token = getattr(settings, 'GITHUB_TOKEN', '').strip()
    if token:
        headers['Authorization'] = f'Bearer {token}'
    return headers


def _format_reset_time(reset_header):
    """Convert GitHub's Unix epoch X-RateLimit-Reset header to local HH:MM."""
    if not reset_header:
        return None
    try:
        reset_dt = datetime.fromtimestamp(int(reset_header), tz=dt_timezone.utc)
        return timezone.localtime(reset_dt).strftime('%H:%M')
    except (ValueError, TypeError, OSError):
        return None


def _raise_for_common_errors(response):
    """Raise GitHubAPIError for auth failures, rate limits, and unexpected statuses."""
    status = response.status_code

    if status == 401:
        raise GitHubAPIError(
            'GitHub token is invalid or expired. Update GITHUB_TOKEN in .env '
            '(or remove it to use the free limit).'
        )

    is_rate_limited = status == 429 or (
        status == 403 and response.headers.get('X-RateLimit-Remaining') == '0'
    )
    if is_rate_limited:
        reset_time = _format_reset_time(response.headers.get('X-RateLimit-Reset'))
        if reset_time:
            raise GitHubAPIError(
                f'GitHub API rate limit reached. Try again after {reset_time}.'
            )
        raise GitHubAPIError('GitHub API rate limit reached. Please try again later.')

    raise GitHubAPIError(f'GitHub returned an unexpected error (status {status}).')


def _github_get(url, params=None):
    """Perform a GET request to GitHub and convert network/timeout errors."""
    try:
        return requests.get(
            url,
            headers=_build_headers(),
            params=params,
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise GitHubAPIError(
            'Could not reach GitHub. Please check your internet connection.'
        ) from exc


def get_repo_info(full_name):
    """
    Fetch repository metadata from GitHub.

    Returns:
        dict: Repository JSON payload on HTTP 200.
        None: If the repository does not exist (HTTP 404).

    Raises:
        GitHubAPIError: On network failure, invalid token, rate limit, or other error.
    """
    clean_name = full_name.strip()
    cache_key = _repo_cache_key(clean_name)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached['data']

    url = f'{GITHUB_API_BASE}/repos/{clean_name}'
    response = _github_get(url)

    if response.status_code == 200:
        try:
            data = response.json()
        except ValueError as exc:
            raise GitHubAPIError('GitHub returned an unexpected response.') from exc

        cache.set(
            cache_key,
            {'data': data, 'fetched_at': timezone.now()},
            timeout=CACHE_SECONDS,
        )
        return data

    if response.status_code == 404:
        return None

    _raise_for_common_errors(response)


def check_repo_public(full_name):
    """
    Verify that a repository exists on GitHub and is public.

    Returns:
        tuple[bool, str]: (True, '') if public, otherwise (False, reason).
    """
    info = get_repo_info(full_name)
    if info is None:
        return False, 'Repository not found on GitHub.'
    if info.get('private'):
        return False, 'Repository is private. Only public repositories are allowed.'
    return True, ''


def _parse_commit_item(item):
    """Extract sha, aware datetime, first message line, and lowercase author login."""
    commit_data = item.get('commit') or {}
    author_meta = commit_data.get('author') or commit_data.get('committer') or {}
    raw_date = author_meta.get('date')

    parsed_date = parse_datetime(raw_date) if raw_date else None
    if parsed_date is not None and timezone.is_naive(parsed_date):
        parsed_date = timezone.make_aware(parsed_date, dt_timezone.utc)

    raw_message = commit_data.get('message') or ''
    first_line = raw_message.splitlines()[0].strip() if raw_message.splitlines() else ''

    # Note: GitHub returns author=null when a commit email is not linked to an account
    raw_login = (item.get('author') or {}).get('login')
    login = raw_login.lower() if raw_login else None

    return {
        'sha': item.get('sha', ''),
        'date': parsed_date,
        'message': first_line,
        'login': login,
    }


def get_commits(full_name):
    """
    Fetch up to 300 commits (3 pages of 100) for a repository, sorted newest first.

    Returns:
        list[dict]: Commit records with keys: sha, date, message, login.

    Raises:
        GitHubAPIError: On 404, 401, rate limit, network failure, or unexpected status.
    """
    clean_name = full_name.strip()
    cache_key = _commits_cache_key(clean_name)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached['data']

    url = f'{GITHUB_API_BASE}/repos/{clean_name}/commits'
    commits = []

    for page in range(1, MAX_PAGES + 1):
        response = _github_get(url, params={'per_page': PER_PAGE, 'page': page})

        if response.status_code == 409:
            # HTTP 409 Conflict indicates an empty GitHub repository (0 commits)
            commits = []
            break

        if response.status_code == 404:
            raise GitHubAPIError('Repository not found on GitHub.')

        if response.status_code != 200:
            _raise_for_common_errors(response)

        try:
            items = response.json()
        except ValueError as exc:
            raise GitHubAPIError('GitHub returned an unexpected response.') from exc

        if not isinstance(items, list):
            raise GitHubAPIError('GitHub returned an unexpected commits format.')

        for item in items:
            commits.append(_parse_commit_item(item))

        # Stop paginating once GitHub returns fewer than a full page
        if len(items) < PER_PAGE:
            break

    # Guarantee newest-first order
    min_dt = datetime.min.replace(tzinfo=dt_timezone.utc)
    commits.sort(key=lambda c: c['date'] or min_dt, reverse=True)

    cache.set(
        cache_key,
        {'data': commits, 'fetched_at': timezone.now()},
        timeout=CACHE_SECONDS,
    )
    return commits


def get_fetched_at(full_name):
    """Return the aware datetime when commits for this repo were cached, or None."""
    cached = cache.get(_commits_cache_key(full_name))
    if cached is not None:
        return cached.get('fetched_at')
    return None


def clear_repo_cache(full_name):
    """Remove cached repository metadata and commits for the given repo."""
    cache.delete(_repo_cache_key(full_name))
    cache.delete(_commits_cache_key(full_name))
