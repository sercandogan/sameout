# Security policy

## Report a vulnerability privately

If sameout exposes credentials, executes unexpected SQL, or grants unintended access to warehouse data, please keep the details private.

1. Open the [Security tab](https://github.com/sercandogan/sameout/security) and choose **Report a vulnerability** if available.
2. If the option is missing, open a blank issue titled **Request for private security contact** and mention @sercandogan. Include only the request for a private channel. Wait for a private channel before sharing details.

In the private report, include the sameout version or commit, adapter, expected behavior, observed impact, and the smallest reproduction you can provide using synthetic data. Remove credentials, account identifiers, connection strings, and customer data from SQL and logs.

## Run comparisons safely

- Use a read-only warehouse role with access limited to the data needed for the comparison.
- Review both revisions of SQL and dbt project code before running them with credentials. SQL validation cannot sandbox untrusted code.
- Review reports before sharing them. Even aggregate results can contain sensitive values.
