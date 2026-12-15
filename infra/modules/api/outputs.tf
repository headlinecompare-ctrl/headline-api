output "api_url" {
  value = aws_apigatewayv2_api.this.api_endpoint
}

output "api_key_parameter" {
  value = aws_ssm_parameter.api_key.name
}

output "function_names" {
  value = { for k, f in aws_lambda_function.fn : k => f.function_name }
}
