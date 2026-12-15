data "aws_caller_identity" "current" {}
data "aws_region" "current" {}
data "aws_partition" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  region     = data.aws_region.current.region
  partition  = data.aws_partition.current.partition

  db_env = {
    DB_HOST = var.db_address
    DB_PORT = tostring(var.db_port)
    DB_NAME = var.db_name
  }

  # One zip, three entry points. "role" picks the IAM role below.
  functions = {
    api = {
      handler     = "headline_api.lambda_handler.handler"
      description = "GraphQL API over the collected headlines and their analysis"
      timeout     = 29 # API Gateway's integration limit is 30 s
      memory      = var.api_memory_mb
      role        = "api"
      in_vpc      = true
      environment = merge(local.db_env, {
        DB_USER         = "api_reader"
        API_KEY_SHA256S = join(",", local.api_key_sha256s)
      })
    }
    # Split in two so no Secrets Manager VPC endpoint is needed: "migrate" reads the master
    # secret over the public API and passes it to the in-VPC runner synchronously.
    migrate = {
      handler     = "headline_api.handlers.migrate_handler.handler"
      description = "Read the master secret and run the migrations (invoked by CI after deploy)"
      timeout     = 360
      memory      = 256
      role        = "migrate"
      in_vpc      = false
      environment = {
        MASTER_SECRET_ARN = var.db_master_secret_arn
        RUNNER_FUNCTION   = "${var.name_prefix}-migrate_runner"
      }
    }
    migrate_runner = {
      handler     = "headline_api.handlers.migrate_handler.runner"
      description = "Create the api_reader role and its grants with the credentials it is passed"
      timeout     = 300
      memory      = 256
      role        = "runner"
      in_vpc      = true
      environment = local.db_env
    }
  }
}

# ---------------------------------------------------------------------------------------
# API key. Terraform generates it and stores it in SSM Parameter Store for you to read; the
# Lambda only ever sees its SHA-256. To rotate: terraform apply -replace=random_password.api_key
# (or add an extra key's hash in var.extra_api_key_sha256s first, for a no-downtime swap).
# ---------------------------------------------------------------------------------------
resource "random_password" "api_key" {
  length  = 40
  special = false
}

resource "aws_ssm_parameter" "api_key" {
  name        = "/${var.name_prefix}/api-key"
  description = "Key for the x-api-key header of the ${var.name_prefix} GraphQL API"
  type        = "SecureString"
  value       = random_password.api_key.result
}

locals {
  api_key_sha256s = concat([sha256(random_password.api_key.result)], var.extra_api_key_sha256s)
}

# ---------------------------------------------------------------------------------------
# Network: our own security group inside the collector's VPC, plus the ingress rule that
# lets it reach the collector's database (a separate rule resource, so it does not fight
# with the collector's own rules).
# ---------------------------------------------------------------------------------------
resource "aws_security_group" "lambda" {
  name        = "${var.name_prefix}-lambda"
  description = "API Lambdas: may reach only PostgreSQL"
  vpc_id      = var.vpc_id
  tags        = { Name = "${var.name_prefix}-lambda" }
}

resource "aws_vpc_security_group_egress_rule" "lambda_to_db" {
  security_group_id            = aws_security_group.lambda.id
  description                  = "PostgreSQL"
  ip_protocol                  = "tcp"
  from_port                    = var.db_port
  to_port                      = var.db_port
  referenced_security_group_id = var.db_security_group_id
}

resource "aws_vpc_security_group_ingress_rule" "db_from_api" {
  security_group_id            = var.db_security_group_id
  description                  = "PostgreSQL from ${var.name_prefix} Lambdas"
  ip_protocol                  = "tcp"
  from_port                    = var.db_port
  to_port                      = var.db_port
  referenced_security_group_id = aws_security_group.lambda.id
}

# ---------------------------------------------------------------------------------------
# IAM: api, migrate and runner. All carry the permissions boundary.
# ---------------------------------------------------------------------------------------
data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "fn" {
  for_each             = toset(["api", "migrate", "runner"])
  name                 = "${var.name_prefix}-${each.key}"
  assume_role_policy   = data.aws_iam_policy_document.lambda_trust.json
  permissions_boundary = var.permissions_boundary_arn
}

resource "aws_iam_role_policy_attachment" "vpc_access" {
  for_each   = aws_iam_role.fn
  role       = each.value.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}

resource "aws_cloudwatch_log_group" "fn" {
  for_each          = local.functions
  name              = "/aws/lambda/${var.name_prefix}-${each.key}"
  retention_in_days = var.log_retention_days
}

data "aws_iam_policy_document" "api" {
  statement {
    sid       = "LoginAsApiReader" # IAM database auth: no password exists
    actions   = ["rds-db:connect"]
    resources = ["arn:${local.partition}:rds-db:${local.region}:${local.account_id}:dbuser:${var.db_resource_id}/api_reader"]
  }
}

# migrate: read the master secret and hand it to the runner. (The runner needs no AWS
# permissions: only its logs and VPC networking, from the attached managed policy.)
data "aws_iam_policy_document" "migrate" {
  statement {
    sid     = "InvokeMigrationRunner"
    actions = ["lambda:InvokeFunction"]
    resources = [
      "arn:${local.partition}:lambda:${local.region}:${local.account_id}:function:${var.name_prefix}-migrate_runner",
    ]
  }
  statement {
    sid       = "ReadMasterSecret"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [var.db_master_secret_arn]
  }
  statement {
    sid       = "DecryptViaSecretsManager"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${local.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "fn" {
  for_each = {
    api     = data.aws_iam_policy_document.api.json
    migrate = data.aws_iam_policy_document.migrate.json
  }
  name   = "least-privilege"
  role   = aws_iam_role.fn[each.key].id
  policy = each.value
}

# ---------------------------------------------------------------------------------------
# Lambda functions (zip, arm64)
# ---------------------------------------------------------------------------------------
resource "aws_lambda_function" "fn" {
  for_each = local.functions

  function_name    = "${var.name_prefix}-${each.key}"
  description      = each.value.description
  role             = aws_iam_role.fn[each.value.role].arn
  filename         = var.lambda_zip_path
  source_code_hash = filebase64sha256(var.lambda_zip_path)
  runtime          = "python3.13"
  handler          = each.value.handler
  architectures    = ["arm64"] # Graviton: ~20% cheaper per GB-second than x86
  timeout          = each.value.timeout
  memory_size      = each.value.memory

  environment {
    variables = each.value.environment
  }

  logging_config {
    log_format            = "JSON"
    log_group             = aws_cloudwatch_log_group.fn[each.key].name
    application_log_level = "INFO"
    system_log_level      = "WARN"
  }

  dynamic "vpc_config" {
    for_each = each.value.in_vpc ? [1] : []
    content {
      subnet_ids         = var.private_subnet_ids
      security_group_ids = [aws_security_group.lambda.id]
    }
  }

  depends_on = [aws_iam_role_policy_attachment.vpc_access]
}

# ---------------------------------------------------------------------------------------
# API Gateway (HTTP API): HTTPS endpoint, throttling, access logs, optional CORS.
# Every route goes to the one Lambda; the app checks the API key.
# ---------------------------------------------------------------------------------------
resource "aws_apigatewayv2_api" "this" {
  name          = var.name_prefix
  protocol_type = "HTTP"
  description   = "GraphQL API over collected headlines (POST /graphql)"

  dynamic "cors_configuration" {
    for_each = length(var.cors_allowed_origins) > 0 ? [1] : []
    content {
      allow_origins = var.cors_allowed_origins
      allow_methods = ["GET", "POST", "OPTIONS"]
      allow_headers = ["content-type", "x-api-key"]
      max_age       = 3600
    }
  }
}

resource "aws_apigatewayv2_integration" "lambda" {
  api_id                 = aws_apigatewayv2_api.this.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.fn["api"].invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 30000
}

resource "aws_apigatewayv2_route" "default" {
  api_id    = aws_apigatewayv2_api.this.id
  route_key = "$default"
  target    = "integrations/${aws_apigatewayv2_integration.lambda.id}"
}

resource "aws_cloudwatch_log_group" "access" {
  name              = "/aws/apigateway/${var.name_prefix}"
  retention_in_days = var.log_retention_days
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.this.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = var.throttle_rate_per_second
    throttling_burst_limit = var.throttle_burst
  }

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.access.arn
    format = jsonencode({
      requestId = "$context.requestId"
      ip        = "$context.identity.sourceIp"
      time      = "$context.requestTime"
      method    = "$context.httpMethod"
      path      = "$context.path"
      status    = "$context.status"
      latencyMs = "$context.responseLatency"
      error     = "$context.integrationErrorMessage"
    })
  }
}

resource "aws_lambda_permission" "apigw" {
  statement_id  = "AllowApiGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fn["api"].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.this.execution_arn}/*/*"
}

# ---------------------------------------------------------------------------------------
# Alarms -> the collector's alert topic (your email)
# ---------------------------------------------------------------------------------------
resource "aws_cloudwatch_metric_alarm" "errors_5xx" {
  alarm_name          = "${var.name_prefix}-5xx"
  alarm_description   = "The API returned server errors (5xx) in 3 of the last 15 minutes. See docs/runbook.md."
  namespace           = "AWS/ApiGateway"
  metric_name         = "5xx"
  dimensions          = { ApiId = aws_apigatewayv2_api.this.id, Stage = "$default" }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
  ok_actions          = [var.alarm_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "lambda_errors" {
  alarm_name          = "${var.name_prefix}-lambda-errors"
  alarm_description   = "The API Lambda crashed or timed out. See docs/runbook.md."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.fn["api"].function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 2
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
  ok_actions          = [var.alarm_topic_arn]
}
