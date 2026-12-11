# Security policy

## Reporting a vulnerability

Please report security vulnerabilities privately through GitHub's private
vulnerability reporting for this repository (the "Report a vulnerability"
button under the repository's Security tab), rather than opening a public
issue. Please include steps to reproduce and the version or commit affected.

We will acknowledge reports as promptly as we can and will coordinate
disclosure with you. Please do not include secrets, credentials, or personal
data in a report.

## Scope

Bundlebound runs offline with the Python standard library only and makes no
network requests. Reports about the checker itself — for example, inputs that
cause it to crash, hang, or silently pass a document it should flag — are in
scope. A clean Bundlebound report is not a security or correctness guarantee
for the checked document; see the limitations in the README.
