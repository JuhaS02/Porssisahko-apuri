# Inputs. Defaults are safe: nothing runs on a schedule until you turn it on.
# Give values in a *.tfvars file (see envs/) or with -var name=value.

variable "aws_region" {
  description = "AWS region. eu-north-1 (Stockholm) is the closest to Finland."
  type        = string
  default     = "eu-north-1"
}

variable "project_name" {
  description = "Prefix for resource names."
  type        = string
  default     = "porssisahko-apuri"
}

# --- Code ------------------------------------------------------------------

variable "lambda_zip_path" {
  description = "Path to the package built by scripts/build_lambda.py."
  type        = string
  default     = "../build/lambda.zip"
}

# --- Schedule --------------------------------------------------------------

variable "schedule_enabled" {
  description = "Run the daily job automatically. false = infrastructure exists but sends nothing on its own."
  type        = bool
  default     = false
}

variable "schedule_expression" {
  description = "When to try sending. Default: every 20 min from 15:05 to 17:45 (prices are published ~14:15). Already-sent days are skipped, so several tries are safe."
  type        = string
  default     = "cron(5/20 15-17 * * ? *)"
}

variable "schedule_timezone" {
  description = "Time zone for schedule_expression – EventBridge Scheduler handles summer time for us."
  type        = string
  default     = "Europe/Helsinki"
}

variable "retry_until" {
  description = "HH:MM. Until this time, wait for tomorrow's prices; after it, send anyway. Must be before the schedule's last run (17:45), or a day without tomorrow's prices would never send."
  type        = string
  default     = "17:40"

  validation {
    condition     = can(regex("^([01][0-9]|2[0-3]):[0-5][0-9]$", var.retry_until))
    error_message = "retry_until must be HH:MM, e.g. 17:40."
  }
}

# --- Email -----------------------------------------------------------------

variable "smtp_host" {
  type    = string
  default = "smtp.gmail.com"
}

variable "smtp_port" {
  type    = number
  default = 587
}

variable "smtp_security" {
  description = "starttls, ssl or none."
  type        = string
  default     = "starttls"

  validation {
    condition     = contains(["starttls", "ssl", "none"], var.smtp_security)
    error_message = "smtp_security must be starttls, ssl or none."
  }
}

variable "smtp_user" {
  description = "SMTP username, e.g. your Gmail address. The password is NOT a variable – it goes into SSM Parameter Store (see secrets.tf)."
  type        = string
  default     = ""
}

variable "from_address" {
  type    = string
  default = ""
}

variable "from_name" {
  type    = string
  default = "Pörssisähkö-apuri"
}

variable "price_source" {
  description = "auto, porssisahkoa.fi or porssisahko.net"
  type        = string
  default     = "auto"
}

# --- Operations ------------------------------------------------------------

variable "log_retention_days" {
  description = "How long CloudWatch keeps the function's logs. Short = cheaper."
  type        = number
  default     = 14
}

variable "alarm_email" {
  description = "If set, failures are emailed here (you must confirm the subscription email from AWS)."
  type        = string
  default     = ""
}

variable "github_repository" {
  description = "owner/repo allowed to deploy code with GitHub Actions (OIDC). Empty = don't create the deploy role."
  type        = string
  default     = ""
}
