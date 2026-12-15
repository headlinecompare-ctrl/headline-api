# Copy these into the GitHub repository's Settings -> Secrets and variables -> Actions ->
# Variables (they are identifiers, not secrets).

output "AWS_PLAN_ROLE_ARN" {
  value = aws_iam_role.plan.arn
}

output "AWS_APPLY_ROLE_ARN" {
  value = aws_iam_role.apply.arn
}

output "TF_STATE_BUCKET" {
  value = aws_s3_bucket.state.bucket
}

output "permissions_boundary_arn" {
  value = aws_iam_policy.boundary.arn
}
