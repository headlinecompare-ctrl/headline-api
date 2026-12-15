# One-time setup, applied by an administrator with their own credentials:
#   - S3 bucket for this repository's Terraform state
#   - two IAM roles GitHub Actions assumes through OIDC (no stored AWS keys):
#       plan:  read-only, for pull requests and main
#       apply: deploys, only from the "production" GitHub environment
#   - a permissions boundary capping every IAM role the apply role creates
#
# It REUSES the GitHub OIDC identity provider that headline-collector's bootstrap
# created: an AWS account can hold only one provider per issuer URL. Apply the
# collector's bootstrap first.

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  # GitHub's OIDC subject names the repository either as owner/name or, for newer accounts,
  # as owner@OWNER_ID/name@REPO_ID. Trust whichever forms are configured.
  github_owner = split("/", var.github_repository)[0]
  github_name  = split("/", var.github_repository)[1]
  github_subjects = compact([
    var.github_repository,
    var.github_repository_ids == null ? "" : format(
      "%s@%s/%s@%s", local.github_owner, split("/", var.github_repository_ids)[0],
      local.github_name, split("/", var.github_repository_ids)[1],
    ),
  ])
  account_id   = data.aws_caller_identity.current.account_id
  partition    = data.aws_partition.current.partition
  region       = data.aws_region.current.region
  state_bucket = coalesce(var.state_bucket_name, "${var.project}-tfstate-${local.account_id}")
  oidc_host    = "token.actions.githubusercontent.com"

  arn_prefix    = "arn:${local.partition}"
  project_roles = "${local.arn_prefix}:iam::${local.account_id}:role/${var.project}-*"
  boundary_arn  = "${local.arn_prefix}:iam::${local.account_id}:policy/${var.project}-boundary"
}

# ---------------------------------------------------------------------------------------
# Terraform state bucket (same hardening as the collector's)
# ---------------------------------------------------------------------------------------
resource "aws_s3_bucket" "state" {
  bucket = local.state_bucket

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    id     = "expire-old-state-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 90
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

data "aws_iam_policy_document" "tls_only" {
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "state" {
  bucket = aws_s3_bucket.state.id
  policy = data.aws_iam_policy_document.tls_only.json
}

# ---------------------------------------------------------------------------------------
# Permissions boundary: the most any role created by CI can ever do, whatever policies
# Terraform later attaches to it. Without it, PowerUserAccess + iam:CreateRole would let a
# compromised pipeline create an admin role and escalate. The apply role can create roles
# only with this boundary attached, and cannot edit or remove it.
# ---------------------------------------------------------------------------------------
data "aws_iam_policy_document" "boundary" {
  statement {
    sid = "LambdaLogs"
    actions = [
      "logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents",
    ]
    resources = ["${local.arn_prefix}:logs:${local.region}:${local.account_id}:log-group:*"]
  }
  statement {
    sid = "LambdaVpcNetworking" # ENI management for VPC-attached Lambdas; not resource-scopable
    actions = [
      "ec2:CreateNetworkInterface", "ec2:DescribeNetworkInterfaces",
      "ec2:DeleteNetworkInterface", "ec2:AssignPrivateIpAddresses",
      "ec2:UnassignPrivateIpAddresses", "ec2:DescribeSubnets",
      "ec2:DescribeSecurityGroups", "ec2:DescribeVpcs",
    ]
    resources = ["*"]
  }
  statement {
    sid       = "DatabaseLoginAsApiReader"
    actions   = ["rds-db:connect"]
    resources = ["${local.arn_prefix}:rds-db:${local.region}:${local.account_id}:dbuser:*/api_reader"]
  }
  statement {
    sid       = "ReadRdsManagedMasterSecret" # RDS names its managed secrets rds!db-<uuid>
    actions   = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]
    resources = ["${local.arn_prefix}:secretsmanager:${local.region}:${local.account_id}:secret:rds!db-*"]
  }
  statement {
    sid       = "DecryptSecretsViaSecretsManager"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "OrchestrateProjectLambdas"
    actions   = ["lambda:InvokeFunction"]
    resources = ["${local.arn_prefix}:lambda:${local.region}:${local.account_id}:function:${var.project}-*"]
  }
  statement {
    sid = "TracingAndLogDelivery" # these APIs do not support resource-level permissions
    actions = [
      "xray:PutTraceSegments", "xray:PutTelemetryRecords",
      "xray:GetSamplingRules", "xray:GetSamplingTargets",
      "logs:CreateLogDelivery", "logs:GetLogDelivery", "logs:UpdateLogDelivery",
      "logs:DeleteLogDelivery", "logs:ListLogDeliveries", "logs:PutResourcePolicy",
      "logs:DescribeResourcePolicies", "logs:DescribeLogGroups",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_policy" "boundary" {
  name        = "${var.project}-boundary"
  description = "Permissions boundary for every IAM role created by the ${var.project} pipeline"
  policy      = data.aws_iam_policy_document.boundary.json
}

# ---------------------------------------------------------------------------------------
# GitHub Actions roles (OIDC)
# ---------------------------------------------------------------------------------------
data "aws_iam_openid_connect_provider" "github" {
  url = "https://${local.oidc_host}"
}

data "aws_iam_policy_document" "trust_plan" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [data.aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringLike"
      variable = "${local.oidc_host}:sub"
      values = [
        for pair in setproduct(local.github_subjects, ["pull_request", "ref:refs/heads/main"]) :
        "repo:${pair[0]}:${pair[1]}"
      ]
    }
  }
}

data "aws_iam_policy_document" "trust_apply" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [data.aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:sub"
      values   = [for r in local.github_subjects : "repo:${r}:environment:production"]
    }
  }
}

data "aws_iam_policy_document" "state_access" {
  statement {
    sid       = "ListStateBucket"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.state.arn]
  }
  statement {
    sid       = "ReadWriteStateAndLock"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.state.arn}/*"]
  }
}

# -- plan: read-only --------------------------------------------------------------------
resource "aws_iam_role" "plan" {
  name                 = "${var.project}-github-plan"
  assume_role_policy   = data.aws_iam_policy_document.trust_plan.json
  max_session_duration = 3600
}

resource "aws_iam_role_policy_attachment" "plan_readonly" {
  role       = aws_iam_role.plan.name
  policy_arn = "${local.arn_prefix}:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_role_policy" "plan_state" {
  name   = "terraform-state"
  role   = aws_iam_role.plan.id
  policy = data.aws_iam_policy_document.state_access.json
}

# -- apply: deploys -----------------------------------------------------------------------
resource "aws_iam_role" "apply" {
  name                 = "${var.project}-github-apply"
  assume_role_policy   = data.aws_iam_policy_document.trust_apply.json
  max_session_duration = 3600
}

resource "aws_iam_role_policy_attachment" "apply_poweruser" {
  role       = aws_iam_role.apply.name
  policy_arn = "${local.arn_prefix}:iam::aws:policy/PowerUserAccess" # everything except IAM
}

data "aws_iam_policy_document" "apply_iam" {
  # Creating a role, or changing what it may do, requires the boundary to be attached.
  statement {
    sid = "ManageProjectRolesOnlyWithBoundary"
    actions = [
      "iam:CreateRole", "iam:PutRolePermissionsBoundary",
      "iam:PutRolePolicy", "iam:DeleteRolePolicy",
      "iam:AttachRolePolicy", "iam:DetachRolePolicy",
    ]
    resources = [local.project_roles]
    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [local.boundary_arn]
    }
  }
  statement {
    sid = "ReadAndMaintainProjectRoles"
    actions = [
      "iam:GetRole", "iam:DeleteRole", "iam:UpdateRole", "iam:TagRole", "iam:UntagRole",
      "iam:UpdateAssumeRolePolicy", "iam:PassRole", "iam:GetRolePolicy",
      "iam:ListRolePolicies", "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole", "iam:ListRoleTags",
    ]
    resources = [local.project_roles]
  }
  statement {
    sid       = "ReadPolicies"
    actions   = ["iam:GetPolicy", "iam:GetPolicyVersion", "iam:ListPolicyVersions"]
    resources = ["*"]
  }
  statement {
    sid    = "NeverRemoveTheBoundary"
    effect = "Deny"
    actions = [
      "iam:DeleteRolePermissionsBoundary", "iam:CreatePolicyVersion", "iam:DeletePolicy",
      "iam:DeletePolicyVersion", "iam:SetDefaultPolicyVersion",
    ]
    resources = [local.project_roles, local.boundary_arn]
  }
}

resource "aws_iam_role_policy" "apply_iam" {
  name   = "project-scoped-iam"
  role   = aws_iam_role.apply.id
  policy = data.aws_iam_policy_document.apply_iam.json
}

resource "aws_iam_role_policy" "apply_state" {
  name   = "terraform-state"
  role   = aws_iam_role.apply.id
  policy = data.aws_iam_policy_document.state_access.json
}
