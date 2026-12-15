# The API owns no network or database of its own. It looks up the collector's (by the
# names the collector's Terraform gives them) and attaches to them. Deploy the collector
# and the analyzer first; nothing here changes their resources except one added ingress
# rule on the database's security group.

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

data "aws_vpc" "collector" {
  tags = { Name = var.collector_project }
}

data "aws_subnets" "private" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.collector.id]
  }
  filter {
    name   = "tag:Name"
    values = ["${var.collector_project}-private-*"]
  }
}

data "aws_security_group" "database" {
  vpc_id = data.aws_vpc.collector.id
  name   = "${var.collector_project}-database"
}

data "aws_db_instance" "collector" {
  db_instance_identifier = var.collector_project
}

data "aws_sns_topic" "alerts" {
  name = "${var.collector_project}-alerts"
}

module "api" {
  source = "../../modules/api"

  name_prefix              = var.project
  lambda_zip_path          = var.lambda_zip_path
  permissions_boundary_arn = "arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:policy/${var.project}-boundary"

  vpc_id               = data.aws_vpc.collector.id
  private_subnet_ids   = data.aws_subnets.private.ids
  db_security_group_id = data.aws_security_group.database.id

  db_address           = data.aws_db_instance.collector.address
  db_port              = data.aws_db_instance.collector.port
  db_name              = data.aws_db_instance.collector.db_name
  db_resource_id       = data.aws_db_instance.collector.resource_id
  db_master_secret_arn = one(data.aws_db_instance.collector.master_user_secret[*].secret_arn)

  alarm_topic_arn          = data.aws_sns_topic.alerts.arn
  api_memory_mb            = var.api_memory_mb
  throttle_rate_per_second = var.throttle_rate_per_second
  throttle_burst           = var.throttle_burst
  cors_allowed_origins     = var.cors_allowed_origins
  log_retention_days       = var.log_retention_days
}
