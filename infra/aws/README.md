# The gold tables on AWS, for a day

A temporary copy of every published table on S3 (Iceberg), in the Glue Data Catalog, queried with Athena. The local lakehouse stays the
source of truth. Measured result: [docs/RESULTS.md](../../docs/RESULTS.md#the-gold-tables-on-aws-measured-2027-01-01).

| Part | Created by | Holds |
| --- | --- | --- |
| `bootstrap/` | A person with admin rights, once | State bucket, GitHub deployer role, `publisher` and `analyst` roles |
| `lake/` | The workflow `aws`, through OIDC | Bucket, two Glue databases, an Athena workgroup that stops a query after 2 GB |

No AWS key is stored in GitHub. The deployer works only from the `main` branch in the environment `aws`, and has no IAM rights. The
publisher writes tables and cannot query. The analyst queries and cannot change a table.

## Run it

Needs an AWS account that already has the GitHub OIDC provider, and a GitHub environment `aws` limited to `main`. Change `github_subject` in
`bootstrap/main.tf` for another repository.

```bash
terraform -chdir=infra/aws/bootstrap init && terraform -chdir=infra/aws/bootstrap apply
# store its two outputs as secrets AWS_DEPLOY_ROLE_ARN and AWS_STATE_BUCKET of the environment `aws`
gh workflow run aws.yml -f action=apply

pip install -e ".[cloud]"
python -m ledgerflow.cloud --profile <aws-profile> push     # copies what changed; safe to repeat
python -m ledgerflow.cloud --profile <aws-profile> verify   # every value against Trino, then cost per question
```

Remove everything, in this order:

```bash
gh workflow run aws.yml -f action=destroy   # wait until it is green
terraform -chdir=infra/aws/bootstrap destroy
```
