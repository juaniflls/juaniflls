#!/usr/bin/env python3
"""Regenerate the PUBLIC GitHub profile from a curated template and public GitHub API.

- Standard library only; no pip dependencies.
- Reads ONLY public repositories owned by @juaniflls.
- Never lists private repos or secrets, never changes repositories/visibility.
- Stable source of truth: profile/PROFILE_TEMPLATE.md.
- Writes root README.md and data/public_repos.json. Designed for GitHub Actions.
"""
from __future__ import annotations
import argparse
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
MARKER = '<!-- AUTOMATIC_PROJECT_INDEX -->'
NAME = re.compile(r'^[A-Za-z0-9_.-]+$')


def api_public_repos(owner: str) -> list[dict]:
    items = []
    for page in range(1, 21):
        url = f'https://api.github.com/users/{owner}/repos?type=owner&sort=updated&per_page=100&page={page}'
        headers = {
            'Accept': 'application/vnd.github+json',
            'User-Agent': 'juaniflls-github-profile-maintainer/1.0',
            'X-GitHub-Api-Version': '2022-11-28',
        }
        token = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
        if token:
            headers['Authorization'] = f'Bearer {token}'
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=35) as response:
                page_data = json.load(response)
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            raise RuntimeError('GitHub API request failed; README preserved without changes: ' + str(e)) from e
        if not isinstance(page_data, list):
            raise RuntimeError('Unexpected GitHub API payload; README preserved without changes')
        items.extend(page_data)
        if len(page_data) < 100:
            break
    else:
        raise RuntimeError('Pagination limit reached: refusing to create a partial index')
    return items


def clean_rows(raw: list[dict], config: dict) -> list[dict]:
    owner = config['owner']
    if not isinstance(raw, list):
        raise RuntimeError('Repository list must be an array')
    repos = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        if item.get('owner', {}).get('login', '').casefold() != owner.casefold():
            continue
        # Only explicitly public repositories; NEVER leak private repo names.
        if item.get('private') is not False or item.get('visibility') != 'public':
            continue
        if item.get('fork') and not config.get('include_forks', False):
            continue
        if item.get('archived') and not config.get('include_archived', False):
            continue
        name = item.get('name', '')
        if not isinstance(name, str) or not NAME.fullmatch(name):
            continue
        if name in config.get('excluded', []) or name in seen:
            continue
        # Build the safe URL, instead of trusting an arbitrary value from API input.
        repos.append({
            'name': name,
            'url': f'https://github.com/{owner}/{name}',
            'description': item.get('description') or '',
            'language': item.get('language') or '—',
            'stars': int(item.get('stargazers_count') or 0),
            'last_push': (item.get('pushed_at') or '')[:10],
        })
        seen.add(name)
    if not repos:
        raise RuntimeError('GitHub returned zero eligible public repositories; refusing to empty the profile')
    return repos


def md_cell(value, limit=150):
    text = str(value).replace('\r', ' ').replace('\n', ' ').replace('|', '\\|')
    text = re.sub(r'[\x00-\x1f]+', ' ', text).strip()
    text = html.escape(text, quote=False)  # GitHub descriptions are user-editable.
    return text[:limit].rstrip() + ('…' if len(text) > limit else '')


def table(title, rows):
    if not rows:
        return ''
    out = [f'### {title}', '', '| Repository | Focus | Primary language |', '|:--|:--|:--|']
    for r in rows:
        desc = md_cell(r['description']) or 'Project documentation and source code'
        out.append(f"| [{md_cell(r['name'])}]({r['url']}) | {desc} | {md_cell(r['language'])} |")
    return '\n'.join(out) + '\n\n'


def build(raw: list[dict], config: dict):
    repos = clean_rows(raw, config)
    by_name = {r['name']: r for r in repos}
    reserved = set()
    grouped = {}
    for key in ('featured', 'applied', 'learning'):
        group = []
        for name in config.get(key, []):
            if name in by_name and name not in reserved:
                group.append(by_name[name])
                reserved.add(name)
        grouped[key] = group
    unreviewed = sorted((r for r in repos if r['name'] not in reserved),
                        key=lambda x: (x['last_push'], x['name']), reverse=True)
    public_list = (
        '## Complete public repository directory\n\n'
        f'**{len(repos)} public project repositories** · Refreshed from GitHub repository metadata. '
        'New public repositories appear automatically in the final group. '
        'Descriptions and rankings in the featured portfolio above remain intentionally curated.\n\n'
        + table('Flagship systems', grouped['featured'])
        + table('Applied projects & engineering', grouped['applied'])
        + table('Learning & research utilities', grouped['learning'])
        + table('Recently added · pending editorial review', unreviewed)
        + '<sub>Updated automatically from the public GitHub API. Forks, archived repos and this profile repository are excluded. '
        'Only public metadata is shown; no private repositories or credentials are indexed.</sub>\n'
    )
    template = (BASE / 'profile' / 'PROFILE_TEMPLATE.md').read_text(encoding='utf-8')
    if template.count(MARKER) != 1:
        raise RuntimeError('The template must have exactly one AUTOMATIC_PROJECT_INDEX marker')
    readme = template.replace(MARKER, public_list)
    catalog = {
        'owner': config['owner'],
        'public_project_count': len(repos),
        'flagships': [r['name'] for r in grouped['featured']],
        'applied': [r['name'] for r in grouped['applied']],
        'learning': [r['name'] for r in grouped['learning']],
        'new': [r['name'] for r in unreviewed],
        'repositories': grouped['featured']+grouped['applied']+grouped['learning']+unreviewed,
    }
    return readme, catalog


def main():
    parser = argparse.ArgumentParser(description='Update the public profile README from GitHub')
    parser.add_argument('--fixture', help='Offline GitHub API fixture for local testing only')
    parser.add_argument('--check', action='store_true', help='Check if outputs are up to date, without editing')
    args = parser.parse_args()
    config = json.loads((BASE / 'portfolio.json').read_text(encoding='utf-8'))
    if config.get('owner') != 'juaniflls':
        raise RuntimeError('Owner mismatch: expected juaniflls')
    if args.fixture:
        raw = json.loads(Path(args.fixture).read_text(encoding='utf-8'))
    else:
        raw = api_public_repos(config['owner'])
    readme, catalog = build(raw, config)
    outputs = {
        BASE / 'README.md': readme,
        BASE / 'data' / 'public_repos.json': json.dumps(catalog, ensure_ascii=False, indent=2) + '\n',
    }
    changed = [str(p.relative_to(BASE)) for p, text in outputs.items()
               if not p.is_file() or p.read_text(encoding='utf-8') != text]
    if args.check:
        if changed:
            raise RuntimeError('Outdated generated files: ' + ', '.join(changed))
        print('Profile README and public metadata are up-to-date')
        return
    for path, content in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
    print(f'Profile generated: {catalog["public_project_count"]} public projects, '
          f'{len(catalog["new"])} awaiting editorial review')
    print('Files:', ', '.join(str(p.relative_to(BASE)) for p in outputs))
    print('No private repositories were queried or included')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(f'ERROR: {error}', file=sys.stderr)
        raise SystemExit(1)
