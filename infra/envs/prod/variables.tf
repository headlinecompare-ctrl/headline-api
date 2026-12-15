variable "aws_region" {
  type    = string
  default = "us-east-2"
}

variable "project" {
  description = "Name prefix for all resources (CI's IAM permissions are scoped to it)."
  type        = string
  default     = "headline-api"
}

variable "collector_project" {
  description = "The headline-collector deployment whose VPC, database and alert topic we use."
  type        = string
  default     = "headline-collector"
}

variable "repository" {
  description = "Source repository URL, stamped on every resource as a tag."
  type        = string
  default     = "unset"
}

variable "lambda_zip_path" {
  description = "Path to the Lambda zip built by scripts/build_lambda.sh."
  type        = string
  default     = "../../../dist/lambda.zip"
}

variable "api_memory_mb" {
  type    = number
  default = 512
}

variable "throttle_rate_per_second" {
  type    = number
  default = 10
}

variable "throttle_burst" {
  type    = number
  default = 20
}

variable "cors_allowed_origins" {
  description = "Browser origins allowed to call the API, e.g. [\"https://my-site.example\"]."
  type        = list(string)
  default     = []
}

variable "log_retention_days" {
  type    = number
  default = 30
}
