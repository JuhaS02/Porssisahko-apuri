# The function that fetches prices and sends the emails (lambda_handler.py).

# Create the log group ourselves so we control how long logs are kept.
# (Lambda would otherwise create it with "keep forever".)
resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${var.project_name}-daily"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "daily" {
  function_name = "${var.project_name}-daily"
  description   = "Fetches spot prices and emails the daily summary to subscribers"
  role          = aws_iam_role.lambda.arn

  # A new zip (different hash) triggers a new deployment.
  filename         = var.lambda_zip_path
  source_code_hash = filebase64sha256(var.lambda_zip_path)

  # File lambda_handler.py, function handler(). Runtime and architecture must
  # match what scripts/build_lambda.py builds for.
  handler       = "lambda_handler.handler"
  runtime       = "python3.13"
  architectures = ["x86_64"]

  # Seconds and megabytes: enough for fetching prices and sending a few emails.
  timeout     = 120
  memory_size = 256

  environment {
    variables = {
      PORSSI_STORAGE             = "s3"
      PORSSI_BUCKET              = aws_s3_bucket.data.bucket
      PORSSI_SMTP_PASSWORD_PARAM = aws_ssm_parameter.smtp_password.name
      PORSSI_SMTP_HOST           = var.smtp_host
      PORSSI_SMTP_PORT           = tostring(var.smtp_port)
      PORSSI_SMTP_SECURITY       = var.smtp_security
      PORSSI_SMTP_USER           = var.smtp_user
      PORSSI_FROM_ADDRESS        = var.from_address
      PORSSI_FROM_NAME           = var.from_name
      PORSSI_RETRY_UNTIL         = var.retry_until
      PORSSI_PRICE_SOURCE        = var.price_source
    }
  }

  depends_on = [aws_cloudwatch_log_group.lambda, aws_iam_role_policy.lambda]
}

# Scheduler calls the function asynchronously. If it fails, retry once at most:
# the next scheduled run (20 min later) is a better retry than a burst of them.
resource "aws_lambda_function_event_invoke_config" "daily" {
  function_name                = aws_lambda_function.daily.function_name
  maximum_retry_attempts       = 1
  maximum_event_age_in_seconds = 900
}
