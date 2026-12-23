# Publishing a version

Publishing is the owner's step. Everything before it goes through a pull request.

## Once: tell PyPI to trust this repository

PyPI is where `pip install` finds packages. No password or token is stored here: PyPI accepts an upload only from one
workflow file in this repository ([how it works](https://docs.pypi.org/trusted-publishers/)).

1. Create a free account on [pypi.org](https://pypi.org/account/register/), confirm the email address, and turn on
   two-factor sign-in. Keep the recovery codes in a safe place.
2. Open [Publishing](https://pypi.org/manage/account/publishing/) in the account and fill in the form for GitHub:

   | Field | Value |
   |---|---|
   | PyPI project name | `project-orbis` |
   | Owner | `Miles-Bruce` |
   | Repository name | `Project-Orbis` |
   | Workflow name | `publish.yml` |
   | Environment name | `pypi` |

3. Press "Add". This doesn't reserve the name: the first upload does.
4. Recommended: in the repository's settings, under Environments, make an environment `pypi` and add yourself as a
   required reviewer. Each upload then waits for one more click.

## Each version

1. A pull request raises the version in `pyproject.toml` and `src/orbis/__init__.py`, and adds the changelog entry and
   the release notes. It is merged after its checks have passed.
2. The owner publishes a GitHub release with the tag `v` and the version, for example `v0.6.1`.
3. [publish.yml](../.github/workflows/publish.yml) builds the packages, installs each in an empty environment, runs the
   demo, and uploads them. It stops if the tag and the version differ.

**An upload can't be undone.** A bad version can be hidden from new installs ("yanked") or deleted, but the same version
number can never be uploaded again. The fix is a new version.
