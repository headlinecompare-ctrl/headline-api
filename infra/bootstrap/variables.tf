variable "aws_region" {
  type    = string
  default = "us-east-2"
}

variable "project" {
  description = "Name prefix for every resource. CI's IAM permissions are scoped to it."
  type        = string
  default     = "headline-api"
}

variable "github_repository" {
  description = "GitHub repository allowed to assume the CI roles, as owner/name."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "Use the form owner/repository."
  }
}

variable "github_repository_ids" {
  description = <<-EOT
    The numeric IDs of the repository's owner and of the repository, as "OWNER_ID/REPO_ID".
    Newer GitHub accounts put them in the OIDC subject
    ("repo:owner@OWNER_ID/name@REPO_ID:..."). Find them with:
    curl -s https://api.github.com/repos/OWNER/NAME | grep -E '"id"'
    (the first "id" is the repository's, the one under "owner" is the owner's).
    Leave null to trust only the plain owner/name form.
  EOT
  type        = string
  default     = null

  validation {
    condition     = var.github_repository_ids == null || can(regex("^[0-9]+/[0-9]+$", var.github_repository_ids))
    error_message = "Use the form OWNER_ID/REPO_ID, e.g. 362462754/1476163222."
  }
}

variable "state_bucket_name" {
  description = "Override the state bucket name (default: <project>-tfstate-<account id>)."
  type        = string
  default     = null
}
