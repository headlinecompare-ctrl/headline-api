variable "name_prefix" {
  type = string
}

variable "permissions_boundary_arn" {
  description = "Attached to every IAM role created here (see infra/bootstrap)."
  type        = string
}

variable "lambda_zip_path" {
  description = "dist/lambda.zip, built by scripts/build_lambda.sh."
  type        = string
}

variable "vpc_id" {
  type = string
}

variable "private_subnet_ids" {
  type = list(string)
}

variable "db_security_group_id" {
  type = string
}

variable "db_address" {
  type = string
}

variable "db_port" {
  type = number
}

variable "db_name" {
  type = string
}

variable "db_resource_id" {
  description = "The instance's resource id (db-XXXX), used in rds-db:connect ARNs."
  type        = string
}

variable "db_master_secret_arn" {
  type = string
}

variable "alarm_topic_arn" {
  type = string
}

variable "api_memory_mb" {
  description = "More memory also means more CPU (faster JSON and SQL result handling)."
  type        = number
  default     = 512
}

variable "throttle_rate_per_second" {
  description = "Steady request rate API Gateway allows; above it clients get 429."
  type        = number
  default     = 10
}

variable "throttle_burst" {
  type    = number
  default = 20
}

variable "cors_allowed_origins" {
  description = "Browser origins allowed to call the API (e.g. https://my-frontend.example). Empty: no CORS."
  type        = list(string)
  default     = []
}

variable "extra_api_key_sha256s" {
  description = "SHA-256 hex digests of additional accepted keys (e.g. during a rotation)."
  type        = list(string)
  default     = []
}

variable "log_retention_days" {
  type    = number
  default = 30
}
