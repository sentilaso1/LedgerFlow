# Created once from a laptop with admin rights: remote state, the GitHub deployer, and the two data roles.
# The deployer cannot touch IAM, so a compromised workflow cannot give itself more rights.

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "github_subject" {
  description = "OIDC subject of the GitHub environment allowed to deploy, with immutable owner and repository ids."
  type        = string
  default     = "repo:sentilaso1@166209447/LedgerFlow@1500097393:environment:aws"
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "ledgerflow", ManagedBy = "terraform" }
  }
}

data "aws_caller_identity" "current" {}

# One GitHub provider per AWS account; it already exists here.
data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"
}

locals {
  account   = data.aws_caller_identity.current.account_id
  lake      = "arn:aws:s3:::ledgerflow-lake-${local.account}-${var.region}"
  glue      = "arn:aws:glue:${var.region}:${local.account}"
  databases = ["ledgerflow_marts", "ledgerflow_ds"]
  workgroup = "arn:aws:athena:${var.region}:${local.account}:workgroup/ledgerflow"
  catalog_arns = concat(
    ["${local.glue}:catalog"],
    [for db in local.databases : "${local.glue}:database/${db}"],
    [for db in local.databases : "${local.glue}:table/${db}/*"],
  )
}

# ---------------------------------------------------------------- state

resource "aws_s3_bucket" "state" {
  bucket        = "ledgerflow-tfstate-${local.account}-${var.region}"
  force_destroy = true # the whole environment is temporary
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
}

# ---------------------------------------------------------------- deployer (GitHub, OIDC)

data "aws_iam_policy_document" "deployer_trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [data.aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = [var.github_subject]
    }
  }
}

data "aws_iam_policy_document" "deployer" {
  statement {
    sid       = "State"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.state.arn}/*"]
  }
  statement {
    sid       = "StateList"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.state.arn]
  }
  statement {
    sid       = "LakeBucket"
    actions   = ["s3:*"]
    resources = [local.lake, "${local.lake}/*"]
  }
  statement {
    sid     = "Catalog"
    actions = ["glue:*Database*", "glue:*Table*", "glue:*Partition*", "glue:GetTags", "glue:TagResource", "glue:UntagResource"]
    # Deleting a database also asks for the right to delete the functions in it.
    resources = concat(local.catalog_arns, [for db in local.databases : "${local.glue}:userDefinedFunction/${db}/*"])
  }
  statement {
    sid       = "Workgroup"
    actions   = ["athena:*WorkGroup*", "athena:ListTagsForResource", "athena:TagResource", "athena:UntagResource"]
    resources = [local.workgroup]
  }
}

resource "aws_iam_role" "deployer" {
  name               = "ledgerflow-github-deployer"
  assume_role_policy = data.aws_iam_policy_document.deployer_trust.json
}

resource "aws_iam_role_policy" "deployer" {
  name   = "deploy"
  role   = aws_iam_role.deployer.id
  policy = data.aws_iam_policy_document.deployer.json
}

# ---------------------------------------------------------------- data roles

data "aws_iam_policy_document" "account_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${local.account}:root"]
    }
  }
}

# Publisher: writes Iceberg tables. Cannot query, cannot change the bucket.
data "aws_iam_policy_document" "publisher" {
  statement {
    sid       = "Files"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.lake}/warehouse/*"]
  }
  statement {
    sid       = "List"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [local.lake]
  }
  statement {
    sid       = "Catalog"
    actions   = ["glue:GetDatabase", "glue:GetTable", "glue:GetTables", "glue:CreateTable", "glue:UpdateTable", "glue:DeleteTable"]
    resources = local.catalog_arns
  }
}

# Analyst: reads tables through Athena, writes nothing but query results.
data "aws_iam_policy_document" "analyst" {
  statement {
    sid       = "Query"
    actions   = ["athena:StartQueryExecution", "athena:StopQueryExecution", "athena:GetQueryExecution", "athena:GetQueryResults", "athena:GetWorkGroup"]
    resources = [local.workgroup]
  }
  statement {
    sid       = "Catalog"
    actions   = ["glue:GetDatabase", "glue:GetDatabases", "glue:GetTable", "glue:GetTables", "glue:GetPartitions"]
    resources = local.catalog_arns
  }
  statement {
    sid       = "ReadTables"
    actions   = ["s3:GetObject"]
    resources = ["${local.lake}/warehouse/*"]
  }
  statement {
    sid       = "Results"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"]
    resources = ["${local.lake}/athena-results/*"]
  }
  statement {
    sid       = "List"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [local.lake]
  }
}

resource "aws_iam_role" "data" {
  for_each           = toset(["publisher", "analyst"])
  name               = "ledgerflow-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.account_trust.json
}

resource "aws_iam_role_policy" "data" {
  for_each = {
    publisher = data.aws_iam_policy_document.publisher.json
    analyst   = data.aws_iam_policy_document.analyst.json
  }
  name   = "access"
  role   = aws_iam_role.data[each.key].id
  policy = each.value
}

output "deployer_role_arn" {
  value = aws_iam_role.deployer.arn
}

output "state_bucket" {
  value = aws_s3_bucket.state.id
}
