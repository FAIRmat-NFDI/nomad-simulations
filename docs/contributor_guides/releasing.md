# Publish a release to PyPI

Maintainers publish **`nomad-simulations`** from
**`FAIRmat-NFDI/nomad-simulations`** using `.github/workflows/publish.yml` and
PyPI Trusted Publishing. Build and installation jobs have read-only repository
permissions; a separate publishing job has `id-token: write` and uses the
GitHub environment named `pypi`.

## Configure PyPI and GitHub

Keep the existing PyPI project, its name, releases, owners, and URL. Add a
Trusted Publisher to authorize the GitHub workflow:

1. Sign in to PyPI with the account that owns `nomad-simulations`.
2. Open **Your projects**, find `nomad-simulations`, and select **Manage**.
3. Select **Publishing** in the project sidebar, or open
   [the publishing settings directly](https://pypi.org/manage/project/nomad-simulations/settings/publishing/).
4. Use the **GitHub** form and enter the values below.
5. Save the form and confirm the new publisher appears with the expected
   repository, workflow, and environment.

| Field | Value |
| --- | --- |
| Owner | `FAIRmat-NFDI` |
| Repository name | `nomad-simulations` |
| Workflow name | `publish.yml` |
| Environment name | `pypi` |

Use the workflow filename, without `.github/workflows/`. The environment name
must match the workflow exactly. This project already exists on PyPI, so use
its project-level settings, rather than an account-level pending publisher.
The owner field names the GitHub organization, not your PyPI account.
Adding a publisher authorizes future uploads; it does not upload a package or
remove any existing API tokens.

In GitHub **Settings → Environments**, create **`pypi`**. Configure required
reviewers and restrict deployment tags according to the maintainers' release
policy, for example tags matching `v*`.

Configure the publisher before merging the workflow change and publishing a
release. After a successful Trusted Publishing upload, remove the repository's
`PYPI_API_TOKEN` secret. Revoke the corresponding PyPI token once its owner has
confirmed that no other publishing workflow still needs it. Organization
secrets or shared tokens may also be used by other repositories.

## Validate a release candidate

1. Ensure schema CI passes for the exact commit selected for release. Packaging
   checks supplement the schema and normalization test suite.
2. In **Actions → Build and Publish Python Package → Run workflow**, select the
   candidate branch and run validation. A manual run builds and checks the
   package and tests installation without uploading.
3. Review the saved `python-package-distributions` artifact. The workflow
   builds both a wheel and source distribution, checks their metadata and
   README with Twine, and rejects direct URL dependencies, including extras.
4. The wheel and source distribution are each installed with the `md` extra in
   separate jobs, without a source checkout, using public PyPI. The jobs check
   dependency consistency and load the schema plugin. Resolve any installation
   or import error before releasing; a successful source-tree test run is not
   sufficient evidence of a working public package.

The workflow pins third-party actions to commit IDs. Dependabot checks GitHub
Actions weekly; review and merge its updates to keep those pins maintained.

## Publish a release

In the coordinated simulation-parser cascade, release `nomad-simulations`
before `nomad-nmr-schema`, and release NMR before `nomad-simulation-parsers`.
The independent `nomad-file-parser` package also needs its public release
before the final simulation-parser upload. Confirm each exact upstream
version is available on PyPI before testing and releasing its consumers.

Create a GitHub release at the validated commit using an unused PEP 440 version
tag, such as `v0.11.0rc1` for a candidate or `v0.11.0` for a stable release.
These are examples, not a decision about the next version. `setuptools-scm`
derives the package version from the tag; the workflow fetches full history and
checks that the built version matches that tag without a local version suffix.

Publish the GitHub release and approve the `pypi` environment deployment if
required. The workflow rebuilds, repeats the checks, and publishes the same
artifacts it tested. Publishing a GitHub prerelease also uploads to **real
PyPI**; use a prerelease version in the tag. A draft release does not upload.

Verify the files and provenance on
[PyPI](https://pypi.org/project/nomad-simulations/), then install the exact
published version in a fresh environment. Published files cannot be overwritten;
use a new version for a changed release.

For an authentication failure, compare the repository owner, repository name,
workflow filename, and environment against the Trusted Publisher configuration.
Keep PyPI collaborators up to date separately: CI authorization does not grant
maintainers permission to administer the PyPI project.

## References

- [PyPI: add a publisher to an existing project](https://docs.pypi.org/trusted-publishers/adding-a-publisher/)
- [PyPI: publish with a Trusted Publisher](https://docs.pypi.org/trusted-publishers/using-a-publisher/)
- [nomad-measurements publishing workflow](https://github.com/FAIRmat-NFDI/nomad-measurements/blob/develop/.github/workflows/python-publish.yml)
- [pynxtools publishing workflow](https://github.com/FAIRmat-NFDI/pynxtools/blob/develop/.github/workflows/publish.yml)
