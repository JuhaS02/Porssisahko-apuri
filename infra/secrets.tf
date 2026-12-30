# The SMTP password lives in SSM Parameter Store as an encrypted SecureString
# (standard parameters are free).
#
# Terraform creates the parameter with a placeholder and then ignores its value.
# You set the real password yourself, outside Terraform:
#
#   aws ssm put-parameter --name /porssisahko-apuri/smtp-password \
#       --type SecureString --overwrite --value "your-app-password"
#
# Why not just a Terraform variable? Everything Terraform manages is written in
# plain text into terraform.tfstate – the password would end up there.

resource "aws_ssm_parameter" "smtp_password" {
  name        = "/${var.project_name}/smtp-password"
  description = "SMTP (e.g. Gmail app) password for the daily email"
  type        = "SecureString"
  value       = "CHANGE_ME"

  lifecycle {
    ignore_changes = [value]
  }
}
