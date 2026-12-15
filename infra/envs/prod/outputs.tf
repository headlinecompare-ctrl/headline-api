output "api_url" {
  description = "Base URL. GraphQL is at <api_url>/graphql (open it in a browser for GraphiQL)."
  value       = module.api.api_url
}

output "api_key_parameter" {
  description = "Read the key with: aws ssm get-parameter --with-decryption --name <this> --query Parameter.Value --output text"
  value       = module.api.api_key_parameter
}

output "migrate_function_name" {
  value = module.api.function_names["migrate"]
}
