# Values printed after `terraform apply` (and with `terraform output`).

output "bucket_name" {
  description = "Upload subscribers.json here."
  value       = aws_s3_bucket.data.bucket
}

output "function_name" {
  value = aws_lambda_function.daily.function_name
}

output "smtp_password_parameter" {
  description = "Put the real SMTP password into this SSM parameter."
  value       = aws_ssm_parameter.smtp_password.name
}

output "schedule_state" {
  value = aws_scheduler_schedule.daily.state
}

output "github_deploy_role_arn" {
  description = "Set as the AWS_DEPLOY_ROLE_ARN variable in GitHub (only when github_repository is set)."
  value       = local.github_oidc ? aws_iam_role.github_deploy[0].arn : null
}

output "next_steps" {
  value = <<-EOT
    1) Upload subscribers:  aws s3 cp ../data/subscribers.json s3://${aws_s3_bucket.data.bucket}/subscribers.json
    2) Set the password:    aws ssm put-parameter --name ${aws_ssm_parameter.smtp_password.name} --type SecureString --overwrite --value "..."
    3) Test run:            aws lambda invoke --function-name ${aws_lambda_function.daily.function_name} --cli-binary-format raw-in-base64-out --payload '{"force": true}' out.json
    (With LocalStack, use awslocal instead of aws.)
  EOT
}

output "schedule_arn" {
  description = "LocalStack can trigger the schedule on demand: POST http://localhost:4566/_aws/scheduler/schedules/<this ARN>/trigger"
  value       = aws_scheduler_schedule.daily.arn
}
